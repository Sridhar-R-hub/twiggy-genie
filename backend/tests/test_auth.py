"""Authentication and user-management API regression tests."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import Settings
from backend.app.models import Address, Profile, ProfileAllergen, User
from backend.app.security.passwords import (
    hash_password,
    password_needs_rehash,
    verify_password,
)
from backend.app.security.tokens import create_access_token

TEST_SECRET = "test-only-secret-key-with-at-least-32-bytes"


def _signup(client: TestClient, email: str = "Person@Example.com") -> dict:
    response = client.post(
        "/api/auth/signup",
        json={"email": email, "password": "Correct-Horse-Battery-42!"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_signup_normalizes_email_hashes_password_and_never_returns_hash(
    auth_client,
) -> None:
    client, session_factory = auth_client

    result = _signup(client)

    assert result["user"]["email"] == "person@example.com"
    assert result["token_type"] == "bearer"
    assert result["access_token"]
    assert "password" not in result["user"]
    assert "password_hash" not in result["user"]
    with session_factory() as session:
        user = session.scalar(select(User).where(User.email == "person@example.com"))
        assert user is not None
        assert user.password_hash.startswith("$argon2id$")
        assert verify_password(user.password_hash, "Correct-Horse-Battery-42!")
        assert not verify_password(user.password_hash, "wrong password")
        assert session.get(Profile, user.id) is not None


def test_duplicate_signup_returns_conflict_without_account_data(auth_client) -> None:
    client, _ = auth_client
    _signup(client)

    response = client.post(
        "/api/auth/signup",
        json={"email": "PERSON@example.com", "password": "Correct-Horse-Battery-42!"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "registration_conflict"
    assert "password_hash" not in response.text


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": "Correct-Horse-Battery-42!"},
        {"email": "valid@example.com", "password": "short"},
        {"email": "valid@example.com", "password": "            "},
    ],
)
def test_signup_rejects_invalid_email_or_password(auth_client, payload) -> None:
    client, _ = auth_client

    response = client.post("/api/auth/signup", json=payload)

    assert response.status_code == 422


def test_password_hashing_is_argon2id_and_rehash_is_detected() -> None:
    current_hash = hash_password("Correct-Horse-Battery-42!")
    assert current_hash.startswith("$argon2id$")
    assert verify_password(current_hash, "Correct-Horse-Battery-42!")
    assert not verify_password(current_hash, "wrong")
    assert not password_needs_rehash(current_hash)


def test_login_success_and_generic_failure_for_unknown_or_wrong_password(
    auth_client,
) -> None:
    client, _ = auth_client
    _signup(client)

    success = client.post(
        "/api/auth/login",
        json={"email": "PERSON@example.com", "password": "Correct-Horse-Battery-42!"},
    )
    wrong_password = client.post(
        "/api/auth/login",
        json={"email": "person@example.com", "password": "Incorrect-Horse-42!"},
    )
    unknown_user = client.post(
        "/api/auth/login",
        json={"email": "unknown@example.com", "password": "Incorrect-Horse-42!"},
    )

    assert success.status_code == 200
    assert success.json()["access_token"]
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()
    assert "person@example.com" not in wrong_password.text


def test_valid_token_and_authenticated_user_endpoint(auth_client) -> None:
    client, _ = auth_client
    token = _signup(client)["access_token"]

    response = client.get("/api/auth/me", headers=_auth(token))

    assert response.status_code == 200
    assert response.json()["email"] == "person@example.com"
    assert "password_hash" not in response.text


@pytest.mark.parametrize(
    "token", ["not-a-jwt", "", "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0."]
)
def test_invalid_tokens_are_rejected(auth_client, token: str) -> None:
    client, _ = auth_client

    response = client.get("/api/auth/me", headers=_auth(token))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_failed"
    assert response.headers["www-authenticate"] == "Bearer"


def test_expired_wrong_issuer_and_wrong_audience_tokens_are_rejected(
    auth_client,
) -> None:
    client, _ = auth_client
    user = _signup(client)["user"]
    now = datetime.now(UTC)
    base_claims = {
        "sub": user["id"],
        "iat": now - timedelta(minutes=5),
        "nbf": now - timedelta(minutes=5),
        "exp": now - timedelta(minutes=1),
        "iss": "twiggy-genie",
        "aud": "twiggy-genie-api",
        "jti": "test-expired",
        "token_use": "access",
    }
    expired = jwt.encode(base_claims, TEST_SECRET, algorithm="HS256")
    bad_issuer = jwt.encode(
        {**base_claims, "exp": now + timedelta(minutes=5), "iss": "wrong"},
        TEST_SECRET,
        algorithm="HS256",
    )
    bad_audience = jwt.encode(
        {**base_claims, "exp": now + timedelta(minutes=5), "aud": "other"},
        TEST_SECRET,
        algorithm="HS256",
    )

    for token in (expired, bad_issuer, bad_audience):
        assert client.get("/api/auth/me", headers=_auth(token)).status_code == 401


def test_token_algorithm_confusion_and_bad_signature_are_rejected(auth_client) -> None:
    client, _ = auth_client
    user = _signup(client)["user"]
    valid = create_access_token(
        UUID(user["id"]), Settings(_env_file=None, jwt_secret_key=TEST_SECRET)
    )
    header, payload, _signature = valid.split(".")
    bad_signature = f"{header}.{payload}.invalid"
    none_token = jwt.encode(
        {"sub": user["id"], "iss": "twiggy-genie", "aud": "twiggy-genie-api"},
        key="",
        algorithm="none",
    )

    for token in (bad_signature, none_token):
        assert client.get("/api/auth/me", headers=_auth(token)).status_code == 401


def test_inactive_account_cannot_use_an_issued_token(auth_client) -> None:
    client, session_factory = auth_client
    token = _signup(client)["access_token"]
    user_id = client.get("/api/auth/me", headers=_auth(token)).json()["id"]
    with session_factory.begin() as session:
        user = session.get(User, UUID(user_id))
        assert user is not None
        user.is_active = False

    assert client.get("/api/auth/me", headers=_auth(token)).status_code == 401


def test_protected_profile_and_address_routes_require_authentication(
    auth_client,
) -> None:
    client, _ = auth_client
    for path in ("/api/auth/me", "/api/profile", "/api/addresses"):
        assert client.get(path).status_code == 401


def test_profile_patch_validates_diet_allergen_and_persists_paise(auth_client) -> None:
    client, session_factory = auth_client
    token = _signup(client)["access_token"]
    headers = _auth(token)

    invalid_diet = client.patch(
        "/api/profile", headers=headers, json={"diet": "omnivore"}
    )
    invalid_allergen = client.patch(
        "/api/profile", headers=headers, json={"allergens": ["mystery"]}
    )
    updated = client.patch(
        "/api/profile",
        headers=headers,
        json={
            "display_name": "Twiggy User",
            "diet": "veg",
            "city": "Bengaluru",
            "default_budget_paise": 25000,
            "allergens": ["peanut", "dairy"],
        },
    )

    assert invalid_diet.status_code == 422
    assert invalid_allergen.status_code == 422
    assert updated.status_code == 200
    assert updated.json()["default_budget_paise"] == 25000
    assert updated.json()["allergens"] == ["dairy", "peanut"]
    with session_factory() as session:
        profile = session.get(Profile, UUID(updated.json()["user_id"]))
        assert profile is not None and profile.default_budget_paise == 25000
        assert (
            len(
                session.scalars(
                    select(ProfileAllergen).where(
                        ProfileAllergen.user_id == profile.user_id
                    )
                ).all()
            )
            == 2
        )


def test_client_supplied_user_id_cannot_change_profile_ownership(auth_client) -> None:
    client, _ = auth_client
    first = _signup(client, "first@example.com")["access_token"]
    second = _signup(client, "second@example.com")["user"]["id"]

    response = client.patch(
        "/api/profile",
        headers=_auth(first),
        json={"user_id": second, "display_name": "Owned by first"},
    )

    assert response.status_code == 200
    assert response.json()["user_id"] != second


def test_address_default_is_transactional_and_unique_per_user(auth_client) -> None:
    client, session_factory = auth_client
    token = _signup(client)["access_token"]
    headers = _auth(token)
    first = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "address": "12 Test Street, Bengaluru",
            "city": "Bengaluru",
            "is_default": True,
        },
    )
    second = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "address": "34 Second Street, Bengaluru",
            "city": "Bengaluru",
            "is_default": True,
        },
    )

    assert first.status_code == second.status_code == 201
    listing = client.get("/api/addresses", headers=headers).json()
    assert [row["id"] for row in listing if row["is_default"]] == [second.json()["id"]]

    updated = client.patch(
        f"/api/addresses/{first.json()['id']}",
        headers=headers,
        json={"is_default": True},
    )
    assert updated.status_code == 200
    assert updated.json()["is_default"] is True
    assert (
        sum(
            row["is_default"]
            for row in client.get("/api/addresses", headers=headers).json()
        )
        == 1
    )
    with session_factory() as session:
        assert (
            session.scalar(
                select(Address).where(Address.id == UUID(first.json()["id"]))
            )
            is not None
        )


def test_address_operations_are_owner_scoped(auth_client) -> None:
    client, _ = auth_client
    first_token = _signup(client, "owner@example.com")["access_token"]
    second_token = _signup(client, "other@example.com")["access_token"]
    address = client.post(
        "/api/addresses",
        headers=_auth(first_token),
        json={"address": "12 Private Lane", "city": "Bengaluru", "is_default": True},
    ).json()

    other_list = client.get("/api/addresses", headers=_auth(second_token))
    patch = client.patch(
        f"/api/addresses/{address['id']}",
        headers=_auth(second_token),
        json={"address": "Hijacked address"},
    )
    delete = client.delete(
        f"/api/addresses/{address['id']}", headers=_auth(second_token)
    )

    assert other_list.status_code == 200 and other_list.json() == []
    assert patch.status_code == delete.status_code == 404
    assert (
        client.get("/api/addresses", headers=_auth(first_token)).json()[0]["address"]
        == "12 Private Lane"
    )


def test_evaluation_token_persists_profile_and_converts_rupees_to_paise(
    auth_client,
) -> None:
    client, session_factory = auth_client

    response = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "bengaluru",
            "budget": 500,
        },
    )

    assert response.status_code == 200
    assert set(response.json()) == {"token"}
    identity = client.get("/api/auth/me", headers=_auth(response.json()["token"]))
    assert identity.status_code == 200
    assert identity.json()["is_evaluation"] is True
    with session_factory() as session:
        profile = session.get(Profile, UUID(identity.json()["id"]))
        assert profile is not None
        assert profile.default_budget_paise == 50000
        assert profile.city == "Bengaluru"
        assert session.get(ProfileAllergen, (profile.user_id, "peanut")) is not None


def test_evaluation_users_are_fresh_and_isolated(auth_client) -> None:
    client, _ = auth_client
    tokens = [
        client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 100},
        ).json()["token"]
        for _ in range(2)
    ]
    identities = [
        client.get("/api/auth/me", headers=_auth(token)).json() for token in tokens
    ]
    assert identities[0]["id"] != identities[1]["id"]
    assert identities[0]["email"] != identities[1]["email"]

    address = client.post(
        "/api/addresses",
        headers=_auth(tokens[0]),
        json={"address": "12 Evaluation Road", "city": "Bengaluru"},
    )
    assert address.status_code == 201
    assert client.get("/api/addresses", headers=_auth(tokens[1])).json() == []
    assert (
        client.patch(
            f"/api/addresses/{address.json()['id']}",
            headers=_auth(tokens[1]),
            json={"is_default": True},
        ).status_code
        == 404
    )


def test_evaluation_endpoint_validates_city_and_decimal_budget(auth_client) -> None:
    client, _ = auth_client
    unsupported_city = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Atlantis", "budget": 10},
    )
    excess_decimals = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1.001},
    )

    assert unsupported_city.status_code == 422
    assert excess_decimals.status_code == 422


def test_evaluation_endpoint_can_be_disabled_without_auth_header(auth_client) -> None:
    client, _ = auth_client
    client.app.state.settings = Settings(
        _env_file=None,
        app_env="testing",
        jwt_secret_key=TEST_SECRET,
        evaluation_endpoint_enabled=False,
    )

    response = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )

    assert response.status_code == 404


# Authentication hardening regression tests.


@pytest.mark.parametrize(
    "allergens",
    [
        None,
        ["peanut", "peanut"],
        ["dairy"] * 8,
        ["unknown_allergen"],
    ],
)
def test_invalid_allergen_updates_preserve_existing_allergies(
    auth_client, allergens
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    initial = client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": ["peanut", "dairy"]},
    )
    assert initial.status_code == 200

    response = client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": allergens},
    )
    assert response.status_code == 422

    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["allergens"] == ["dairy", "peanut"]


def test_omitted_allergens_preserve_existing_allergies(
    auth_client,
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    initial = client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": ["peanut"]},
    )
    assert initial.status_code == 200

    response = client.patch(
        "/api/profile",
        headers=headers,
        json={"display_name": "Updated User"},
    )

    assert response.status_code == 200
    assert response.json()["allergens"] == ["peanut"]
    assert response.json()["display_name"] == "Updated User"


def test_explicit_empty_allergens_clear_existing_allergies(
    auth_client,
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    initial = client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": ["peanut", "dairy"]},
    )
    assert initial.status_code == 200

    response = client.patch(
        "/api/profile",
        headers=headers,
        json={"allergens": []},
    )

    assert response.status_code == 200
    assert response.json()["allergens"] == []

    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["allergens"] == []


@pytest.mark.parametrize(
    "payload",
    [
        {"is_default": None},
        {"address": None},
        {"city": None},
        {"latitude": 12.97},
        {"longitude": 77.59},
        {"latitude": None, "longitude": 77.59},
        {"latitude": 91, "longitude": 77.59},
        {"latitude": 12.97, "longitude": 181},
    ],
)
def test_invalid_address_updates_preserve_existing_address(
    auth_client, payload
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    created = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "address": "12 Test Street",
            "city": "Bengaluru",
            "latitude": 12.97,
            "longitude": 77.59,
            "is_default": True,
        },
    )

    assert created.status_code == 201
    original = created.json()

    response = client.patch(
        f"/api/addresses/{original['id']}",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 422

    listing = client.get("/api/addresses", headers=headers)
    assert listing.status_code == 200
    assert listing.json() == [original]


def test_address_coordinates_can_be_explicitly_cleared(
    auth_client,
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    created = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "address": "12 Test Street",
            "city": "Bengaluru",
            "latitude": 12.97,
            "longitude": 77.59,
        },
    )

    assert created.status_code == 201

    response = client.patch(
        f"/api/addresses/{created.json()['id']}",
        headers=headers,
        json={"latitude": None, "longitude": None},
    )

    assert response.status_code == 200
    assert response.json()["latitude"] is None
    assert response.json()["longitude"] is None


def test_default_address_can_be_explicitly_unset(
    auth_client,
) -> None:
    client, _ = auth_client
    headers = _auth(_signup(client)["access_token"])

    created = client.post(
        "/api/addresses",
        headers=headers,
        json={
            "address": "12 Test Street",
            "city": "Bengaluru",
            "is_default": True,
        },
    )

    assert created.status_code == 201

    response = client.patch(
        f"/api/addresses/{created.json()['id']}",
        headers=headers,
        json={"is_default": False},
    )

    assert response.status_code == 200
    assert response.json()["is_default"] is False


def test_password_hashes_use_unique_salts() -> None:
    password = "Regression-Test-Password-42!"

    first_hash = hash_password(password)
    second_hash = hash_password(password)

    assert first_hash != second_hash
    assert verify_password(first_hash, password)
    assert verify_password(second_hash, password)


@pytest.mark.parametrize(
    "stored_hash",
    ["", "invalid-hash", "$argon2id$invalid"],
)
def test_malformed_password_hashes_are_rejected(
    stored_hash: str,
) -> None:
    assert not verify_password(
        stored_hash,
        "Regression-Test-Password-42!",
    )
    assert password_needs_rehash(stored_hash)


def test_profile_updates_do_not_modify_another_users_allergies(
    auth_client,
) -> None:
    client, _ = auth_client

    first = _signup(client, "first@example.com")
    second = _signup(client, "second@example.com")

    first_headers = _auth(first["access_token"])
    second_headers = _auth(second["access_token"])

    first_update = client.patch(
        "/api/profile",
        headers=first_headers,
        json={"allergens": ["peanut"]},
    )

    second_update = client.patch(
        "/api/profile",
        headers=second_headers,
        json={"allergens": ["shellfish"]},
    )

    assert first_update.status_code == 200
    assert second_update.status_code == 200

    attempted_update = client.patch(
        "/api/profile",
        headers=first_headers,
        json={
            "user_id": second["user"]["id"],
            "allergens": [],
        },
    )

    assert attempted_update.status_code == 200

    first_profile = client.get("/api/profile", headers=first_headers)
    second_profile = client.get("/api/profile", headers=second_headers)

    assert first_profile.status_code == 200
    assert second_profile.status_code == 200
    assert first_profile.json()["allergens"] == []
    assert second_profile.json()["allergens"] == ["shellfish"]
