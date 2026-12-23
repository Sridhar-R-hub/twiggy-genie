"""Transactional simulated checkout, explicit approval and persistent tracking."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.exceptions import ApplicationError
from backend.app.models import (
    Address,
    Cart,
    Dish,
    DishAllergen,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from backend.app.schemas.catalog import Coordinates
from backend.app.security.passwords import verify_password
from backend.app.services import cart as carts
from backend.app.services.geospatial import (
    estimate_delivery,
    resolve_delivery_location,
)

MAX_AMOUNT = 1_000_000_000_000
PRICING_VERSION = "simulated-fee-v1"
FEE_PER_RESTAURANT = 3000  # Explicit simulation policy, not a catalog price.
HASH_FORMAT = "twiggy-order-quote-v1"
TERMINAL = {"delivered", "cancelled"}
CANCELLABLE = {"placed", "accepted"}


@dataclass(frozen=True, slots=True)
class OrderPolicy:
    expiry_seconds: int = 300
    high_value_threshold_paise: int = 200_000
    evaluation_consent_enabled: bool = False
    simulation_enabled: bool = True

    def __post_init__(self) -> None:
        if not (
            type(self.expiry_seconds) is int
            and 1 <= self.expiry_seconds <= 900
            and type(self.high_value_threshold_paise) is int
            and 0 <= self.high_value_threshold_paise <= 200_000
            and type(self.evaluation_consent_enabled) is bool
            and type(self.simulation_enabled) is bool
        ):
            raise ValueError("Invalid order policy.")


DEFAULT_POLICY = OrderPolicy()


def error(code: str, message: str, status: int = 409) -> ApplicationError:
    return ApplicationError(message, status_code=status, code=code)


def _hash(value: Any) -> bytes:
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).digest()


def _utc(value: datetime) -> datetime:
    # SQLite drops timezone information; persisted timestamps are always UTC.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _now(now: datetime | None) -> datetime:
    return carts._timestamp(now).astimezone(UTC)


def _enabled(policy: OrderPolicy) -> None:
    if not policy.simulation_enabled:
        raise error("order_simulation_disabled", "Order simulation is disabled.", 503)


def _max_amount(limit: int | None) -> None:
    if limit is not None and (type(limit) is not int or not 0 <= limit <= MAX_AMOUNT):
        raise error("invalid_order_budget", "Invalid final order budget.", 422)


def _digest(value: str) -> bytes:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise error("invalid_quote_hash", "Invalid quote fingerprint.", 422)
    return bytes.fromhex(value)


def _lock_owner(session: Session, user_id: UUID):
    carts._validate_user(user_id)
    context = carts._lock_context(session, user_id)
    user = session.get(User, user_id, populate_existing=True)
    assert user is not None
    return context, user


def _lock_quote(
    session: Session, user_id: UUID, confirmation_id: UUID
) -> OrderConfirmation:
    value = session.scalar(
        select(OrderConfirmation)
        .where(
            OrderConfirmation.user_id == user_id,
            OrderConfirmation.id == confirmation_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if value is None:
        raise error("confirmation_not_found", "Confirmation not found.", 404)
    return value


def _lock_catalog(session: Session, items) -> dict[str, Dish]:
    """Lock parent food rows and existing allergen associations before checking.

    PostgreSQL FOR UPDATE on dishes also conflicts with FK key-share locks from
    newly inserted dish-allergen references. All current catalog reads follow.
    """
    ids = sorted({item.dish_id for item in items})
    dishes = list(
        session.scalars(
            select(Dish)
            .where(Dish.id.in_(ids))
            .order_by(Dish.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    restaurant_ids = sorted({dish.restaurant_id for dish in dishes})
    list(
        session.scalars(
            select(Restaurant.id)
            .where(Restaurant.id.in_(restaurant_ids))
            .order_by(Restaurant.id)
            .with_for_update()
        )
    )
    list(
        session.execute(
            select(DishAllergen.dish_id, DishAllergen.allergen_id)
            .where(DishAllergen.dish_id.in_(ids))
            .order_by(DishAllergen.dish_id, DishAllergen.allergen_id)
            .with_for_update()
        )
    )
    return {dish.id: dish for dish in dishes}


def _destination(session: Session, context, user: User, policy: OrderPolicy):
    if context.city is None:
        raise error("delivery_location_required", "Choose a supported delivery city.")
    address = None
    if context.default_address_id is not None:
        address = session.scalar(
            select(Address)
            .where(
                Address.id == context.default_address_id,
                Address.user_id == user.id,
                Address.is_default.is_(True),
            )
            .execution_options(populate_existing=True)
        )
    if address is None and not (
        user.is_evaluation and policy.evaluation_consent_enabled
    ):
        raise error(
            "delivery_address_required", "Set an owned default delivery address."
        )
    location = resolve_delivery_location(
        city=context.city,
        address_city=address.city if address else None,
        latitude=float(address.latitude)
        if address and address.latitude is not None
        else None,
        longitude=float(address.longitude)
        if address and address.longitude is not None
        else None,
    )
    return location, {
        "address_id": str(address.id) if address else None,
        "address": address.address if address else None,
        "label": address.label if address else None,
        "city": location.city,
        "location_source": location.source,
        "evaluation_city_only": address is None,
        "latitude": str(location.latitude),
        "longitude": str(location.longitude),
        "address_updated_at": _utc(address.updated_at).isoformat() if address else None,
    }


def _quote_snapshot(
    session: Session,
    *,
    context,
    user: User,
    cart: Cart | None,
    expected: carts.CartRevision,
    max_total_paise: int | None,
    policy: OrderPolicy,
    now: datetime | None,
) -> tuple[dict, bytes, datetime]:
    _max_amount(max_total_paise)
    carts._require_revision(cart, expected)
    if cart is None:
        raise error("cart_empty", "Add an item before checkout.")
    items = carts._items(session, cart)
    dishes = _lock_catalog(session, items)
    records = carts._catalog(session, set(dishes))
    checked_at = _now(now)
    view = carts._view(cart, items, records, context, checked_at)
    assessment = carts._assessment(
        user_id=user.id,
        cart=view,
        records=records,
        context=context,
        now=checked_at,
        max_subtotal_paise=None,
        expected_snapshot_hash=None,
    )
    if not assessment.passed:
        raise error(
            "order_cart_ineligible",
            " ".join(issue.message for issue in assessment.issues),
            422,
        )
    location, destination = _destination(session, context, user, policy)
    restaurant_ids = sorted({dish.restaurant_id for dish in dishes.values()})
    restaurants = {
        r.id: r
        for r in session.scalars(
            select(Restaurant)
            .where(Restaurant.id.in_(restaurant_ids))
            .execution_options(populate_existing=True)
        )
    }
    lines = []
    max_prep = max_travel = 0
    for line in view.items:
        dish = dishes[line.dish_id]
        restaurant = restaurants[dish.restaurant_id]
        estimate = estimate_delivery(
            restaurant_coordinates=Coordinates(
                latitude=restaurant.latitude, longitude=restaurant.longitude
            ),
            customer_location=location,
            prep_minutes=dish.prep_minutes,
        )
        max_prep = max(max_prep, estimate.prep_minutes)
        max_travel = max(max_travel, estimate.travel_minutes)
        lines.append(
            {
                "dish_id": line.dish_id,
                "restaurant_id": line.restaurant_id,
                "dish_name": line.dish_name,
                "restaurant_name": line.restaurant_name,
                "quantity": line.quantity,
                "veg_type": line.veg_type,
                "jain_friendly": line.jain_friendly,
                "allergen_metadata_status": line.allergen_metadata_status,
                "allergens": list(line.allergens or ()),
                "unit_price_paise": line.unit_price_paise,
                "line_subtotal_paise": line.line_subtotal_paise,
                "prep_minutes": estimate.prep_minutes,
                "travel_minutes": estimate.travel_minutes,
                "restaurant_latitude": str(float(restaurant.latitude)),
                "restaurant_longitude": str(float(restaurant.longitude)),
            }
        )
    subtotal = view.subtotal_paise
    fee = FEE_PER_RESTAURANT * len(restaurant_ids)
    assert subtotal is not None
    total = subtotal + fee
    if not 1 <= subtotal <= total <= MAX_AMOUNT:
        raise error("order_amount_invalid", "Order amount exceeds storage limits.", 422)
    if max_total_paise is not None and total > max_total_paise:
        raise error(
            "order_budget_exceeded", "Final total exceeds the explicit budget.", 422
        )
    profile = session.get(Profile, user.id, populate_existing=True)
    assert profile is not None
    if not 1 <= 2 + max_prep + max_travel <= 1440:
        raise error("order_eta_unavailable", "Delivery estimate is unavailable.", 422)
    snapshot = {
        "format": HASH_FORMAT,
        "pricing_version": PRICING_VERSION,
        "user_id": str(user.id),
        "cart_id": str(cart.id),
        "cart_version": cart.version,
        "cart_snapshot_hash": assessment.snapshot_hash,
        "profile_updated_at": _utc(profile.updated_at).isoformat(),
        "is_evaluation": user.is_evaluation,
        "destination": destination,
        "items": lines,
        "subtotal_paise": subtotal,
        "delivery_fee_paise": fee,
        "total_paise": total,
        "currency": "INR",
        "max_total_paise": max_total_paise,
        "over_default_budget": (
            total > view.default_budget_paise
            if view.default_budget_paise is not None
            else None
        ),
        "requires_additional_approval": total > policy.high_value_threshold_paise,
        "eta_minutes": 2 + max_prep + max_travel,
        "prep_minutes": max_prep,
        "travel_minutes": max_travel,
    }
    return snapshot, bytes.fromhex(assessment.snapshot_hash), checked_at


def _public_destination(snapshot: dict) -> dict:
    return {
        key: snapshot[key]
        for key in (
            "address_id",
            "address",
            "label",
            "city",
            "location_source",
            "evaluation_city_only",
        )
    }


def _public_line(snapshot: dict) -> dict:
    return {
        key: snapshot[key]
        for key in (
            "dish_id",
            "restaurant_id",
            "dish_name",
            "restaurant_name",
            "veg_type",
            "jain_friendly",
            "allergen_metadata_status",
            "allergens",
            "quantity",
            "unit_price_paise",
            "line_subtotal_paise",
        )
    }


def _confirmation_view(quote: OrderConfirmation) -> dict:
    snapshot = quote.quote_snapshot
    return {
        **{
            key: snapshot[key]
            for key in (
                "cart_id",
                "cart_version",
                "subtotal_paise",
                "delivery_fee_paise",
                "total_paise",
                "currency",
                "max_total_paise",
                "over_default_budget",
                "requires_additional_approval",
                "eta_minutes",
                "pricing_version",
            )
        },
        "cart_id": quote.cart_id,
        "destination": _public_destination(snapshot["destination"]),
        "items": [_public_line(line) for line in snapshot["items"]],
        "confirmation_id": quote.id,
        "quote_hash": quote.quote_hash.hex(),
        "created_at": _utc(quote.created_at),
        "expires_at": _utc(quote.expires_at),
        "approved_at": _utc(quote.approved_at) if quote.approved_at else None,
        "additional_approved_at": (
            _utc(quote.additional_approved_at) if quote.additional_approved_at else None
        ),
        "simulated": True,
    }


def preview_order(
    session: Session,
    *,
    user_id: UUID,
    expected: carts.CartRevision,
    max_total_paise: int | None = None,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> dict:
    _enabled(policy)
    with session.begin():
        context, user = _lock_owner(session, user_id)
        cart = carts._lock_cart(session, user_id)
        snapshot, cart_hash, checked_at = _quote_snapshot(
            session,
            context=context,
            user=user,
            cart=cart,
            expected=expected,
            max_total_paise=max_total_paise,
            policy=policy,
            now=now,
        )
        assert cart is not None
        session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.consumed_at.is_(None),
                OrderConfirmation.invalidated_at.is_(None),
                OrderConfirmation.expires_at > checked_at,
            )
            .values(invalidated_at=checked_at)
        )
        quote = OrderConfirmation(
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_snapshot_hash=cart_hash,
            quote_hash=_hash(snapshot),
            quote_snapshot=snapshot,
            subtotal_paise=snapshot["subtotal_paise"],
            delivery_fee_paise=snapshot["delivery_fee_paise"],
            total_paise=snapshot["total_paise"],
            requires_additional_approval=snapshot["requires_additional_approval"],
            created_at=checked_at,
            expires_at=checked_at + timedelta(seconds=policy.expiry_seconds),
        )
        session.add(quote)
        session.flush()
        result = _confirmation_view(quote)
    return result


def _review(
    session: Session,
    *,
    quote,
    context,
    user,
    cart,
    quote_hash,
    total_paise,
    policy,
    now,
) -> tuple[dict, datetime]:
    if quote.consumed_at is not None:
        raise error("confirmation_consumed", "Confirmation was already consumed.")
    if quote.invalidated_at is not None:
        raise error("confirmation_invalidated", "Confirmation is no longer valid.")
    if quote.quote_hash != _digest(quote_hash) or (
        type(total_paise) is not int or quote.total_paise != total_paise
    ):
        raise error("quote_mismatch", "Review and approve the exact displayed total.")
    if _now(now) >= _utc(quote.expires_at):
        raise error("confirmation_expired", "Preview the order again.")
    snapshot, cart_hash, checked_at = _quote_snapshot(
        session,
        context=context,
        user=user,
        cart=cart,
        expected=carts.CartRevision(quote.cart_id, quote.cart_version),
        max_total_paise=quote.quote_snapshot["max_total_paise"],
        policy=policy,
        now=now,
    )
    if checked_at >= _utc(quote.expires_at):
        raise error("confirmation_expired", "Preview the order again.")
    if (
        cart_hash != quote.cart_snapshot_hash
        or _hash(snapshot) != quote.quote_hash
        or _hash(quote.quote_snapshot) != quote.quote_hash
        or snapshot["total_paise"] != quote.total_paise
        or snapshot["subtotal_paise"] != quote.subtotal_paise
        or snapshot["delivery_fee_paise"] != quote.delivery_fee_paise
        or snapshot["requires_additional_approval"]
        != quote.requires_additional_approval
    ):
        raise error(
            "quote_changed", "Cart, delivery or pricing changed. Preview again."
        )
    return snapshot, checked_at


def approve_order(
    session: Session,
    *,
    user_id: UUID,
    confirmation_id: UUID,
    quote_hash: str,
    total_paise: int,
    stage: str,
    confirmed: bool,
    password: str | None = None,
    evaluation_acknowledged: bool = False,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> dict:
    """Dedicated direct approval. Never expose regular passwords through MCP."""
    _enabled(policy)
    if confirmed is not True or stage not in {"first", "additional"}:
        raise error("explicit_approval_required", "Explicit approval is required.", 422)
    with session.begin():
        context, user = _lock_owner(session, user_id)
        if user.is_evaluation:
            if not (
                policy.evaluation_consent_enabled
                and evaluation_acknowledged is True
                and password is None
            ):
                raise error(
                    "evaluation_consent_disabled", "Evaluation approval denied.", 403
                )
        elif (
            evaluation_acknowledged
            or not isinstance(password, str)
            or not 1 <= len(password) <= 128
            or not verify_password(user.password_hash, password)
        ):
            raise error(
                "approval_authentication_failed", "Approval authentication failed.", 403
            )
        cart = carts._lock_cart(session, user_id)
        quote = _lock_quote(session, user_id, confirmation_id)
        _, checked_at = _review(
            session,
            quote=quote,
            context=context,
            user=user,
            cart=cart,
            quote_hash=quote_hash,
            total_paise=total_paise,
            policy=policy,
            now=now,
        )
        if stage == "first":
            if quote.approved_at is None:
                quote.approved_at = checked_at
        else:
            if not quote.requires_additional_approval or quote.approved_at is None:
                raise error(
                    "additional_approval_invalid", "First approval is required."
                )
            if quote.additional_approved_at is None:
                if checked_at <= _utc(quote.approved_at):
                    raise error(
                        "additional_approval_too_early", "Approve again separately."
                    )
                quote.additional_approved_at = checked_at
        session.flush()
        result = _confirmation_view(quote)
    return result


def _owned_order(session: Session, user_id: UUID, order_id: UUID) -> Order:
    order = session.scalar(
        select(Order)
        .where(Order.user_id == user_id, Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise error("order_not_found", "Order not found.", 404)
    return order


def _events(session: Session, order: Order) -> list[OrderEvent]:
    return list(
        session.scalars(
            select(OrderEvent)
            .where(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.sequence)
        )
    )


def _view(session: Session, order: Order) -> dict:
    items = session.scalars(
        select(OrderItem)
        .where(OrderItem.order_id == order.id)
        .order_by(OrderItem.dish_id)
    ).all()
    return {
        "id": order.id,
        "cart_id": order.cart_id,
        "cart_version": order.cart_version,
        "status": order.status,
        "subtotal_paise": order.subtotal_paise,
        "delivery_fee_paise": order.delivery_fee_paise,
        "total_paise": order.total_paise,
        "currency": order.currency,
        "destination": _public_destination(order.destination_snapshot),
        "created_at": _utc(order.created_at),
        "updated_at": _utc(order.updated_at),
        "estimated_delivery_at": _utc(order.estimated_delivery_at),
        "simulated": True,
        "items": [
            {
                key: getattr(item, key)
                for key in (
                    "dish_id",
                    "restaurant_id",
                    "dish_name",
                    "restaurant_name",
                    "veg_type",
                    "jain_friendly",
                    "allergen_metadata_status",
                    "allergens",
                    "quantity",
                    "unit_price_paise",
                    "line_subtotal_paise",
                )
            }
            for item in items
        ],
        "events": [
            {
                "sequence": e.sequence,
                "previous_status": e.previous_status,
                "new_status": e.new_status,
                "occurred_at": _utc(e.occurred_at),
            }
            for e in _events(session, order)
        ],
    }


def place_order(
    session: Session,
    *,
    user_id: UUID,
    confirmation_id: UUID,
    quote_hash: str,
    total_paise: int,
    idempotency_key: str,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> dict:
    _enabled(policy)
    _digest(quote_hash)
    if type(total_paise) is not int or not 1 <= total_paise <= MAX_AMOUNT:
        raise error("invalid_order_total", "Invalid displayed order total.", 422)
    if (
        not isinstance(idempotency_key, str)
        or re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key) is None
    ):
        raise error("invalid_idempotency_key", "Invalid retry key.", 422)
    request_hash = _hash(
        {
            "confirmation_id": str(confirmation_id),
            "quote_hash": quote_hash,
            "total_paise": total_paise,
        }
    )
    with session.begin():
        context, user = _lock_owner(session, user_id)
        previous = session.scalar(
            select(Order)
            .where(Order.user_id == user_id, Order.idempotency_key == idempotency_key)
            .with_for_update()
        )
        if previous is not None:
            if previous.request_hash != request_hash:
                raise error(
                    "idempotency_conflict", "Retry key was used for another request."
                )
            return _view(session, previous)
        if user.is_evaluation and not policy.evaluation_consent_enabled:
            raise error(
                "evaluation_consent_disabled", "Evaluation approval denied.", 403
            )
        cart = carts._lock_cart(session, user_id)
        quote = _lock_quote(session, user_id, confirmation_id)
        snapshot, checked_at = _review(
            session,
            quote=quote,
            context=context,
            user=user,
            cart=cart,
            quote_hash=quote_hash,
            total_paise=total_paise,
            policy=policy,
            now=now,
        )
        if quote.approved_at is None:
            raise error("confirmation_required", "Approve the order first.")
        if quote.requires_additional_approval and quote.additional_approved_at is None:
            raise error(
                "additional_approval_required", "Approve the high-value order again."
            )
        assert cart is not None
        checked_at = _now(now)
        if checked_at >= _utc(quote.expires_at):
            raise error("confirmation_expired", "Preview the order again.")
        latest_approval = quote.additional_approved_at or quote.approved_at
        if checked_at < _utc(latest_approval):
            raise error(
                "invalid_checkout_clock", "Checkout clock could not be verified."
            )
        # Consume first; composite FK requires this exact timestamp. All writes
        # remain within one transaction, including cart closure and items.
        quote.consumed_at = checked_at
        session.flush()
        order = Order(
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            confirmation_id=quote.id,
            quote_hash=quote.quote_hash,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            destination_snapshot=snapshot["destination"],
            subtotal_paise=quote.subtotal_paise,
            delivery_fee_paise=quote.delivery_fee_paise,
            total_paise=quote.total_paise,
            status="placed",
            created_at=checked_at,
            updated_at=checked_at,
            estimated_delivery_at=checked_at
            + timedelta(minutes=snapshot["eta_minutes"]),
        )
        session.add(order)
        session.flush()
        keys = (
            "dish_id",
            "restaurant_id",
            "dish_name",
            "restaurant_name",
            "veg_type",
            "jain_friendly",
            "allergen_metadata_status",
            "allergens",
            "quantity",
            "unit_price_paise",
            "line_subtotal_paise",
        )
        session.add_all(
            OrderItem(order_id=order.id, **{key: line[key] for key in keys})
            for line in snapshot["items"]
        )
        session.add(
            OrderEvent(
                order_id=order.id,
                sequence=1,
                previous_status=None,
                new_status="placed",
                occurred_at=checked_at,
            )
        )
        cart.status = "checked_out"
        cart.closed_at = checked_at
        session.flush()
        result = _view(session, order)
    return result


def _advance(
    session: Session, order: Order, now: datetime, policy: OrderPolicy
) -> None:
    """Demand-driven, restart-safe simulation under the owner/order locks."""
    if not policy.simulation_enabled or order.status in TERMINAL:
        return
    quote = session.get(OrderConfirmation, order.confirmation_id)
    if quote is None or _hash(quote.quote_snapshot) != order.quote_hash:
        raise error("order_history_invalid", "Order history cannot be verified.", 503)
    start = _utc(order.created_at)
    schedule = (
        ("placed", "accepted", start + timedelta(minutes=1)),
        ("accepted", "preparing", start + timedelta(minutes=2)),
        (
            "preparing",
            "out_for_delivery",
            start + timedelta(minutes=2 + quote.quote_snapshot["prep_minutes"]),
        ),
        ("out_for_delivery", "delivered", _utc(order.estimated_delivery_at)),
    )
    history = _events(session, order)
    if (
        not history
        or history[0].previous_status is not None
        or history[0].new_status != "placed"
        or history[-1].new_status != order.status
        or any(
            event.sequence != index
            or (
                index > 1
                and (
                    event.previous_status != history[index - 2].new_status
                    or _utc(event.occurred_at) < _utc(history[index - 2].occurred_at)
                )
            )
            for index, event in enumerate(history, 1)
        )
    ):
        raise error("order_history_invalid", "Order history cannot be verified.", 503)
    sequence = history[-1].sequence
    for previous, new, occurred_at in schedule:
        if order.status == previous and now >= occurred_at:
            sequence += 1
            session.add(
                OrderEvent(
                    order_id=order.id,
                    sequence=sequence,
                    previous_status=previous,
                    new_status=new,
                    occurred_at=occurred_at,
                )
            )
            order.status = new
            order.updated_at = occurred_at
    session.flush()


def track_order(
    session: Session,
    *,
    user_id: UUID,
    order_id: UUID,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> dict:
    with session.begin():
        _lock_owner(session, user_id)
        order = _owned_order(session, user_id, order_id)
        _advance(session, order, _now(now), policy)
        result = _view(session, order)
    return result


def list_orders(
    session: Session,
    *,
    user_id: UUID,
    limit: int = 20,
    offset: int = 0,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> list[dict]:
    if type(limit) is not int or not 1 <= limit <= 50:
        raise error("invalid_pagination", "Invalid order page size.", 422)
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise error("invalid_pagination", "Invalid order page offset.", 422)
    with session.begin():
        _lock_owner(session, user_id)
        orders = session.scalars(
            select(Order)
            .where(Order.user_id == user_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit)
            .offset(offset)
            .with_for_update()
        ).all()
        timestamp = _now(now)
        results = []
        for order in orders:
            _advance(session, order, timestamp, policy)
            results.append(_view(session, order))
    return results


def cancel_order(
    session: Session,
    *,
    user_id: UUID,
    order_id: UUID,
    policy: OrderPolicy = DEFAULT_POLICY,
    now: datetime | None = None,
) -> dict:
    _enabled(policy)
    blocked = False
    with session.begin():
        _lock_owner(session, user_id)
        order = _owned_order(session, user_id, order_id)
        timestamp = _now(now)
        _advance(session, order, timestamp, policy)
        if order.status == "cancelled":
            result = _view(session, order)
        elif order.status not in CANCELLABLE:
            blocked = True
            result = {}
        else:
            history = _events(session, order)
            if not history or history[-1].new_status != order.status:
                raise error(
                    "order_history_invalid", "Order history cannot be verified.", 503
                )
            session.add(
                OrderEvent(
                    order_id=order.id,
                    sequence=history[-1].sequence + 1,
                    previous_status=order.status,
                    new_status="cancelled",
                    occurred_at=max(timestamp, _utc(order.updated_at)),
                )
            )
            order.status = "cancelled"
            order.updated_at = max(timestamp, _utc(order.updated_at))
            session.flush()
            result = _view(session, order)
    if blocked:
        raise error(
            "order_not_cancellable", "Preparation has started; cancellation is closed."
        )
    return result
