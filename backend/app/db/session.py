"""Database engine and session lifecycle management."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings


class DatabaseManager:
    """Manage PostgreSQL connections and database sessions."""

    def __init__(self, settings: Settings) -> None:
        if settings.database_url is None:
            raise ValueError("Database configuration is missing.")

        try:
            url = make_url(settings.database_url.get_secret_value())

            if url.drivername not in {
                "postgresql",
                "postgres",
                "postgresql+psycopg",
            }:
                raise ValueError("Unsupported database driver.")

            url = url.set(drivername="postgresql+psycopg")

            self.engine: Engine = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
                pool_timeout=settings.database_pool_timeout,
                pool_recycle=settings.database_pool_recycle,
                connect_args={
                    "connect_timeout": settings.database_connect_timeout,
                },
                echo=False,
                hide_parameters=True,
            )

        except Exception:
            raise ValueError("Invalid database configuration.") from None

        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Provide a session with explicit transaction ownership."""
        with self.session_factory() as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Commit successful transactions and roll back failures."""
        with self.session_factory.begin() as session:
            yield session

    def ping(self) -> bool:
        """Check database connectivity using a read-only query."""
        try:
            with self.engine.connect() as connection:
                return connection.execute(text("SELECT 1")).scalar_one() == 1
        except Exception:
            return False

    def dispose(self) -> None:
        """Release database connection pool resources."""
        self.engine.dispose()
