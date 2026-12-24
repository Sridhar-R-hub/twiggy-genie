"""Safe connection diagnostic for the approved isolated Neon test database."""

import psycopg
from sqlalchemy.engine import make_url

from backend.scripts.verify_auth_database import get_test_database_url


def main() -> int:
    try:
        url = make_url(get_test_database_url())
        print(f"Approved test host: {url.host}")
        connection_string = url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        with psycopg.connect(connection_string, connect_timeout=15) as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            revision = conn.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()
            print("[PASS] Test credentials accepted.")
            print(f"Migration revision: {revision[0] if revision else 'missing'}")
        return 0
    except psycopg.OperationalError as exc:
        # Report categories, never the URL, password, or exception contents.
        message = str(exc).lower()
        if "password authentication failed" in message:
            print("[BLOCKED] Test role password rejected.")
            print("Copy the complete direct connection string for the test branch.")
        elif "timeout" in message:
            print("[BLOCKED] Connection timed out; check compute/network.")
        elif "could not translate host" in message:
            print("[BLOCKED] Host name could not be resolved.")
        else:
            print("[BLOCKED] PostgreSQL connection failed; check branch and role.")
        return 1
    except Exception as exc:
        print(f"[BLOCKED] Test diagnostic: {type(exc).__name__}.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
