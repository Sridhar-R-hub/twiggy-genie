"""Live PostgreSQL authentication and user management API tests."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from backend.app.db.session import DatabaseManager
from backend.app.models import Address, Profile, ProfileAllergen, User
from backend.app.security.passwords import verify_password
from backend.app.security.tokens import decode_access_token

TEST_PASSWORD = "Correct-Horse-Battery-42!"


class TestAccounts:
    """Track synthetic accounts created during a test."""

    __test__ = False

    def __init__(
        self,
        client: TestClient,
        database: DatabaseManager,
    ) -> None:
        self.client = client
        self.database = database
        self.emails: set[str] = set()
        self.user_ids: set[UUID] = set()

    def signup(self) -> dict:
        email = f"auth-test-{uuid4().hex}@example.com"
        self.emails.add(email)

        response = self.client.post(
            "/api/auth/signup",
            json={
                "email": email,
                "password": TEST_PASSWORD,
            },
        )

        assert response.status_code in (200, 201)

        data = response.json()
        self.user_ids.add(UUID(data["user"]["id"]))

        return data

    def evaluation_token(self, payload: dict) -> str:
        response = self.client.post(
            "/api/eval/token",
            json=payload,
        )

        assert response.status_code == 200

        data = response.json()
        token = data["token"]

        claims = decode_access_token(
            token,
            self.client.app.state.settings,
        )

        self.user_ids.add(UUID(claims["sub"]))

        assert set(data) == {"token"}

        return token

    def cleanup(self) -> None:
        """Delete only identities tracked by this test."""

        with self.database.transaction() as session:
            if self.emails:
                session.execute(delete(User).where(User.email.in_(self.emails)))

            if self.user_ids:
                session.execute(delete(User).where(User.id.in_(self.user_ids)))


@pytest.fixture
def accounts(
    live_auth_client: TestClient,
    auth_test_database: DatabaseManager,
) -> Iterator[TestAccounts]:
    """Provide isolated synthetic accounts with targeted cleanup."""

    tracker = TestAccounts(
        live_auth_client,
        auth_test_database,
    )

    try:
        yield tracker

    finally:
        tracker.cleanup()


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_live_signup_persists_user_and_profile(
    accounts: TestAccounts,
) -> None:
    data = accounts.signup()
    user_id = UUID(data["user"]["id"])

    assert "password_hash" not in data["user"]
    assert "password" not in data["user"]
    assert data["token_type"] == "bearer"

    with accounts.database.session() as session:
        user = session.get(User, user_id)
        profile = session.get(Profile, user_id)

        assert user is not None
        assert profile is not None
        assert user.is_active is True
        assert user.is_evaluation is False

        assert user.password_hash != TEST_PASSWORD
        assert user.password_hash.startswith("$argon2id$")

        # Use explicit keyword arguments to prevent argument-order errors.
        assert verify_password(
            password_hash=user.password_hash,
            password=TEST_PASSWORD,
        )

        # Ensure an incorrect password cannot verify successfully.
        assert not verify_password(
            password_hash=user.password_hash,
            password="Incorrect-Password-123!",
        )


def test_live_login_and_duplicate_signup(
    accounts: TestAccounts,
) -> None:
    data = accounts.signup()
    email = data["user"]["email"]

    duplicate = accounts.client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": TEST_PASSWORD,
        },
    )

    assert duplicate.status_code == 409

    login = accounts.client.post(
        "/api/auth/login",
        json={
            "email": email,
            "password": TEST_PASSWORD,
        },
    )

    assert login.status_code == 200

    token = login.json()["access_token"]

    me = accounts.client.get(
        "/api/auth/me",
        headers=auth_headers(token),
    )

    assert me.status_code == 200
    assert me.json()["id"] == data["user"]["id"]

    wrong_password = accounts.client.post(
        "/api/auth/login",
        json={
            "email": email,
            "password": "Incorrect-Password-123!",
        },
    )

    assert wrong_password.status_code == 401

    with accounts.database.session() as session:
        count = session.scalar(
            select(func.count()).select_from(User).where(User.email == email)
        )

        assert count == 1


def test_live_profile_and_allergen_persistence(
    accounts: TestAccounts,
) -> None:
    data = accounts.signup()
    user_id = UUID(data["user"]["id"])
    headers = auth_headers(data["access_token"])

    response = accounts.client.patch(
        "/api/profile",
        headers=headers,
        json={
            "display_name": "Integration Test",
            "diet": "jain",
            "city": "Bengaluru",
            "default_budget_paise": 45000,
            "allergens": ["peanut", "dairy"],
        },
    )

    assert response.status_code == 200

    with accounts.database.session() as session:
        profile = session.get(Profile, user_id)

        assert profile is not None
        assert profile.diet == "jain"
        assert profile.city == "Bengaluru"
        assert profile.default_budget_paise == 45000

        allergens = session.scalars(
            select(ProfileAllergen.allergen_id).where(
                ProfileAllergen.user_id == user_id
            )
        ).all()

        assert set(allergens) == {"peanut", "dairy"}

    invalid = accounts.client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": ["unknown-allergen"]},
    )

    assert invalid.status_code == 422

    profile_response = accounts.client.get(
        "/api/profile",
        headers=headers,
    )

    assert profile_response.status_code == 200

    assert set(profile_response.json()["allergens"]) == {
        "peanut",
        "dairy",
    }


def test_live_default_address_is_unique(
    accounts: TestAccounts,
) -> None:
    data = accounts.signup()
    user_id = UUID(data["user"]["id"])
    headers = auth_headers(data["access_token"])

    first = accounts.client.post(
        "/api/addresses",
        headers=headers,
        json={
            "label": "Home",
            "address": "Synthetic Test Address One",
            "city": "Bengaluru",
            "is_default": True,
        },
    )

    assert first.status_code in (200, 201)

    second = accounts.client.post(
        "/api/addresses",
        headers=headers,
        json={
            "label": "Office",
            "address": "Synthetic Test Address Two",
            "city": "Bengaluru",
            "is_default": True,
        },
    )

    assert second.status_code in (200, 201)

    second_id = UUID(second.json()["id"])

    with accounts.database.session() as session:
        addresses = session.scalars(
            select(Address).where(Address.user_id == user_id)
        ).all()

        assert len(addresses) == 2

        defaults = [address for address in addresses if address.is_default]

        assert len(defaults) == 1
        assert defaults[0].id == second_id


def test_live_cross_user_address_isolation(
    accounts: TestAccounts,
) -> None:
    owner = accounts.signup()
    attacker = accounts.signup()

    owner_headers = auth_headers(owner["access_token"])
    attacker_headers = auth_headers(attacker["access_token"])

    created = accounts.client.post(
        "/api/addresses",
        headers=owner_headers,
        json={
            "label": "Private",
            "address": "Synthetic Private Address",
            "city": "Bengaluru",
            "is_default": True,
        },
    )

    assert created.status_code in (200, 201)

    address_id = created.json()["id"]

    update = accounts.client.patch(
        f"/api/addresses/{address_id}",
        headers=attacker_headers,
        json={"label": "Unauthorized Update"},
    )

    assert update.status_code == 404

    removal = accounts.client.delete(
        f"/api/addresses/{address_id}",
        headers=attacker_headers,
    )

    assert removal.status_code == 404

    with accounts.database.session() as session:
        address = session.get(
            Address,
            UUID(address_id),
        )

        assert address is not None
        assert address.label == "Private"
        assert address.user_id == UUID(owner["user"]["id"])


def test_live_evaluation_token_contract(
    accounts: TestAccounts,
) -> None:
    token = accounts.evaluation_token(
        {
            "diet": "veg",
            "allergens": ["peanut", "shellfish"],
            "city": "bengaluru",
            "budget": 499.99,
        }
    )

    headers = auth_headers(token)

    me = accounts.client.get(
        "/api/auth/me",
        headers=headers,
    )

    assert me.status_code == 200
    assert me.json()["is_evaluation"] is True

    profile = accounts.client.get(
        "/api/profile",
        headers=headers,
    )

    assert profile.status_code == 200

    data = profile.json()

    assert data["diet"] == "veg"
    assert data["city"] == "Bengaluru"
    assert data["default_budget_paise"] == 49999

    assert set(data["allergens"]) == {
        "peanut",
        "shellfish",
    }


def test_live_evaluation_accounts_are_isolated(
    accounts: TestAccounts,
) -> None:
    first_token = accounts.evaluation_token(
        {
            "diet": "jain",
            "allergens": ["dairy"],
            "city": "Bengaluru",
            "budget": 300,
        }
    )

    second_token = accounts.evaluation_token(
        {
            "diet": "nonveg",
            "allergens": ["shellfish"],
            "city": "Chennai",
            "budget": 700,
        }
    )

    first = accounts.client.get(
        "/api/profile",
        headers=auth_headers(first_token),
    )

    second = accounts.client.get(
        "/api/profile",
        headers=auth_headers(second_token),
    )

    assert first.status_code == 200
    assert second.status_code == 200

    first_data = first.json()
    second_data = second.json()

    assert first_data["user_id"] != second_data["user_id"]

    assert first_data["diet"] == "jain"
    assert second_data["diet"] == "nonveg"

    assert first_data["allergens"] == ["dairy"]
    assert second_data["allergens"] == ["shellfish"]

    assert first_data["default_budget_paise"] == 30000
    assert second_data["default_budget_paise"] == 70000


def test_live_inactive_user_token_is_rejected(
    accounts: TestAccounts,
) -> None:
    data = accounts.signup()
    user_id = UUID(data["user"]["id"])

    with accounts.database.transaction() as session:
        user = session.get(User, user_id)

        assert user is not None

        user.is_active = False

    response = accounts.client.get(
        "/api/auth/me",
        headers=auth_headers(data["access_token"]),
    )

    assert response.status_code == 401
    assert response.headers.get("WWW-Authenticate") == "Bearer"
