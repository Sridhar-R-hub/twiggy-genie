"""Owner-scoped, transactional cart edits shared by future REST and MCP callers."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ApplicationError
from backend.app.guardrails.food_safety import (
    FoodSafetyError,
    evaluate_food_safety,
)
from backend.app.models import (
    Address,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    Profile,
    Restaurant,
    User,
)
from backend.app.services.availability import (
    current_utc_time,
    evaluate_restaurant_availability,
    to_restaurant_time,
)
from backend.app.services.geospatial import LocationResolutionError, normalize_city
from backend.app.services.user_preferences import (
    UserPreferences,
    UserPreferencesNotFoundError,
    load_user_preferences,
)

MAX_LINE_QUANTITY = 99
MAX_DISTINCT_ITEMS = 50
MAX_VERSION = 2**63 - 1
SNAPSHOT_FORMAT = "twiggy-cart-merchandise-v2"


@dataclass(frozen=True, slots=True)
class CartRevision:
    """Identity and version from the last view; (None, 0) means no active cart."""

    cart_id: UUID | None
    version: int

    def __post_init__(self) -> None:
        if type(self.version) is not int or not 0 <= self.version <= MAX_VERSION:
            raise ValueError("Invalid cart version.")
        if self.cart_id is None:
            if self.version != 0:
                raise ValueError("An absent cart must have version zero.")
        elif not isinstance(self.cart_id, UUID) or self.version == 0:
            raise ValueError("A persisted cart requires a UUID and positive version.")


@dataclass(frozen=True, slots=True)
class CartIssue:
    """A deterministic, client-safe eligibility reason."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class CartLine:
    dish_id: str
    dish_name: str | None
    restaurant_id: str | None
    restaurant_name: str | None
    quantity: int
    unit_price_paise: int | None
    line_subtotal_paise: int | None
    issues: tuple[CartIssue, ...]
    veg_type: str | None = None
    jain_friendly: bool | None = None
    allergens: tuple[str, ...] | None = None
    allergen_metadata_status: str | None = None
    item_id: UUID | None = None

    @property
    def eligible(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class CartView:
    """Current catalog-price snapshot, not an order quote or confirmation."""

    revision: CartRevision
    items: tuple[CartLine, ...]
    delivery_city: str | None
    default_budget_paise: int | None
    subtotal_paise: int | None
    over_default_budget: bool | None
    issues: tuple[CartIssue, ...]

    @property
    def total_quantity(self) -> int:
        return sum(item.quantity for item in self.items)

    @property
    def has_blocked_items(self) -> bool:
        return any(not item.eligible for item in self.items)


@dataclass(frozen=True, slots=True)
class CartValidation:
    """Whole-cart merchandise assessment, never an order or consent token."""

    cart: CartView
    snapshot_hash: str
    checked_at: datetime
    max_subtotal_paise: int | None
    snapshot_changed: bool | None
    issues: tuple[CartIssue, ...]

    @property
    def passed(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class _Context:
    preferences: UserPreferences | None
    city: str | None
    issues: tuple[CartIssue, ...]
    default_address_id: UUID | None


@dataclass(frozen=True, slots=True)
class _FoodRecord:
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    city: str
    price_paise: int
    veg_type: str
    jain_friendly: bool
    allergen_metadata_status: str
    is_open: bool
    open_hours: str
    allergens: tuple[str, ...]


def _error(code: str, message: str, status_code: int = 409) -> ApplicationError:
    return ApplicationError(message, status_code=status_code, code=code)


def _validate_user(user_id: UUID) -> None:
    if not isinstance(user_id, UUID):
        raise ValueError("A verified user UUID is required.")


def _validate_edit(expected: CartRevision, quantity: int) -> None:
    if not isinstance(expected, CartRevision):
        raise ValueError("An expected cart revision is required.")
    if type(quantity) is not int or not 1 <= quantity <= MAX_LINE_QUANTITY:
        raise ValueError("Quantity must be an integer between 1 and 99.")


def _lock_context(session: Session, user_id: UUID) -> _Context:
    """Acquire owner then profile locks, matching current address/profile writers."""
    locked = session.scalar(
        select(User.id)
        .where(User.id == user_id, User.is_active.is_(True))
        .with_for_update()
    )
    if locked is None:
        raise ApplicationError(
            "Authentication failed.",
            status_code=401,
            code="authentication_failed",
            headers={"WWW-Authenticate": "Bearer"},
        )

    profile_id = session.scalar(
        select(Profile.user_id).where(Profile.user_id == user_id).with_for_update()
    )
    issues: list[CartIssue] = []
    preferences = None
    if profile_id is None:
        issues.append(CartIssue("PROFILE_REQUIRED", "Complete your profile first."))
    else:
        try:
            preferences = load_user_preferences(session, user_id=user_id)
        except (FoodSafetyError, UserPreferencesNotFoundError):
            issues.append(
                CartIssue("INVALID_PREFERENCES", "Stored food preferences are invalid.")
            )

    default_address = session.execute(
        select(Address.id, Address.city).where(
            Address.user_id == user_id, Address.is_default.is_(True)
        )
    ).one_or_none()
    requested_city = (
        default_address.city
        if default_address is not None
        else (preferences.city if preferences is not None else None)
    )
    city = None
    if requested_city is None:
        issues.append(
            CartIssue("DELIVERY_LOCATION_REQUIRED", "Choose a delivery city.")
        )
    else:
        try:
            city = normalize_city(requested_city)
        except LocationResolutionError:
            issues.append(
                CartIssue(
                    "INVALID_DELIVERY_LOCATION", "Delivery city is not supported."
                )
            )
    return _Context(
        preferences,
        city,
        tuple(issues),
        default_address.id if default_address is not None else None,
    )


def _lock_cart(session: Session, user_id: UUID) -> Cart | None:
    return session.scalar(
        select(Cart)
        .where(Cart.user_id == user_id, Cart.status == "active")
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _revision(cart: Cart | None) -> CartRevision:
    return CartRevision(cart.id, cart.version) if cart else CartRevision(None, 0)


def _require_revision(cart: Cart | None, expected: CartRevision) -> None:
    if _revision(cart) != expected:
        # Do not distinguish a foreign cart UUID from any other stale UUID.
        raise _error(
            "cart_version_conflict", "Cart changed. Refresh it before editing."
        )


def _items(session: Session, cart: Cart | None) -> list[CartItem]:
    if cart is None:
        return []
    return list(
        session.scalars(
            select(CartItem)
            .where(CartItem.cart_id == cart.id)
            .order_by(CartItem.dish_id)
            .execution_options(populate_existing=True)
        )
    )


def _catalog(session: Session, ids: set[str]) -> dict[str, _FoodRecord]:
    """One allowlisted, parameterized snapshot of dishes and every declared allergen."""
    if not ids:
        return {}
    statement = (
        select(
            Dish.id.label("dish_id"),
            Dish.name.label("dish_name"),
            Restaurant.id.label("restaurant_id"),
            Restaurant.name.label("restaurant_name"),
            Restaurant.city,
            Dish.price_paise,
            Dish.veg_type,
            Dish.jain_friendly,
            Dish.allergen_metadata_status,
            Restaurant.is_open,
            Restaurant.open_hours,
            DishAllergen.allergen_id,
        )
        .select_from(Dish)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .outerjoin(DishAllergen, DishAllergen.dish_id == Dish.id)
        .where(Dish.id.in_(sorted(ids)))
        .order_by(Dish.id, DishAllergen.allergen_id)
    )
    details: dict[str, dict] = {}
    allergens: dict[str, list[str]] = {}
    for row in session.execute(statement).mappings():
        dish_id = row["dish_id"]
        if dish_id not in details:
            details[dish_id] = {k: v for k, v in row.items() if k != "allergen_id"}
            allergens[dish_id] = []
        if row["allergen_id"] is not None:
            allergens[dish_id].append(row["allergen_id"])
    return {
        dish_id: _FoodRecord(**record, allergens=tuple(allergens[dish_id]))
        for dish_id, record in details.items()
    }


def _line_view(
    dish_id: str,
    quantity: int,
    record: _FoodRecord | None,
    context: _Context,
    now: datetime,
    item_id: UUID | None = None,
) -> CartLine:
    issues = list(context.issues)
    valid_quantity = type(quantity) is int and 1 <= quantity <= MAX_LINE_QUANTITY
    if not valid_quantity:
        issues.append(CartIssue("INVALID_QUANTITY", "Cart item quantity is invalid."))
    if record is None:
        issues.append(
            CartIssue("CATALOG_ITEM_UNAVAILABLE", "Dish information is unavailable.")
        )
        return CartLine(
            dish_id,
            None,
            None,
            None,
            quantity,
            None,
            None,
            tuple(issues),
            item_id=item_id,
        )
    if context.preferences is not None:
        decision = evaluate_food_safety(
            preferences=context.preferences.safety,
            veg_type=record.veg_type,
            jain_friendly=record.jain_friendly,
            allergens=record.allergens,
            allergen_metadata_status=record.allergen_metadata_status,
        )
        issues.extend(CartIssue(v.code, v.message) for v in decision.violations)
    if context.city is not None and record.city != context.city:
        issues.append(
            CartIssue("DELIVERY_CITY_MISMATCH", "Restaurant is in a different city.")
        )
    availability = evaluate_restaurant_availability(
        is_open=record.is_open, open_hours=record.open_hours, now=now
    )
    if not availability.is_open:
        reason = {
            "catalog_closed": "Restaurant is marked closed.",
            "invalid_operating_hours": "Restaurant operating hours cannot be verified.",
            "outside_operating_hours": "Restaurant is outside its operating hours.",
        }[availability.reason]
        issues.append(CartIssue(availability.reason.upper(), reason))
    price = record.price_paise
    if type(price) is not int or price <= 0:
        issues.append(CartIssue("INVALID_PRICE", "The catalog price is unavailable."))
        price = None
    return CartLine(
        dish_id=dish_id,
        dish_name=record.dish_name,
        restaurant_id=record.restaurant_id,
        restaurant_name=record.restaurant_name,
        quantity=quantity,
        unit_price_paise=price,
        line_subtotal_paise=price * quantity
        if price is not None and valid_quantity
        else None,
        issues=tuple(issues),
        veg_type=record.veg_type,
        jain_friendly=record.jain_friendly,
        allergens=record.allergens,
        allergen_metadata_status=record.allergen_metadata_status,
        item_id=item_id,
    )


def _view(
    cart: Cart | None,
    items: list[CartItem],
    records: dict[str, _FoodRecord],
    context: _Context,
    now: datetime,
) -> CartView:
    lines = tuple(
        _line_view(
            item.dish_id,
            item.quantity,
            records.get(item.dish_id),
            context,
            now,
            item.id,
        )
        for item in sorted(items, key=lambda item: item.dish_id)
    )
    prices = [line.line_subtotal_paise for line in lines]
    subtotal = None if None in prices else sum(p for p in prices if p is not None)
    budget = context.preferences.default_budget_paise if context.preferences else None
    return CartView(
        revision=_revision(cart),
        items=lines,
        delivery_city=context.city,
        default_budget_paise=budget,
        subtotal_paise=subtotal,
        over_default_budget=(
            subtotal > budget if subtotal is not None and budget is not None else None
        ),
        issues=context.issues,
    )


def _timestamp(now: datetime | None) -> datetime:
    timestamp = current_utc_time() if now is None else now
    to_restaurant_time(timestamp)  # Reject naive timestamps even for empty carts.
    return timestamp


def view_cart(
    session: Session, *, user_id: UUID, now: datetime | None = None
) -> CartView:
    """Return a consistent current view; never create or modify a cart.

    All public functions own their transaction and require a clean session.
    The UUID comes only from authenticated identity. `now` is internal-only.
    Locks are short-lived and use the same order for reads and writes.
    """
    _validate_user(user_id)
    with session.begin():
        context = _lock_context(session, user_id)
        cart = _lock_cart(session, user_id)
        items = _items(session, cart)
        records = _catalog(session, {item.dish_id for item in items})
        result = _view(cart, items, records, context, _timestamp(now))
    return result


def _snapshot_hash(
    user_id: UUID,
    cart: CartView,
    records: dict[str, _FoodRecord],
    context: _Context,
    max_subtotal_paise: int | None,
) -> str:
    """Canonical merchandise snapshot, not a signature or authorization token.

    Bind price and eligibility metadata, not just the cart version or total.
    Exclude wall-clock time (effective availability is represented by issues),
    raw addresses, coordinates and any secrets. Order-time pricing and complete
    destination/consent binding need a separate snapshot in a future phase.
    """
    preferences = context.preferences
    payload = {
        "format": SNAPSHOT_FORMAT,
        "user_id": str(user_id),
        "cart_id": str(cart.revision.cart_id) if cart.revision.cart_id else None,
        "version": cart.revision.version,
        "delivery_city": context.city,
        "default_address_id": (
            str(context.default_address_id) if context.default_address_id else None
        ),
        "preferences": (
            {
                "diet": preferences.safety.diet,
                "allergens": sorted(preferences.safety.allergens),
                "profile_city": preferences.city,
                "default_budget_paise": preferences.default_budget_paise,
            }
            if preferences is not None
            else None
        ),
        "max_subtotal_paise": max_subtotal_paise,
        "subtotal_paise": cart.subtotal_paise,
        "context_issues": [issue.code for issue in cart.issues],
        "items": [
            {
                "item_id": str(line.item_id),
                "dish_id": line.dish_id,
                "quantity": line.quantity,
                "unit_price_paise": line.unit_price_paise,
                "line_subtotal_paise": line.line_subtotal_paise,
                "issues": [issue.code for issue in line.issues],
                "catalog": asdict(records[line.dish_id])
                if line.dish_id in records
                else None,
            }
            for line in sorted(cart.items, key=lambda value: value.dish_id)
        ],
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _assessment(
    *,
    user_id: UUID,
    cart: CartView,
    records: dict[str, _FoodRecord],
    context: _Context,
    now: datetime,
    max_subtotal_paise: int | None,
    expected_snapshot_hash: str | None,
) -> CartValidation:
    fingerprint = _snapshot_hash(user_id, cart, records, context, max_subtotal_paise)
    changed = (
        None
        if expected_snapshot_hash is None
        else fingerprint != expected_snapshot_hash
    )
    issues = list(cart.issues)
    if not cart.items:
        issues.append(CartIssue("CART_EMPTY", "Add an item before continuing."))
    if len(cart.items) > MAX_DISTINCT_ITEMS:
        issues.append(
            CartIssue("CART_SIZE_LIMIT", "Cart contains too many distinct dishes.")
        )
    if cart.has_blocked_items:
        issues.append(
            CartIssue("CART_HAS_BLOCKED_ITEMS", "Resolve all ineligible cart items.")
        )
    if cart.subtotal_paise is None:
        issues.append(
            CartIssue(
                "CART_PRICE_UNAVAILABLE",
                "The complete merchandise subtotal cannot be verified.",
            )
        )
    elif max_subtotal_paise is not None and cart.subtotal_paise > max_subtotal_paise:
        issues.append(
            CartIssue(
                "SUBTOTAL_BUDGET_EXCEEDED",
                "Merchandise subtotal exceeds the explicit limit.",
            )
        )
    if changed:
        issues.append(
            CartIssue(
                "CART_SNAPSHOT_CHANGED",
                "Cart pricing or eligibility changed. Review the current snapshot.",
            )
        )
    return CartValidation(
        cart=cart,
        snapshot_hash=fingerprint,
        checked_at=now,
        max_subtotal_paise=max_subtotal_paise,
        snapshot_changed=changed,
        issues=tuple(issues),
    )


def revalidate_cart(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    max_subtotal_paise: int | None = None,
    expected_snapshot_hash: str | None = None,
    now: datetime | None = None,
) -> CartValidation:
    """Re-read the owned cart and assess every line under the existing locks.

    The optional explicit subtotal limit is enforced; the default profile
    budget stays advisory. Stale revisions raise the same generic conflict as
    edits. A changed snapshot returns a failed assessment with a fresh review,
    never silently accepts the previous price or eligibility. No cart changes,
    fees, orders, reservations, or confirmations are made. Future checkout must
    recompute and verify inside its own atomic transaction with the same locks.
    """
    _validate_user(user_id)
    if not isinstance(expected, CartRevision):
        raise ValueError("An expected cart revision is required.")
    if max_subtotal_paise is not None and (
        type(max_subtotal_paise) is not int
        or not 0 <= max_subtotal_paise <= MAX_VERSION
    ):
        raise ValueError("Invalid merchandise subtotal limit.")
    if expected_snapshot_hash is not None and (
        not isinstance(expected_snapshot_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_snapshot_hash) is None
    ):
        raise ValueError("Invalid expected snapshot hash.")
    with session.begin():
        context = _lock_context(session, user_id)
        cart = _lock_cart(session, user_id)
        _require_revision(cart, expected)
        items = _items(session, cart)
        records = _catalog(session, {item.dish_id for item in items})
        timestamp = _timestamp(now)
        current = _view(cart, items, records, context, timestamp)
        result = _assessment(
            user_id=user_id,
            cart=current,
            records=records,
            context=context,
            now=timestamp,
            max_subtotal_paise=max_subtotal_paise,
            expected_snapshot_hash=expected_snapshot_hash,
        )
    return result


def _edit(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    dish_id: str | None,
    quantity: int,
    operation: str,
    now: datetime | None,
    item_id: UUID | None = None,
) -> CartView:
    _validate_user(user_id)
    _validate_edit(expected, quantity)
    if item_id is not None:
        if not isinstance(item_id, UUID) or dish_id is not None or operation == "add":
            raise ValueError("Invalid cart item selector.")
    elif (
        not isinstance(dish_id, str)
        or not 1 <= len(dish_id) <= 128
        or dish_id != dish_id.strip()
    ):
        raise ValueError("Invalid dish identifier.")
    with session.begin():
        context = _lock_context(session, user_id)
        cart = _lock_cart(session, user_id)
        _require_revision(cart, expected)
        items = _items(session, cart)
        if item_id is not None:
            line = next((item for item in items if item.id == item_id), None)
            if line is None:
                raise _error("cart_item_not_found", "Cart item not found.", 404)
            dish_id = line.dish_id
        else:
            line = next((item for item in items if item.dish_id == dish_id), None)
        assert dish_id is not None
        old_quantity = line.quantity if line is not None else 0
        if operation != "add" and line is None:
            raise _error("cart_item_not_found", "Cart item not found.", 404)
        new_quantity = (
            old_quantity + quantity
            if operation == "add"
            else (quantity if operation == "set" else 0)
        )
        if new_quantity > MAX_LINE_QUANTITY:
            raise _error(
                "cart_quantity_limit", "A dish can have at most 99 units.", 422
            )
        if line is None and len(items) >= MAX_DISTINCT_ITEMS:
            raise _error(
                "cart_size_limit", "A cart can contain at most 50 distinct dishes.", 422
            )
        records = _catalog(session, {item.dish_id for item in items} | {dish_id})
        timestamp = _timestamp(now)
        if new_quantity > old_quantity:
            record = records.get(dish_id)
            if record is None:
                raise _error("dish_not_found", "Dish not found.", 404)
            candidate = _line_view(dish_id, new_quantity, record, context, timestamp)
            if not candidate.eligible:
                raise _error(
                    "cart_item_ineligible",
                    " ".join(issue.message for issue in candidate.issues),
                    422,
                )
        if new_quantity != old_quantity:
            if cart is None:
                cart = Cart(user_id=user_id, status="active", version=1)
                session.add(cart)
                session.flush()
            else:
                if cart.version == MAX_VERSION:
                    raise _error("cart_version_limit", "Cart version limit reached.")
                cart.version += 1
            if line is None:
                line = CartItem(cart_id=cart.id, dish_id=dish_id, quantity=new_quantity)
                session.add(line)
                items.append(line)
            elif new_quantity == 0:
                session.delete(line)
                items.remove(line)
            else:
                line.quantity = new_quantity
            session.flush()
        result = _view(cart, items, records, context, timestamp)
    # Commit must succeed before returning any new revision or success result.
    return result


def add_to_cart(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    dish_id: str,
    quantity: int = 1,
    now: datetime | None = None,
) -> CartView:
    """Add quantity, creating the active cart only on a successful first add."""
    return _edit(
        session,
        user_id=user_id,
        expected=expected,
        dish_id=dish_id,
        quantity=quantity,
        operation="add",
        now=now,
    )


def set_cart_quantity(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> CartView:
    """Set an existing line's absolute quantity; zero requires explicit removal."""
    return _edit(
        session,
        user_id=user_id,
        expected=expected,
        dish_id=dish_id,
        quantity=quantity,
        operation="set",
        now=now,
    )


def remove_from_cart(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    dish_id: str,
    now: datetime | None = None,
) -> CartView:
    """Remove one owned line, including lines that are no longer eligible."""
    return _edit(
        session,
        user_id=user_id,
        expected=expected,
        dish_id=dish_id,
        quantity=1,
        operation="remove",
        now=now,
    )


def set_cart_item_quantity(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    item_id: UUID,
    quantity: int,
    now: datetime | None = None,
) -> CartView:
    """Set an owned line using its opaque persisted item UUID."""
    return _edit(
        session,
        user_id=user_id,
        expected=expected,
        dish_id=None,
        item_id=item_id,
        quantity=quantity,
        operation="set",
        now=now,
    )


def remove_cart_item(
    session: Session,
    *,
    user_id: UUID,
    expected: CartRevision,
    item_id: UUID,
    now: datetime | None = None,
) -> CartView:
    """Remove an owned line by UUID inside the same locked transaction."""
    return _edit(
        session,
        user_id=user_id,
        expected=expected,
        dish_id=None,
        item_id=item_id,
        quantity=1,
        operation="remove",
        now=now,
    )
