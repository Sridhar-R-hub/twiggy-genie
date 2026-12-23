"""Guarded PostgreSQL cart-service smoke tests with actual commit boundaries."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, select, text

from backend.app.core.exceptions import ApplicationError
from backend.app.models import (
    Address,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    Profile,
    ProfileAllergen,
    Restaurant,
    User,
)
from backend.app.services.availability import evaluate_restaurant_availability
from backend.app.services.cart import (
    CartRevision,
    add_to_cart,
    remove_from_cart,
    revalidate_cart,
    set_cart_quantity,
    view_cart,
)
from backend.scripts.verify_auth_database import CART_COMPATIBLE_REVISIONS

NOW = datetime(2026, 12, 23, 13, 30, tzinfo=UTC)
EMPTY = CartRevision(None, 0)


@pytest.fixture
def live_cart(auth_test_database):
    """Seed only two synthetic users on the already validated test endpoint.

    Select a real dish by current catalog metadata; never alter catalog rows.
    Cleanup deletes only the exact identities created by this fixture.
    The shared session fixture additionally checks all counts and fingerprints.
    """
    database = auth_test_database
    owners = (uuid4(), uuid4())
    emails = tuple(f"cart-service-{owner.hex}@example.test" for owner in owners)
    with database.transaction() as session:
        revision = session.scalar(
            text("SELECT version_num FROM public.alembic_version")
        )
        assert revision in CART_COMPATIBLE_REVISIONS, (
            "Cart revision required on isolated branch."
        )
        rows = session.execute(
            select(
                Dish.id,
                Dish.price_paise,
                Restaurant.open_hours,
                Restaurant.is_open,
                DishAllergen.allergen_id,
            )
            .select_from(Dish)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .join(DishAllergen, DishAllergen.dish_id == Dish.id)
            .where(
                Restaurant.city == "Bengaluru",
                Restaurant.is_open.is_(True),
                Dish.veg_type == "veg",
                Dish.allergen_metadata_status == "known",
            )
            .order_by(Dish.id, DishAllergen.allergen_id)
        ).all()
        candidate = next(
            (
                row
                for row in rows
                if evaluate_restaurant_availability(
                    is_open=row.is_open, open_hours=row.open_hours, now=NOW
                ).is_open
            ),
            None,
        )
        assert candidate is not None, "Expected an available vegetarian catalog dish."
        dish_id, price, _, _, allergen = candidate
        for owner, email in zip(owners, emails, strict=True):
            session.add(
                User(
                    id=owner,
                    email=email,
                    password_hash="unused-synthetic-fixture",
                    is_evaluation=True,
                )
            )
        session.flush()
        session.add_all(
            Profile(user_id=owner, diet="veg", city="Bengaluru") for owner in owners
        )
        session.flush()
    try:
        yield database, owners, dish_id, price, allergen
    finally:
        with database.transaction() as session:
            for owner, email in zip(owners, emails, strict=True):
                session.execute(
                    delete(User).where(
                        User.id == owner,
                        User.email == email,
                        User.is_evaluation.is_(True),
                    )
                )
        with database.session() as session:
            assert (
                session.scalar(
                    select(func.count()).select_from(User).where(User.id.in_(owners))
                )
                == 0
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Cart)
                    .where(Cart.user_id.in_(owners))
                )
                == 0
            )


def call(fixture, service, *, owner=0, **kwargs):
    database, owners, *_ = fixture
    with database.session() as session:
        return service(session, user_id=owners[owner], now=NOW, **kwargs)


def current(fixture, owner=0):
    return call(fixture, view_cart, owner=owner)


def add(fixture, *, owner=0, expected=EMPTY, quantity=1):
    return call(
        fixture,
        add_to_cart,
        owner=owner,
        expected=expected,
        dish_id=fixture[2],
        quantity=quantity,
    )


def test_live_cart_commits_and_exact_catalog_totals(live_cart):
    database, owners, dish_id, price, _ = live_cart
    assert current(live_cart).revision == EMPTY
    with database.session() as session:
        assert (
            session.scalar(
                select(func.count()).select_from(Cart).where(Cart.user_id == owners[0])
            )
            == 0
        )
    first = add(live_cart, quantity=3)
    assert first.revision.version == 1
    assert first.items[0].unit_price_paise == price
    assert first.subtotal_paise == 3 * price
    assert current(live_cart) == first
    second = call(
        live_cart,
        set_cart_quantity,
        expected=first.revision,
        dish_id=dish_id,
        quantity=2,
    )
    assert second.revision == CartRevision(first.revision.cart_id, 2)
    assert second.subtotal_paise == 2 * price
    removed = call(
        live_cart, remove_from_cart, expected=second.revision, dish_id=dish_id
    )
    assert removed.revision == CartRevision(first.revision.cart_id, 3)
    assert removed.items == ()
    assert current(live_cart) == removed
    with database.session() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(CartItem)
                .where(CartItem.cart_id == first.revision.cart_id)
            )
            == 0
        )


def test_live_cart_stale_and_foreign_revisions_rejected(live_cart):
    first = add(live_cart)
    second = add(live_cart, owner=1, quantity=2)
    assert first.revision.cart_id != second.revision.cart_id
    newest = add(live_cart, expected=first.revision)
    for revision in (EMPTY, first.revision, second.revision):
        with pytest.raises(ApplicationError) as exc:
            add(live_cart, expected=revision)
        assert exc.value.code == "cart_version_conflict"
        assert exc.value.status_code == 409
    assert current(live_cart) == newest
    assert current(live_cart, owner=1) == second


def test_live_cart_revalidates_stored_allergens(live_cart):
    database, owners, dish_id, _, allergen = live_cart
    first = add(live_cart, quantity=3)
    with database.transaction() as session:
        assert (
            session.scalar(
                select(Profile.user_id)
                .where(Profile.user_id == owners[0])
                .with_for_update()
            )
            == owners[0]
        )
        session.add(ProfileAllergen(user_id=owners[0], allergen_id=allergen))
    blocked = current(live_cart)
    assert blocked.has_blocked_items
    assert blocked.revision == first.revision
    assert "ALLERGEN_VIOLATION" in {issue.code for issue in blocked.items[0].issues}
    with pytest.raises(ApplicationError) as exc:
        add(live_cart, expected=blocked.revision)
    assert exc.value.code == "cart_item_ineligible"
    assert current(live_cart) == blocked
    reduced = call(
        live_cart,
        set_cart_quantity,
        expected=blocked.revision,
        dish_id=dish_id,
        quantity=1,
    )
    assert reduced.has_blocked_items
    assert reduced.revision.version == 2
    assert (
        call(
            live_cart, remove_from_cart, expected=reduced.revision, dish_id=dish_id
        ).items
        == ()
    )
    assert add(live_cart, owner=1).items[0].eligible


def test_live_cart_owned_default_address_and_city_mismatch(live_cart):
    database, owners, dish_id, *_ = live_cart
    first = add(live_cart)
    with database.transaction() as session:
        session.add(
            Address(
                user_id=owners[0],
                city="Mumbai",
                address="Synthetic fixture address",
                is_default=True,
            )
        )
    blocked = current(live_cart)
    assert blocked.delivery_city == "Mumbai"
    assert blocked.revision == first.revision
    assert "DELIVERY_CITY_MISMATCH" in {issue.code for issue in blocked.items[0].issues}
    with pytest.raises(ApplicationError) as exc:
        add(live_cart, expected=blocked.revision)
    assert exc.value.code == "cart_item_ineligible"
    assert current(live_cart) == blocked
    assert current(live_cart, owner=1).delivery_city == "Bengaluru"
    assert (
        call(
            live_cart, remove_from_cart, expected=blocked.revision, dish_id=dish_id
        ).items
        == ()
    )


def test_live_cart_commit_failure_rolls_back(live_cart):
    database, owners, dish_id, *_ = live_cart
    first = add(live_cart)
    with database.session_factory() as session:

        @event.listens_for(session, "before_commit")
        def fail_commit(_session):
            raise RuntimeError("Simulated transaction failure")

        with pytest.raises(RuntimeError, match="transaction failure"):
            add_to_cart(
                session,
                user_id=owners[0],
                expected=first.revision,
                dish_id=dish_id,
                quantity=2,
                now=NOW,
            )
        assert not session.in_transaction()
    assert current(live_cart) == first


def test_live_assessment_exact_price_and_unchanged_snapshot(live_cart):
    first = add(live_cart, quantity=2)
    budget = live_cart[3] * 2
    before = call(
        live_cart, revalidate_cart, expected=first.revision, max_subtotal_paise=budget
    )
    assert before.passed
    assert before.cart.subtotal_paise == budget
    repeat = call(
        live_cart,
        revalidate_cart,
        expected=first.revision,
        max_subtotal_paise=budget,
        expected_snapshot_hash=before.snapshot_hash,
    )
    assert repeat.passed
    assert repeat.snapshot_changed is False
    over = call(
        live_cart,
        revalidate_cart,
        expected=first.revision,
        max_subtotal_paise=budget - 1,
    )
    assert not over.passed
    assert {issue.code for issue in over.issues} == {"SUBTOTAL_BUDGET_EXCEEDED"}
    assert current(live_cart) == first


def test_live_assessment_changed_profile_blocks_current_snapshot(live_cart):
    database, owners, _, _, allergen = live_cart
    first = add(live_cart)
    before = call(live_cart, revalidate_cart, expected=first.revision)
    assert before.passed
    with database.transaction() as session:
        assert (
            session.scalar(
                select(Profile.user_id)
                .where(Profile.user_id == owners[0])
                .with_for_update()
            )
            == owners[0]
        )
        session.add(ProfileAllergen(user_id=owners[0], allergen_id=allergen))
    after = call(
        live_cart,
        revalidate_cart,
        expected=first.revision,
        expected_snapshot_hash=before.snapshot_hash,
    )
    assert not after.passed
    assert after.snapshot_changed
    assert {issue.code for issue in after.issues} == {
        "CART_HAS_BLOCKED_ITEMS",
        "CART_SNAPSHOT_CHANGED",
    }
    assert "ALLERGEN_VIOLATION" in {issue.code for issue in after.cart.items[0].issues}
    assert after.cart.revision == first.revision
    assert after.cart.subtotal_paise == first.subtotal_paise
    assert after.cart.items[0].quantity == 1


def test_live_assessment_is_owner_bound_and_version_bound(live_cart):
    first = add(live_cart)
    other = add(live_cart, owner=1)
    before = call(live_cart, revalidate_cart, expected=first.revision)
    foreign = call(live_cart, revalidate_cart, owner=1, expected=other.revision)
    assert before.snapshot_hash != foreign.snapshot_hash
    mismatch = call(
        live_cart,
        revalidate_cart,
        expected=first.revision,
        expected_snapshot_hash=foreign.snapshot_hash,
    )
    assert not mismatch.passed
    assert mismatch.snapshot_changed
    with pytest.raises(ApplicationError) as exc:
        call(live_cart, revalidate_cart, expected=other.revision)
    assert exc.value.code == "cart_version_conflict"
    newest = add(live_cart, expected=first.revision)
    with pytest.raises(ApplicationError) as exc:
        call(live_cart, revalidate_cart, expected=first.revision)
    assert exc.value.code == "cart_version_conflict"
    assert current(live_cart) == newest
    assert current(live_cart, owner=1) == other
