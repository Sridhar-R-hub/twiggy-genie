"""Run the local Genie demo exclusively against the approved isolated branch."""

import secrets

import uvicorn

from backend.app.core.config import Settings, get_settings
from backend.app.main import create_app
from backend.scripts.migrate_orders import ORDER_REVISION, _url, verify
from backend.scripts.verify_auth_database import get_test_database_url


def test_settings(*, model_override: str | None = None) -> Settings:
    url = _url("test")
    state = verify("test", url)
    if state.revision != ORDER_REVISION:
        raise RuntimeError("Isolated order migration is pending.")
    local = get_settings()
    return Settings(
        _env_file=None,
        app_env="development",
        database_url=get_test_database_url(),
        jwt_secret_key=secrets.token_urlsafe(48),
        gemini_api_key=local.gemini_api_key,
        gemini_model=model_override or local.gemini_model,
        # Allow multiple bounded model rounds in the isolated evaluation/demo.
        genie_turn_timeout_seconds=180,
        cors_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        mcp_enabled=True,
        mcp_allowed_hosts=["127.0.0.1:8000", "localhost:8000"],
        evaluation_endpoint_enabled=True,
        evaluation_order_consent_enabled=False,
        order_simulation_enabled=True,
    )


def main() -> int:
    try:
        settings = test_settings()
    except Exception as exc:
        print(f"[BLOCKED] Isolated test preflight: {type(exc).__name__}.")
        return 1
    print("Isolated demo only. Signup and checkout persist disposable test records.")
    print("Stop before running automated empty-database tests.")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=8000)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
