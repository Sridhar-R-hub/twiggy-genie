"""Opt-in PostgreSQL concurrency tests for versioned cart transactions.

The guarded live fixtures permit only the isolated auth/cart test branch.
All data changes belong to synthetic owners. No production or catalog writes.

For controlled races, the first real service/route call pauses immediately
before commit, and a second independent session attempts its operation.
PostgreSQL itself must report that the second backend is blocked by the
first. We then release the commit (or inject rollback). This avoids relying
on arbitrary sleeps to infer that a lock was held.
"""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Barrier, Event
from time import monotonic, sleep

import pytest
from sqlalchemy import event, select, text

from backend.app.api.routes.addresses import create_address
from backend.app.api.routes.profile import update_profile
from backend.app.core.exceptions import ApplicationError
from backend.app.models import Cart, CartItem, User
from backend.app.schemas.users import AddressCreate, ProfilePatch
from backend.app.services.cart import (
    MAX_LINE_QUANTITY,
    add_to_cart,
    remove_cart_item,
    revalidate_cart,
    set_cart_item_quantity,
)
from backend.tests.auth_integration.test_cart_api_live import add as http_add
from backend.tests.auth_integration.test_cart_api_live import checked as http_checked
from backend.tests.auth_integration.test_cart_api_live import (
    live_cart_api as live_cart_api,
)
from backend.tests.auth_integration.test_cart_api_live import read as http_read
from backend.tests.auth_integration.test_cart_service_live import (
    EMPTY,
    NOW,
    add,
    call,
    current,
)
from backend.tests.auth_integration.test_cart_service_live import live_cart as live_cart

# The session-level statements apply only to the test transactions. PostgreSQL
# timeouts are longer than the observation window and bounded for failure paths.
LOCK_TIMEOUT = "40s"
STATEMENT_TIMEOUT = "55s"
OBSERVE_SECONDS = 20
READY_SECONDS = 30
RELEASE_SECONDS = 65
RESULT_SECONDS = 65


class InjectedRollback(RuntimeError):
    """A test-only failure after flush and before the commit."""


