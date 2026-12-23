"""Real local persistence and Guardian tests for the shared cart service."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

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
from backend.app.services.cart import (
    MAX_DISTINCT_ITEMS,
    MAX_VERSION,
    CartRevision,
    add_to_cart,
    remove_from_cart,
    revalidate_cart,
    set_cart_quantity,
    view_cart,
)

NOW = datetime(2026, 12, 23, 13, 30, tzinfo=UTC)  # 19:00 IST
EMPTY = CartRevision(None, 0)


def new_dish(batch, dish_id, restaurant="R001", **overrides):
    values = dict(
        id=dish_id,
        restaurant_id=restaurant,
        source_batch_id=batch,
        name=f"Fixture dish {dish_id}",
        spice_level=2,
        veg_type="veg",
        jain_friendly=True,
        price_paise=12345,
        prep_minutes=15,
        rating=Decimal("4.5"),
        allergen_metadata_status="known",
    )
    values.update(overrides)
    return Dish(**values)


@pytest.fixture
def cart_service_db():
    """SQLAlchemy models with real SQLite FK and uniqueness enforcement.

    Only the catalog provenance and allergen dictionary are minimal SQL tables
    because their PostgreSQL regex CHECK syntax is not portable to SQLite.
    No official catalog data or remote database is touched.
    """
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    batch = uuid4()
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE ingestion_batches (id UUID PRIMARY KEY)"
        )
        connection.exec_driver_sql(
            "INSERT INTO ingestion_batches (id) VALUES (?)", (batch.hex,)
        )
        connection.exec_driver_sql("CREATE TABLE allergens (id TEXT PRIMARY KEY)")
        connection.exec_driver_sql(
            "INSERT INTO allergens (id) VALUES ('peanut'), ('dairy'), ('egg')"
        )
    Cart.metadata.create_all(
        engine,
        tables=[
            model.__table__
            for model in (
                User,
                Profile,
                ProfileAllergen,
                Address,
                Restaurant,
                Dish,
                DishAllergen,
                Cart,
                CartItem,
            )
        ],
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    owners = (uuid4(), uuid4())
    with factory.begin() as session:
        for owner in owners:
            session.add(
                User(
                    id=owner, email=f"{owner.hex}@example.test", password_hash="fixture"
                )
            )
        for restaurant_id, city, is_open, hours in (
            ("R001", "Bengaluru", True, "10:00-23:00"),
            ("R002", "Bengaluru", True, "10:00-23:00"),
            ("R003", "Mumbai", True, "10:00-23:00"),
            ("R004", "Bengaluru", False, "10:00-23:00"),
            ("R005", "Bengaluru", True, "10:00-12:00"),
            ("R006", "Bengaluru", True, "invalid"),
        ):
            session.add(
                Restaurant(
                    id=restaurant_id,
                    source_batch_id=batch,
                    name=f"Fixture {restaurant_id}",
                    city=city,
                    cuisine="Indian",
                    description="Fixture",
                    latitude=12.97,
                    longitude=77.59,
                    rating=Decimal("4.5"),
                    open_hours=hours,
                    is_open=is_open,
                    price_band=2,
                )
            )
        session.flush()
        session.add_all(
            [
                Profile(
                    user_id=owners[0],
                    diet="veg",
                    city="Bengaluru",
                    default_budget_paise=20000,
                ),
                Profile(user_id=owners[1], diet="nonveg", city="Bengaluru"),
            ]
        )
        session.add_all(
            [
                new_dish(batch, "D0001"),
                new_dish(batch, "D0002", "R002", price_paise=9999),
                new_dish(batch, "D0003", veg_type="nonveg", jain_friendly=False),
                new_dish(batch, "D0004"),
                new_dish(batch, "D0005", allergen_metadata_status="unknown"),
                new_dish(batch, "D0006", jain_friendly=False),
                new_dish(batch, "D0007", "R003"),
                new_dish(batch, "D0008", "R004"),
                new_dish(batch, "D0009", "R005"),
                new_dish(batch, "D0010", "R006"),
            ]
        )
        session.flush()
        session.add_all(
            [
                ProfileAllergen(user_id=owners[0], allergen_id="peanut"),
                DishAllergen(dish_id="D0004", allergen_id="dairy"),
                DishAllergen(dish_id="D0004", allergen_id="peanut"),
            ]
        )
    try:
        yield factory, owners, batch
    finally:
        engine.dispose()


def call(db, service, *, owner=0, **kwargs):
    factory, owners, _ = db
    with factory() as session:
        return service(session, user_id=owners[owner], now=NOW, **kwargs)


def add(db, *, owner=0, expected=EMPTY, dish_id="D0001", quantity=1):
    return call(
        db,
        add_to_cart,
        owner=owner,
        expected=expected,
        dish_id=dish_id,
        quantity=quantity,
    )


def view(db, owner=0):
    return call(db, view_cart, owner=owner)


def counts(db):
    factory, _, _ = db
    with factory() as session:
        return tuple(
            session.scalar(select(func.count()).select_from(model))
            for model in (Cart, CartItem)
        )


def assert_error(exc, code, status):
    assert exc.value.code == code
    assert exc.value.status_code == status


def test_empty_view_does_not_persist(cart_service_db):
    current = view(cart_service_db)
    assert current.revision == EMPTY
    assert current.items == ()
    assert current.subtotal_paise == 0
    assert current.total_quantity == 0
    assert current.over_default_budget is False
    assert counts(cart_service_db) == (0, 0)


def test_add_merge_quantity_and_exact_paise(cart_service_db):
    first = add(cart_service_db, quantity=2)
    assert first.revision.cart_id is not None
    assert first.revision.version == 1
    assert first.subtotal_paise == 24690
    assert first.over_default_budget is True  # Advisory, not an enforced max.
    assert first.items[0].eligible
    second = add(cart_service_db, expected=first.revision, quantity=3)
    assert second.revision == CartRevision(first.revision.cart_id, 2)
    assert second.total_quantity == 5
    assert second.items[0].quantity == 5
    assert second.items[0].unit_price_paise == 12345
    assert second.items[0].line_subtotal_paise == 61725
    assert second.subtotal_paise == 61725
    assert counts(cart_service_db) == (1, 1)
    assert view(cart_service_db) == second


def test_absolute_edit_remove_and_empty_cart_retains_identity(cart_service_db):
    first = add(cart_service_db, quantity=5)
    updated = call(
        cart_service_db,
        set_cart_quantity,
        expected=first.revision,
        dish_id="D0001",
        quantity=2,
    )
    assert updated.total_quantity == 2
    unchanged = call(
        cart_service_db,
        set_cart_quantity,
        expected=updated.revision,
        dish_id="D0001",
        quantity=2,
    )
    assert unchanged == updated
    removed = call(
        cart_service_db, remove_from_cart, expected=updated.revision, dish_id="D0001"
    )
    assert removed.revision == CartRevision(first.revision.cart_id, 3)
    assert removed.subtotal_paise == 0
    assert counts(cart_service_db) == (1, 0)
    assert view(cart_service_db) == removed
    assert add(cart_service_db, expected=removed.revision).revision.version == 4


def test_multiple_same_city_restaurants_deterministic_order(cart_service_db):
    first = add(cart_service_db, dish_id="D0002", quantity=3)
    second = add(cart_service_db, expected=first.revision, quantity=2)
    assert [item.dish_id for item in second.items] == ["D0001", "D0002"]
    assert [item.restaurant_id for item in second.items] == ["R001", "R002"]
    assert second.subtotal_paise == 54687


def test_conflicts_preserve_original_state(cart_service_db):
    first = add(cart_service_db)
    second = add(cart_service_db, expected=first.revision)
    for stale in (
        EMPTY,
        first.revision,
        CartRevision(uuid4(), second.revision.version),
    ):
        with pytest.raises(ApplicationError) as conflict:
            add(cart_service_db, expected=stale)
        assert_error(conflict, "cart_version_conflict", 409)
    assert view(cart_service_db) == second


def test_other_owner_cannot_access_or_mutate_cart(cart_service_db):
    first = add(cart_service_db)
    second = add(cart_service_db, owner=1, dish_id="D0003")
    assert second.revision.cart_id != first.revision.cart_id
    for service, extra in (
        (add_to_cart, {"quantity": 1}),
        (set_cart_quantity, {"quantity": 1}),
        (remove_from_cart, {}),
    ):
        with pytest.raises(ApplicationError) as conflict:
            call(
                cart_service_db,
                service,
                owner=1,
                expected=first.revision,
                dish_id="D0001",
                **extra,
            )
        assert_error(conflict, "cart_version_conflict", 409)
    assert view(cart_service_db) == first
    assert view(cart_service_db, owner=1) == second


def test_closed_cart_identity_never_matches_new_cart(cart_service_db):
    first = add(cart_service_db)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        cart = session.get(Cart, first.revision.cart_id)
        cart.status = "abandoned"
        cart.closed_at = datetime.now(UTC) + timedelta(minutes=1)
    assert view(cart_service_db).revision == EMPTY
    second = add(cart_service_db)
    assert second.revision.version == first.revision.version == 1
    assert second.revision.cart_id != first.revision.cart_id
    with pytest.raises(ApplicationError) as exc:
        add(cart_service_db, expected=first.revision)
    assert_error(exc, "cart_version_conflict", 409)
    assert counts(cart_service_db) == (2, 2)


@pytest.mark.parametrize("quantity", [0, -1, 100, 1.0, True, "2", None])
def test_invalid_quantity_is_not_coerced(cart_service_db, quantity):
    with pytest.raises(ValueError, match="Quantity"):
        add(cart_service_db, quantity=quantity)
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize("dish_id", ["", " D0001", "D0001 ", None, 123, "D" * 129])
def test_invalid_identifier_never_creates_cart(cart_service_db, dish_id):
    with pytest.raises(ValueError, match="identifier"):
        add(cart_service_db, dish_id=dish_id)
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize(
    "cart_id, version",
    [
        (None, 1),
        (None, -1),
        (None, True),
        (None, 0.0),
        (uuid4(), 0),
        (uuid4(), MAX_VERSION + 1),
        ("invalid", 1),
    ],
)
def test_invalid_revision(cart_id, version):
    with pytest.raises(ValueError):
        CartRevision(cart_id, version)


def test_quantity_overflow_rejected_atomically(cart_service_db):
    first = add(cart_service_db, quantity=99)
    with pytest.raises(ApplicationError) as exc:
        add(cart_service_db, expected=first.revision)
    assert_error(exc, "cart_quantity_limit", 422)
    assert view(cart_service_db) == first


def test_maximum_distinct_items(cart_service_db):
    factory, _, batch = cart_service_db
    with factory.begin() as session:
        session.add_all(
            new_dish(batch, f"D{1000 + i}") for i in range(MAX_DISTINCT_ITEMS + 1)
        )
    result = view(cart_service_db)
    for i in range(MAX_DISTINCT_ITEMS):
        result = add(cart_service_db, expected=result.revision, dish_id=f"D{1000 + i}")
    with pytest.raises(ApplicationError) as exc:
        add(
            cart_service_db,
            expected=result.revision,
            dish_id=f"D{1000 + MAX_DISTINCT_ITEMS}",
        )
    assert_error(exc, "cart_size_limit", 422)
    assert view(cart_service_db) == result
    # Existing lines can still be changed at the distinct-item limit.
    assert (
        add(cart_service_db, expected=result.revision, dish_id="D1000").total_quantity
        == MAX_DISTINCT_ITEMS + 1
    )


@pytest.mark.parametrize("service", [set_cart_quantity, remove_from_cart])
def test_nonexistent_line_is_not_implicitly_created(cart_service_db, service):
    kwargs = {"quantity": 2} if service is set_cart_quantity else {}
    with pytest.raises(ApplicationError) as exc:
        call(cart_service_db, service, expected=EMPTY, dish_id="D0001", **kwargs)
    assert_error(exc, "cart_item_not_found", 404)
    assert counts(cart_service_db) == (0, 0)


def test_nonexistent_dish_rejected(cart_service_db):
    with pytest.raises(ApplicationError) as exc:
        add(cart_service_db, dish_id="D9999")
    assert_error(exc, "dish_not_found", 404)
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize(
    "dish_id, message",
    [
        ("D0003", "dietary restrictions"),
        ("D0004", "restricted allergen"),
        ("D0005", "insufficient"),
        ("D0007", "different city"),
        ("D0008", "marked closed"),
        ("D0009", "outside its operating hours"),
        ("D0010", "cannot be verified"),
    ],
)
def test_unsafe_first_add_does_not_create_cart(cart_service_db, dish_id, message):
    with pytest.raises(ApplicationError, match=message) as exc:
        add(cart_service_db, dish_id=dish_id)
    assert_error(exc, "cart_item_ineligible", 422)
    assert counts(cart_service_db) == (0, 0)


def test_jain_preference_is_enforced(cart_service_db):
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(Profile, owners[0]).diet = "jain"
    with pytest.raises(ApplicationError, match="dietary restrictions"):
        add(cart_service_db, dish_id="D0006")
    assert add(cart_service_db).items[0].eligible


def test_current_catalog_price_read_without_cart_version_change(cart_service_db):
    first = add(cart_service_db, quantity=2)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Dish, "D0001").price_paise = 10001
    current = view(cart_service_db)
    assert current.revision == first.revision
    assert current.subtotal_paise == 20002
    assert first.subtotal_paise == 24690


def test_updated_allergies_flag_existing_line_and_block_increase(cart_service_db):
    first = add(cart_service_db, owner=1, dish_id="D0004", quantity=3)
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.add(ProfileAllergen(user_id=owners[1], allergen_id="dairy"))
    blocked = view(cart_service_db, owner=1)
    assert blocked.revision == first.revision
    assert blocked.has_blocked_items
    assert blocked.items[0].quantity == 3
    assert "ALLERGEN_VIOLATION" in {issue.code for issue in blocked.items[0].issues}
    for service in (add_to_cart, set_cart_quantity):
        with pytest.raises(ApplicationError, match="restricted allergen"):
            call(
                cart_service_db,
                service,
                owner=1,
                expected=first.revision,
                dish_id="D0004",
                quantity=4,
            )
    assert view(cart_service_db, owner=1) == blocked
    reduced = call(
        cart_service_db,
        set_cart_quantity,
        owner=1,
        expected=blocked.revision,
        dish_id="D0004",
        quantity=1,
    )
    assert reduced.has_blocked_items
    assert reduced.revision.version == 2
    removed = call(
        cart_service_db,
        remove_from_cart,
        owner=1,
        expected=reduced.revision,
        dish_id="D0004",
    )
    assert removed.items == ()
    assert removed.revision.version == 3


def test_default_address_is_owned_and_overrides_profile_city(cart_service_db):
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.add(
            Address(
                user_id=owners[1],
                address="Fixture home",
                city="Mumbai",
                is_default=True,
            )
        )
    assert view(cart_service_db).delivery_city == "Bengaluru"
    assert view(cart_service_db, owner=1).delivery_city == "Mumbai"
    with pytest.raises(ApplicationError, match="different city"):
        add(cart_service_db, owner=1)
    assert add(cart_service_db, owner=1, dish_id="D0007").items[0].eligible


def test_missing_location_and_profile_fail_closed_but_allow_removal(cart_service_db):
    first = add(cart_service_db)
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(Profile, owners[0]).city = None
    assert view(cart_service_db).has_blocked_items
    with pytest.raises(ApplicationError, match="Choose a delivery city"):
        add(cart_service_db, expected=first.revision)
    with factory.begin() as session:
        session.execute(delete(Profile).where(Profile.user_id == owners[0]))
    current = view(cart_service_db)
    assert "PROFILE_REQUIRED" in {issue.code for issue in current.issues}
    with pytest.raises(ApplicationError, match="Complete your profile"):
        add(cart_service_db, expected=first.revision)
    assert (
        call(
            cart_service_db, remove_from_cart, expected=first.revision, dish_id="D0001"
        ).items
        == ()
    )


def test_closed_restaurant_after_add_blocks_increase_not_removal(cart_service_db):
    first = add(cart_service_db, quantity=3)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Restaurant, "R001").is_open = False
    assert view(cart_service_db).has_blocked_items
    with pytest.raises(ApplicationError, match="marked closed"):
        add(cart_service_db, expected=first.revision)
    reduced = call(
        cart_service_db,
        set_cart_quantity,
        expected=first.revision,
        dish_id="D0001",
        quantity=2,
    )
    assert reduced.items[0].quantity == 2
    assert reduced.has_blocked_items


def test_inactive_and_missing_users_are_rejected(cart_service_db):
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(User, owners[0]).is_active = False
    for user_id in (owners[0], uuid4()):
        with factory() as session, pytest.raises(ApplicationError) as exc:
            view_cart(session, user_id=user_id, now=NOW)
        assert_error(exc, "authentication_failed", 401)
        assert exc.value.headers == {"WWW-Authenticate": "Bearer"}
        with factory() as session, pytest.raises(ApplicationError) as exc:
            add_to_cart(
                session, user_id=user_id, expected=EMPTY, dish_id="D0001", now=NOW
            )
        assert_error(exc, "authentication_failed", 401)
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize("existing", [False, True])
def test_commit_failure_rolls_back_cart_and_line(cart_service_db, existing):
    previous = add(cart_service_db) if existing else view(cart_service_db)
    factory, owners, _ = cart_service_db
    with factory() as session:

        @event.listens_for(session, "before_commit")
        def fail_commit(_session):
            raise RuntimeError("Simulated commit failure")

        with pytest.raises(RuntimeError, match="commit failure"):
            add_to_cart(
                session,
                user_id=owners[0],
                expected=previous.revision,
                dish_id="D0001",
                now=NOW,
            )
        assert not session.in_transaction()
    assert view(cart_service_db) == previous
    assert counts(cart_service_db) == ((1, 1) if existing else (0, 0))


def test_service_does_not_commit_caller_owned_transaction(cart_service_db):
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        with pytest.raises(InvalidRequestError):
            view_cart(session, user_id=owners[0], now=NOW)
        assert session.in_transaction()


def test_naive_time_rejected_without_creation(cart_service_db):
    factory, owners, _ = cart_service_db
    with factory() as session, pytest.raises(ValueError, match="timezone-aware"):
        add_to_cart(
            session,
            user_id=owners[0],
            expected=EMPTY,
            dish_id="D0001",
            now=NOW.replace(tzinfo=None),
        )
    assert counts(cart_service_db) == (0, 0)


# Phase 9.4: whole-cart revalidation, independent of the cart edit version.
def assess(db, expected, *, owner=0, now=NOW, **kwargs):
    factory, owners, _ = db
    with factory() as session:
        return revalidate_cart(
            session, user_id=owners[owner], expected=expected, now=now, **kwargs
        )


def issue_codes(result):
    return {issue.code for issue in result.issues}


def test_assessment_empty_cart_has_no_side_effects(cart_service_db):
    result = assess(cart_service_db, EMPTY)
    assert not result.passed
    assert issue_codes(result) == {"CART_EMPTY"}
    assert result.cart.subtotal_paise == 0
    assert result.snapshot_changed is None
    assert counts(cart_service_db) == (0, 0)
    first = add(cart_service_db)
    empty = call(
        cart_service_db, remove_from_cart, expected=first.revision, dish_id="D0001"
    )
    result = assess(cart_service_db, empty.revision)
    assert not result.passed
    assert "CART_EMPTY" in issue_codes(result)
    assert counts(cart_service_db) == (1, 0)


def test_assessment_stable_hash_and_read_only(cart_service_db):
    first = add(cart_service_db, quantity=2)
    result = assess(cart_service_db, first.revision)
    assert result.passed
    assert result.cart == first
    assert result.cart.over_default_budget is True  # Not a hard limit.
    assert result.checked_at == NOW
    assert len(result.snapshot_hash) == 64
    assert int(result.snapshot_hash, 16) > 0
    repeated = assess(
        cart_service_db,
        first.revision,
        now=NOW + timedelta(minutes=10),
        expected_snapshot_hash=result.snapshot_hash,
    )
    assert repeated.passed
    assert repeated.snapshot_changed is False
    assert repeated.snapshot_hash == result.snapshot_hash
    assert repeated.checked_at != result.checked_at
    assert view(cart_service_db) == first
    assert counts(cart_service_db) == (1, 1)


@pytest.mark.parametrize(
    "limit, passed",
    [(0, False), (12344, False), (12345, True), (12346, True), (MAX_VERSION, True)],
)
def test_assessment_explicit_subtotal_limit(cart_service_db, limit, passed):
    first = add(cart_service_db)
    result = assess(cart_service_db, first.revision, max_subtotal_paise=limit)
    assert result.max_subtotal_paise == limit
    assert result.passed is passed
    assert ("SUBTOTAL_BUDGET_EXCEEDED" in issue_codes(result)) is not passed
    assert result.cart == first


@pytest.mark.parametrize("limit", [-1, True, 1.0, "100", MAX_VERSION + 1])
def test_assessment_rejects_invalid_subtotal_limits(cart_service_db, limit):
    with pytest.raises(ValueError, match="subtotal limit"):
        assess(cart_service_db, EMPTY, max_subtotal_paise=limit)
    assert counts(cart_service_db) == (0, 0)


@pytest.mark.parametrize(
    "digest", ["", "a" * 63, "a" * 65, "A" * 64, "z" * 64, 123, True]
)
def test_assessment_rejects_invalid_expected_hash(cart_service_db, digest):
    with pytest.raises(ValueError, match="snapshot hash"):
        assess(cart_service_db, EMPTY, expected_snapshot_hash=digest)
    assert counts(cart_service_db) == (0, 0)


def test_assessment_explicit_limit_changes_snapshot(cart_service_db):
    first = add(cart_service_db)
    result = assess(cart_service_db, first.revision, max_subtotal_paise=20000)
    changed = assess(
        cart_service_db,
        first.revision,
        max_subtotal_paise=25000,
        expected_snapshot_hash=result.snapshot_hash,
    )
    assert not changed.passed
    assert changed.snapshot_changed is True
    assert issue_codes(changed) == {"CART_SNAPSHOT_CHANGED"}
    assert changed.cart == first


def test_assessment_detects_price_change_without_version_change(cart_service_db):
    first = add(cart_service_db)
    before = assess(cart_service_db, first.revision, max_subtotal_paise=12500)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Dish, "D0001").price_paise = 13500
    after = assess(
        cart_service_db,
        first.revision,
        max_subtotal_paise=12500,
        expected_snapshot_hash=before.snapshot_hash,
    )
    assert not after.passed
    assert after.cart.revision == first.revision
    assert after.cart.subtotal_paise == 13500
    assert after.snapshot_changed
    assert issue_codes(after) == {"CART_SNAPSHOT_CHANGED", "SUBTOTAL_BUDGET_EXCEEDED"}
    fresh = assess(cart_service_db, first.revision, max_subtotal_paise=14000)
    assert fresh.passed
    assert fresh.snapshot_hash != before.snapshot_hash


def test_assessment_detects_offsetting_prices_even_when_total_matches(cart_service_db):
    first = add(cart_service_db)
    second = add(cart_service_db, expected=first.revision, dish_id="D0002")
    before = assess(cart_service_db, second.revision)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Dish, "D0001").price_paise += 100
        session.get(Dish, "D0002").price_paise -= 100
    after = assess(
        cart_service_db, second.revision, expected_snapshot_hash=before.snapshot_hash
    )
    assert after.cart.subtotal_paise == before.cart.subtotal_paise
    assert after.cart.revision == before.cart.revision
    assert issue_codes(after) == {"CART_SNAPSHOT_CHANGED"}


def test_assessment_detects_preference_change_even_if_still_eligible(cart_service_db):
    first = add(cart_service_db)
    before = assess(cart_service_db, first.revision)
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(Profile, owners[0]).diet = "jain"  # Fixture D0001 is compatible.
    after = assess(
        cart_service_db, first.revision, expected_snapshot_hash=before.snapshot_hash
    )
    assert after.cart.items[0].eligible
    assert issue_codes(after) == {"CART_SNAPSHOT_CHANGED"}
    assert after.cart.revision == first.revision


def test_assessment_detects_diet_and_allergen_changes_without_removal(cart_service_db):
    first = add(cart_service_db, owner=1, dish_id="D0003")
    second = add(cart_service_db, owner=1, expected=first.revision, dish_id="D0004")
    before = assess(cart_service_db, second.revision, owner=1)
    assert before.passed
    assert before.cart.items[1].allergens == ("dairy", "peanut")
    assert before.cart.items[1].allergen_metadata_status == "known"
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.get(Profile, owners[1]).diet = "veg"
        session.add(ProfileAllergen(user_id=owners[1], allergen_id="dairy"))
    after = assess(
        cart_service_db,
        second.revision,
        owner=1,
        expected_snapshot_hash=before.snapshot_hash,
    )
    assert not after.passed
    assert issue_codes(after) == {"CART_HAS_BLOCKED_ITEMS", "CART_SNAPSHOT_CHANGED"}
    assert issue_codes(after.cart.items[0]) == {"DIET_VIOLATION"}
    assert issue_codes(after.cart.items[1]) == {"ALLERGEN_VIOLATION"}
    assert after.cart.revision == second.revision
    assert [line.quantity for line in after.cart.items] == [1, 1]
    assert counts(cart_service_db) == (1, 2)


def test_assessment_detects_catalog_allergen_metadata_changes(cart_service_db):
    first = add(cart_service_db)
    before = assess(cart_service_db, first.revision)
    factory, _, _ = cart_service_db
    with factory.begin() as session:
        session.get(Dish, "D0001").allergen_metadata_status = "unknown"
    after = assess(
        cart_service_db, first.revision, expected_snapshot_hash=before.snapshot_hash
    )
    assert "CART_HAS_BLOCKED_ITEMS" in issue_codes(after)
    assert after.snapshot_changed
    assert after.cart.items[0].allergen_metadata_status == "unknown"
    assert "UNKNOWN_ALLERGEN_METADATA" in issue_codes(after.cart.items[0])


def test_assessment_detects_operating_hours_transition(cart_service_db):
    first = add(cart_service_db)
    before = assess(cart_service_db, first.revision)
    after = assess(
        cart_service_db,
        first.revision,
        now=NOW + timedelta(hours=4),
        expected_snapshot_hash=before.snapshot_hash,
    )
    assert after.checked_at != before.checked_at
    assert after.snapshot_changed
    assert not after.passed
    assert "OUTSIDE_OPERATING_HOURS" in issue_codes(after.cart.items[0])
    assert after.cart.revision == first.revision


def test_assessment_distinguishes_same_city_default_addresses(cart_service_db):
    first = add(cart_service_db)
    before = assess(cart_service_db, first.revision)
    factory, owners, _ = cart_service_db
    with factory.begin() as session:
        session.add(
            Address(
                user_id=owners[0],
                address="Private fixture address",
                city="Bengaluru",
                is_default=True,
            )
        )
    after = assess(
        cart_service_db, first.revision, expected_snapshot_hash=before.snapshot_hash
    )
    assert after.cart == before.cart  # Same city and priced items.
    assert issue_codes(after) == {"CART_SNAPSHOT_CHANGED"}
    assert "Private fixture address" not in repr(after)


def test_assessment_rejects_stale_and_foreign_revisions_and_hashes(cart_service_db):
    first = add(cart_service_db)
    other = add(cart_service_db, owner=1)
    own_snapshot = assess(cart_service_db, first.revision)
    other_snapshot = assess(cart_service_db, other.revision, owner=1)
    assert own_snapshot.snapshot_hash != other_snapshot.snapshot_hash
    mismatched = assess(
        cart_service_db,
        first.revision,
        expected_snapshot_hash=other_snapshot.snapshot_hash,
    )
    assert issue_codes(mismatched) == {"CART_SNAPSHOT_CHANGED"}
    with pytest.raises(ApplicationError) as exc:
        assess(cart_service_db, other.revision)
    assert_error(exc, "cart_version_conflict", 409)
    newest = add(cart_service_db, expected=first.revision)
    with pytest.raises(ApplicationError) as exc:
        assess(cart_service_db, first.revision)
    assert_error(exc, "cart_version_conflict", 409)
    assert view(cart_service_db) == newest


def test_assessment_missing_price_fails_closed(cart_service_db, monkeypatch):
    from backend.app.services import cart as cart_service

    first = add(cart_service_db)
    monkeypatch.setattr(cart_service, "_catalog", lambda *_args: {})
    after = assess(cart_service_db, first.revision, max_subtotal_paise=99999)
    assert not after.passed
    assert after.cart.subtotal_paise is None
    assert after.cart.items[0].unit_price_paise is None
    assert after.cart.items[0].allergens is None
    assert "CART_PRICE_UNAVAILABLE" in issue_codes(after)
    assert "CART_HAS_BLOCKED_ITEMS" in issue_codes(after)
    assert "CATALOG_ITEM_UNAVAILABLE" in issue_codes(after.cart.items[0])
    assert counts(cart_service_db) == (1, 1)
