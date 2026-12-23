"""Live PostgreSQL concurrency and transaction rollback tests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from backend.app.db.session import DatabaseManager
from backend.app.models import Address, Profile, ProfileAllergen, User
from backend.app.security.passwords import hash_password

TEST_PASSWORD = "Concurrency-Test-Password-42!"


@pytest.fixture
def concurrent_account(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
):
    """Create and clean up a dedicated concurrency test account."""

    email = f"concurrency-{uuid4().hex}@example.com"

    try:
        response = live_auth_client.post(
            "/api/auth/signup",
            json={
                "email": email,
                "password": TEST_PASSWORD,
            },
        )

        assert response.status_code == 201

        data = response.json()

        yield {
            "id": UUID(data["user"]["id"]),
            "headers": {"Authorization": f"Bearer {data['access_token']}"},
        }

    finally:
        with auth_test_database.transaction() as session:
            session.execute(delete(User).where(User.email == email))


def test_concurrent_duplicate_signup(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
) -> None:
    """Simultaneous signups must not create duplicate accounts."""

    email = f"duplicate-{uuid4().hex}@example.com"
    barrier = Barrier(2)

    def signup():
        barrier.wait(timeout=15)

        response = live_auth_client.post(
            "/api/auth/signup",
            json={
                "email": email,
                "password": TEST_PASSWORD,
            },
        )

        return response.status_code

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(signup) for _ in range(2)]

            results = [future.result(timeout=60) for future in futures]

        assert sorted(results) == [201, 409]

        with auth_test_database.session() as session:
            users = session.scalars(select(User).where(User.email == email)).all()

            assert len(users) == 1

            profile = session.get(
                Profile,
                users[0].id,
            )

            assert profile is not None

    finally:
        with auth_test_database.transaction() as session:
            session.execute(delete(User).where(User.email == email))


def test_concurrent_default_address_creation(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
    concurrent_account: dict,
) -> None:
    """Concurrent requests must preserve one default address."""

    barrier = Barrier(3)

    def create_address(index: int):
        barrier.wait(timeout=15)

        response = live_auth_client.post(
            "/api/addresses",
            headers=concurrent_account["headers"],
            json={
                "label": f"Address {index}",
                "address": f"Synthetic Concurrent Address {index}",
                "city": "Bengaluru",
                "is_default": True,
            },
        )

        return response.status_code

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(create_address, index) for index in range(3)]

        results = [future.result(timeout=60) for future in futures]

    assert all(code in (200, 201) for code in results)

    with auth_test_database.session() as session:
        addresses = session.scalars(
            select(Address).where(Address.user_id == concurrent_account["id"])
        ).all()

        assert len(addresses) == 3

        defaults = [address for address in addresses if address.is_default]

        assert len(defaults) == 1


def test_concurrent_profile_updates_are_atomic(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
    concurrent_account: dict,
) -> None:
    """Profile updates must not mix fields from different requests."""

    barrier = Barrier(3)

    payloads = [
        {
            "diet": "veg",
            "default_budget_paise": 30000,
            "allergens": ["peanut"],
        },
        {
            "diet": "jain",
            "default_budget_paise": 45000,
            "allergens": ["dairy", "gluten"],
        },
        {
            "diet": "nonveg",
            "default_budget_paise": 70000,
            "allergens": ["shellfish"],
        },
    ]

    def update_profile(payload: dict):
        barrier.wait(timeout=15)

        response = live_auth_client.patch(
            "/api/profile",
            headers=concurrent_account["headers"],
            json=payload,
        )

        return response.status_code

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(update_profile, payload) for payload in payloads]

        results = [future.result(timeout=60) for future in futures]

    assert results == [200, 200, 200]

    with auth_test_database.session() as session:
        profile = session.get(
            Profile,
            concurrent_account["id"],
        )

        assert profile is not None

        allergens = session.scalars(
            select(ProfileAllergen.allergen_id).where(
                ProfileAllergen.user_id == concurrent_account["id"]
            )
        ).all()

        actual = (
            profile.diet,
            profile.default_budget_paise,
            frozenset(allergens),
        )

        valid_states = {
            (
                payload["diet"],
                payload["default_budget_paise"],
                frozenset(payload["allergens"]),
            )
            for payload in payloads
        }

        assert actual in valid_states


def test_failed_transaction_rolls_back_user_creation(
    auth_test_database: DatabaseManager,
) -> None:
    """A failed dependent insert must roll back the entire user."""

    email = f"rollback-{uuid4().hex}@example.com"
    user_id = uuid4()

    try:
        with pytest.raises(IntegrityError):
            with auth_test_database.transaction() as session:
                user = User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password(TEST_PASSWORD),
                    is_active=True,
                    is_evaluation=False,
                )

                session.add(user)
                session.flush()

                session.add(
                    Profile(
                        user_id=user_id,
                        diet="veg",
                        city="Bengaluru",
                    )
                )

                session.flush()

                # Deliberately violate the allergen foreign key.
                session.add(
                    ProfileAllergen(
                        user_id=user_id,
                        allergen_id="invalid_test_allergen",
                    )
                )

                session.flush()

        with auth_test_database.session() as session:
            assert session.get(User, user_id) is None
            assert session.get(Profile, user_id) is None

            count = session.scalar(
                select(func.count())
                .select_from(ProfileAllergen)
                .where(ProfileAllergen.user_id == user_id)
            )

            assert count == 0

    finally:
        with auth_test_database.transaction() as session:
            session.execute(delete(User).where(User.email == email))


def test_failed_profile_transaction_preserves_original_data(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
    concurrent_account: dict,
) -> None:
    """Rollback must preserve the previously committed preferences."""

    response = live_auth_client.patch(
        "/api/profile",
        headers=concurrent_account["headers"],
        json={
            "diet": "jain",
            "default_budget_paise": 50000,
            "allergens": ["peanut"],
        },
    )

    assert response.status_code == 200

    user_id = concurrent_account["id"]

    with pytest.raises(IntegrityError):
        with auth_test_database.transaction() as session:
            profile = session.get(Profile, user_id)

            assert profile is not None

            profile.diet = "nonveg"
            profile.default_budget_paise = 90000

            session.execute(
                delete(ProfileAllergen).where(ProfileAllergen.user_id == user_id)
            )

            session.flush()

            session.add(
                ProfileAllergen(
                    user_id=user_id,
                    allergen_id="invalid_test_allergen",
                )
            )

            session.flush()

    with auth_test_database.session() as session:
        profile = session.get(Profile, user_id)

        assert profile is not None
        assert profile.diet == "jain"
        assert profile.default_budget_paise == 50000

        allergens = session.scalars(
            select(ProfileAllergen.allergen_id).where(
                ProfileAllergen.user_id == user_id
            )
        ).all()

        assert allergens == ["peanut"]


def test_database_rejects_multiple_default_addresses(
    auth_test_database: DatabaseManager,
    concurrent_account: dict,
) -> None:
    """The database must enforce default uniqueness independently."""

    user_id = concurrent_account["id"]

    with pytest.raises(IntegrityError):
        with auth_test_database.transaction() as session:
            session.add(
                Address(
                    user_id=user_id,
                    label="First",
                    address="Synthetic Constraint Address One",
                    city="Bengaluru",
                    is_default=True,
                )
            )

            session.flush()

            session.add(
                Address(
                    user_id=user_id,
                    label="Second",
                    address="Synthetic Constraint Address Two",
                    city="Bengaluru",
                    is_default=True,
                )
            )

            session.flush()

    with auth_test_database.session() as session:
        count = session.scalar(
            select(func.count()).select_from(Address).where(Address.user_id == user_id)
        )

        assert count == 0
