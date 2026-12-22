"""Authenticated address CRUD with user-scoped ownership and default handling."""

from uuid import UUID

from fastapi import APIRouter, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.api.dependencies import CurrentUser, DbSession
from backend.app.core.exceptions import ApplicationError
from backend.app.models import Address, User
from backend.app.schemas.users import AddressCreate, AddressPatch, AddressResponse

router = APIRouter(prefix="/api/addresses", tags=["addresses"])


def _lock_user(session: Session, user_id: UUID) -> None:
    """Serialize address modifications for the same user."""

    locked_user_id = session.scalar(
        select(User.id)
        .where(
            User.id == user_id,
            User.is_active.is_(True),
        )
        .with_for_update()
    )

    if locked_user_id is None:
        raise ApplicationError(
            "Authentication failed.",
            status_code=401,
            code="authentication_failed",
        )


def _address_or_404(
    session: Session,
    address_id: UUID,
    user_id: UUID,
) -> Address:
    """Retrieve an address belonging to the authenticated user."""

    address = session.scalar(
        select(Address).where(
            Address.id == address_id,
            Address.user_id == user_id,
        )
    )

    if address is None:
        raise ApplicationError(
            "Address not found.",
            status_code=404,
            code="address_not_found",
        )

    return address


def _clear_default(
    session: Session,
    user_id: UUID,
    *,
    except_id: UUID | None = None,
) -> None:
    """Clear existing default addresses for the current user."""

    statement = update(Address).where(
        Address.user_id == user_id,
        Address.is_default.is_(True),
    )

    if except_id is not None:
        statement = statement.where(Address.id != except_id)

    session.execute(statement.values(is_default=False))


@router.get("", response_model=list[AddressResponse])
def list_addresses(
    user: CurrentUser,
    session: DbSession,
) -> list[Address]:
    """List only addresses owned by the authenticated user."""

    return list(
        session.scalars(
            select(Address)
            .where(Address.user_id == user.id)
            .order_by(
                Address.is_default.desc(),
                Address.created_at,
                Address.id,
            )
        ).all()
    )


@router.post(
    "",
    response_model=AddressResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_address(
    payload: AddressCreate,
    user: CurrentUser,
    session: DbSession,
) -> Address:
    """Create an address with transactional default handling."""

    with session.begin():
        _lock_user(session, user.id)

        if payload.is_default:
            _clear_default(session, user.id)

        address = Address(
            user_id=user.id,
            **payload.model_dump(),
        )

        session.add(address)
        session.flush()

    return address


@router.patch(
    "/{address_id}",
    response_model=AddressResponse,
)
def update_address(
    address_id: UUID,
    payload: AddressPatch,
    user: CurrentUser,
    session: DbSession,
) -> Address:
    """Update an owned address without concurrent default conflicts."""

    fields = payload.model_fields_set

    with session.begin():
        _lock_user(session, user.id)

        address = _address_or_404(
            session,
            address_id,
            user.id,
        )

        if payload.is_default is True:
            _clear_default(
                session,
                user.id,
                except_id=address.id,
            )

        for field in fields:
            setattr(
                address,
                field,
                getattr(payload, field),
            )

        session.flush()

    return address


@router.delete(
    "/{address_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_address(
    address_id: UUID,
    user: CurrentUser,
    session: DbSession,
) -> None:
    """Delete an address belonging to the authenticated user."""

    with session.begin():
        _lock_user(session, user.id)

        address = _address_or_404(
            session,
            address_id,
            user.id,
        )

        session.delete(address)