def _run(
    database,
    operation,
    pids,
    *,
    held=None,
    release=None,
    rollback=False,
):
    """Run one actual transaction, using its own SQLAlchemy session."""
    with database.session() as session:

        @event.listens_for(session, "after_begin", once=True)
        def setup_transaction(_session, _transaction, connection):
            connection.exec_driver_sql(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            connection.exec_driver_sql(
                f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"
            )
            pid, isolation = connection.exec_driver_sql(
                "SELECT pg_backend_pid(), current_setting('transaction_isolation')"
            ).one()
            assert isolation == "read committed", (
                "Cart concurrency contract requires PostgreSQL READ COMMITTED."
            )
            pids.put(pid)

        if held is not None:

            @event.listens_for(session, "before_commit", once=True)
            def pause_commit(_session):
                # All operations used here flush mutations before commit.
                held.set()
                if not release.wait(timeout=RELEASE_SECONDS):
                    raise AssertionError("Timed out waiting to release test commit.")
                if rollback:
                    raise InjectedRollback("Injected pre-commit failure.")

        try:
            return operation(session)
        except (ApplicationError, InjectedRollback) as exc:
            assert not session.in_transaction(), "Failed transaction did not roll back."
            return exc


def _wait_for_event(held, worker):
    if not held.wait(timeout=READY_SECONDS):
        # Surface the worker's original failure when possible.
        if worker.done():
            worker.result()
        pytest.fail("First transaction did not reach its pre-commit barrier.")


def _assert_blocked(database, *, holder_pid, waiter_pid):
    assert holder_pid != waiter_pid, "Expected independent PostgreSQL backends."
    deadline = monotonic() + OBSERVE_SECONDS
    with database.engine.connect() as connection:
        # This query observes live locks; it does not write database data.
        while monotonic() < deadline:
            blocked = connection.execute(
                text("SELECT :holder = ANY(pg_blocking_pids(:waiter))"),
                {"holder": holder_pid, "waiter": waiter_pid},
            ).scalar_one()
            if blocked:
                return
            sleep(0.15)
    pytest.fail("PostgreSQL did not observe the expected transaction lock wait.")


def _ordered_race(database, first, second, *, rollback_first=False):
    """Observe a real blocking relationship, then deliberately choose commit order."""
    held, release = Event(), Event()
    first_pids, second_pids = Queue(), Queue()
    with ThreadPoolExecutor(max_workers=2) as executor:
        holder = executor.submit(
            _run,
            database,
            first,
            first_pids,
            held=held,
            release=release,
            rollback=rollback_first,
        )
        try:
            _wait_for_event(held, holder)
            holder_pid = first_pids.get(timeout=READY_SECONDS)
            waiter = executor.submit(_run, database, second, second_pids)
            waiter_pid = second_pids.get(timeout=READY_SECONDS)
            _assert_blocked(database, holder_pid=holder_pid, waiter_pid=waiter_pid)
            assert not holder.done()
            assert not waiter.done()
        finally:
            # Release even if the observation fails, so fixtures can clean up.
            release.set()
        return (
            holder.result(timeout=RESULT_SECONDS),
            waiter.result(timeout=RESULT_SECONDS),
        )


def _add_operation(fixture, *, owner=0, expected=EMPTY, quantity=1):
    _, owners, dish_id, *_ = fixture

    def operation(session):
        return add_to_cart(
            session,
            user_id=owners[owner],
            expected=expected,
            dish_id=dish_id,
            quantity=quantity,
            now=NOW,
        )

    return operation


def _cart_operation(fixture, service, *, owner=0, **kwargs):
    _, owners, *_ = fixture

    def operation(session):
        return service(session, user_id=owners[owner], now=NOW, **kwargs)

    return operation


def _identity(fixture, owner=0):
    database, owners, *_ = fixture
    with database.session() as session:
        user = session.get(User, owners[owner])
        assert user is not None and user.is_active
        session.expunge(user)
        return user


def _assert_error(result, code, status):
    assert isinstance(result, ApplicationError), type(result).__name__
    assert result.code == code
    assert result.status_code == status


def _assert_persisted(fixture, expected, owner=0):
    """Read committed rows independently of both workers' identity maps."""
    database, owners, *_ = fixture
    assert current(fixture, owner=owner) == expected
    with database.session() as session:
        carts = session.scalars(select(Cart).where(Cart.user_id == owners[owner])).all()
        if expected.revision.cart_id is None:
            assert carts == []
            return
        assert len(carts) == 1
        cart = carts[0]
        assert cart.status == "active"
        assert cart.id == expected.revision.cart_id
        assert cart.version == expected.revision.version
        rows = session.scalars(
            select(CartItem).where(CartItem.cart_id == cart.id)
        ).all()
        assert {(row.id, row.dish_id, row.quantity) for row in rows} == {
            (line.item_id, line.dish_id, line.quantity) for line in expected.items
        }


def test_pg_concurrent_first_add_serializes_creation(live_cart):
    database = live_cart[0]
    first, second = _ordered_race(
        database,
        _add_operation(live_cart, quantity=2),
        _add_operation(live_cart, quantity=3),
    )
    _assert_error(second, "cart_version_conflict", 409)
    assert first.revision.version == 1
    assert first.total_quantity == 2
    assert first.subtotal_paise == live_cart[3] * 2
    _assert_persisted(live_cart, first)


def test_pg_concurrent_add_no_lost_update_and_explicit_retry(live_cart):
    original = add(live_cart, quantity=1)
    first, second = _ordered_race(
        live_cart[0],
        _add_operation(live_cart, expected=original.revision, quantity=2),
        _add_operation(live_cart, expected=original.revision, quantity=3),
    )
    _assert_error(second, "cart_version_conflict", 409)
    assert first.revision.version == 2
    assert first.total_quantity == 3
    _assert_persisted(live_cart, first)
    # A client that intentionally retries must first read the new revision.
    retry = add(live_cart, expected=first.revision, quantity=3)
    assert retry.revision.version == 3
    assert retry.total_quantity == 6
    assert retry.items[0].item_id == original.items[0].item_id
    _assert_persisted(live_cart, retry)


@pytest.mark.parametrize("first_operation", ["set", "remove"])
def test_pg_concurrent_patch_and_delete(live_cart, first_operation):
    original = add(live_cart, quantity=2)
    line = original.items[0]
    update = _cart_operation(
        live_cart,
        set_cart_item_quantity,
        expected=original.revision,
        item_id=line.item_id,
        quantity=4,
    )
    delete = _cart_operation(
        live_cart, remove_cart_item, expected=original.revision, item_id=line.item_id
    )
    first, second = _ordered_race(
        live_cart[0],
        update if first_operation == "set" else delete,
        delete if first_operation == "set" else update,
    )
    _assert_error(second, "cart_version_conflict", 409)
    assert first.revision.version == 2
    assert first.total_quantity == (4 if first_operation == "set" else 0)
    _assert_persisted(live_cart, first)


def test_pg_concurrent_noop_does_not_consume_revision(live_cart):
    original = add(live_cart, quantity=2)
    first, second = _ordered_race(
        live_cart[0],
        _cart_operation(
            live_cart,
            set_cart_item_quantity,
            expected=original.revision,
            item_id=original.items[0].item_id,
            quantity=2,
        ),
        _add_operation(live_cart, expected=original.revision, quantity=1),
    )
    assert first == original
    assert second.revision.version == 2
    assert second.total_quantity == 3
    _assert_persisted(live_cart, second)


def test_pg_concurrent_quantity_limit(live_cart):
    original = add(live_cart, quantity=MAX_LINE_QUANTITY - 1)
    first, second = _ordered_race(
        live_cart[0],
        _add_operation(live_cart, expected=original.revision),
        _add_operation(live_cart, expected=original.revision),
    )
    _assert_error(second, "cart_version_conflict", 409)
    assert first.total_quantity == MAX_LINE_QUANTITY
    with pytest.raises(ApplicationError) as exc:
        add(live_cart, expected=first.revision)
    _assert_error(exc.value, "cart_quantity_limit", 422)
    _assert_persisted(live_cart, first)


def test_pg_profile_commit_precedes_cart_increase(live_cart):
    original = add(live_cart, quantity=2)
    identity, allergen = _identity(live_cart), live_cart[4]

    def change_profile(session):
        return update_profile(ProfilePatch(allergens=[allergen]), identity, session)

    profile, attempt = _ordered_race(
        live_cart[0],
        change_profile,
        _add_operation(live_cart, expected=original.revision),
    )
    assert profile.allergens == [allergen]
    _assert_error(attempt, "cart_item_ineligible", 422)
    final = current(live_cart)
    assert final.revision == original.revision
    assert final.total_quantity == 2
    assert final.has_blocked_items
    assert "ALLERGEN_VIOLATION" in {issue.code for issue in final.items[0].issues}
    _assert_persisted(live_cart, final)


def test_pg_default_address_commit_precedes_first_add(live_cart):
    identity = _identity(live_cart)

    def change_address(session):
        return create_address(
            AddressCreate(
                label="Concurrency test",
                address="Synthetic isolated test address",
                city="Mumbai",
                is_default=True,
            ),
            identity,
            session,
        )

    address, attempt = _ordered_race(
        live_cart[0], change_address, _add_operation(live_cart)
    )
    assert address.is_default and address.city == "Mumbai"
    _assert_error(attempt, "cart_item_ineligible", 422)
    final = current(live_cart)
    assert final.revision == EMPTY
    assert final.delivery_city == "Mumbai"
    _assert_persisted(live_cart, final)


def test_pg_cart_commit_precedes_profile_update(live_cart):
    identity, allergen = _identity(live_cart), live_cart[4]

    def change_profile(session):
        return update_profile(ProfilePatch(allergens=[allergen]), identity, session)

    first, profile = _ordered_race(
        live_cart[0], _add_operation(live_cart), change_profile
    )
    assert first.items[0].eligible
    assert profile.allergens == [allergen]
    final = current(live_cart)
    assert final.revision == first.revision
    assert final.has_blocked_items
    assessment = call(live_cart, revalidate_cart, expected=first.revision)
    assert not assessment.passed
    assert assessment.cart == final
    _assert_persisted(live_cart, final)


def test_pg_assessment_cannot_pass_stale_cart_revision(live_cart):
    original = add(live_cart)
    initial = call(live_cart, revalidate_cart, expected=original.revision)
    assert initial.passed
    first, assessment = _ordered_race(
        live_cart[0],
        _add_operation(live_cart, expected=original.revision),
        _cart_operation(
            live_cart,
            revalidate_cart,
            expected=original.revision,
            expected_snapshot_hash=initial.snapshot_hash,
        ),
    )
    assert first.revision.version == 2
    _assert_error(assessment, "cart_version_conflict", 409)
    _assert_persisted(live_cart, first)


@pytest.mark.parametrize("existing_cart", [False, True])
def test_pg_failed_commit_releases_lock_and_preserves_revision(
    live_cart, existing_cart
):
    original = add(live_cart, quantity=2) if existing_cart else current(live_cart)
    first, second = _ordered_race(
        live_cart[0],
        _add_operation(live_cart, expected=original.revision, quantity=4),
        _add_operation(live_cart, expected=original.revision, quantity=1),
        rollback_first=True,
    )
    assert isinstance(first, InjectedRollback)
    assert second.revision.version == original.revision.version + 1
    assert second.total_quantity == original.total_quantity + 1
    _assert_persisted(live_cart, second)


def test_pg_unrelated_owner_can_progress_while_cart_locked(live_cart):
    database = live_cart[0]
    held, release = Event(), Event()
    first_pids, second_pids = Queue(), Queue()
    with ThreadPoolExecutor(max_workers=2) as executor:
        holder = executor.submit(
            _run,
            database,
            _add_operation(live_cart),
            first_pids,
            held=held,
            release=release,
        )
        try:
            _wait_for_event(held, holder)
            other = executor.submit(
                _run,
                database,
                _add_operation(live_cart, owner=1, quantity=2),
                second_pids,
            )
            second = other.result(timeout=READY_SECONDS)
            assert not holder.done(), "First owner must still be uncommitted."
            assert first_pids.get(timeout=READY_SECONDS) != second_pids.get(
                timeout=READY_SECONDS
            )
        finally:
            release.set()
        first = holder.result(timeout=RESULT_SECONDS)
    assert first.revision.cart_id != second.revision.cart_id
    assert first.total_quantity == 1
    assert second.total_quantity == 2
    _assert_persisted(live_cart, first)
    _assert_persisted(live_cart, second, owner=1)


def test_pg_http_concurrent_first_adds_one_success(live_cart_api):
    """Actual authenticated HTTP boundary: one success, two generic conflicts."""
    api = live_cart_api
    database = api[2]
    barrier = Barrier(3)

    def set_test_limits(_session, _transaction, connection):
        # Only active during this test, only on the guarded session factory.
        connection.exec_driver_sql(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        connection.exec_driver_sql(
            f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"
        )

    def request():
        barrier.wait(timeout=READY_SECONDS)
        return http_add(api)

    event.listen(database.session_factory, "after_begin", set_test_limits)
    try:
        with ThreadPoolExecutor(max_workers=3) as executor:
            workers = [executor.submit(request) for _ in range(3)]
            results = [worker.result(timeout=RESULT_SECONDS) for worker in workers]
    finally:
        event.remove(database.session_factory, "after_begin", set_test_limits)
    assert sorted(result.status_code for result in results) == [200, 409, 409]
    success = http_checked(
        next(result for result in results if result.status_code == 200)
    )
    for result in results:
        if result.status_code == 409:
            assert result.json()["error"]["code"] == "cart_version_conflict"
    assert success["revision"]["version"] == 1
    assert success["total_quantity"] == 1
    assert http_read(api) == success
    with database.session() as session:
        carts = session.scalars(select(Cart).where(Cart.user_id == api[3][0])).all()
        assert len(carts) == 1
        lines = session.scalars(
            select(CartItem).where(CartItem.cart_id == carts[0].id)
        ).all()
        assert len(lines) == 1 and lines[0].quantity == 1
