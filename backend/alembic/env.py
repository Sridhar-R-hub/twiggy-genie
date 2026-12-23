"""Secure PostgreSQL migration environment."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL, Connection, make_url

from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.models import (
    Address,
    Allergen,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    IngestionBatch,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Profile,
    ProfileAllergen,
    Restaurant,
    User,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(
        config.config_file_name,
        disable_existing_loggers=False,
    )

# Explicitly register models for migration discovery.
CATALOG_MODELS = (
    User,
    Profile,
    ProfileAllergen,
    Address,
    Allergen,
    Cart,
    CartItem,
    Dish,
    DishAllergen,
    IngestionBatch,
    Order,
    OrderConfirmation,
    OrderEvent,
    OrderItem,
    Restaurant,
)

target_metadata = Base.metadata


def get_database_url() -> URL:
    """Load and normalize the PostgreSQL connection URL."""
    settings = get_settings()

    if settings.database_url is None:
        raise RuntimeError("DATABASE_URL is required for database migrations.")

    try:
        url = make_url(settings.database_url.get_secret_value())

        if url.drivername not in {
            "postgresql",
            "postgres",
            "postgresql+psycopg",
        }:
            raise ValueError("Unsupported database driver.")

        return url.set(drivername="postgresql+psycopg")

    except Exception:
        raise RuntimeError("Invalid PostgreSQL migration configuration.") from None


def run_migrations_offline() -> None:
    """Generate migration SQL without connecting to PostgreSQL."""

    context.configure(
        url="postgresql+psycopg://",
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        transactional_ddl=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def migrate_connection(connection: Connection) -> None:
    """Run Alembic using the supplied connection and transaction boundary."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        transactional_ddl=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Use a guarded external transaction or the existing standalone path."""
    external = config.attributes.get("connection")
    if external is not None:
        if (
            not isinstance(external, Connection)
            or external.dialect.name != "postgresql"
            or not external.in_transaction()
        ):
            raise RuntimeError("A live PostgreSQL transaction is required.")
        migrate_connection(external)
        return

    settings = get_settings()

    connectable = create_engine(
        get_database_url(),
        poolclass=pool.NullPool,
        connect_args={
            "connect_timeout": settings.database_connect_timeout,
        },
        echo=False,
        hide_parameters=True,
    )

    try:
        with connectable.connect() as connection:
            migrate_connection(connection)

    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
