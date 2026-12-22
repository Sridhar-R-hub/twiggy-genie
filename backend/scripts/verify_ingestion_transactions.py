"""Verify ingestion transactions on the isolated test database."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter

from sqlalchemy import text, update

from backend.app.datasets.ingestion import (
    catalog_counts,
    expected_counts,
    ingest_catalog,
)
from backend.app.datasets.preparation import prepare_dataset
from backend.app.models import Dish
from backend.scripts.ingest_dataset import (
    create_database,
    verify_database_revision,
)


class IntentionalRollback(RuntimeError):
    """Trigger a controlled transaction rollback."""


def verify_rollback(database, prepared):
    """Verify rollback through the real transaction manager."""

    dish_id = prepared.catalog.dishes[0]["id"]

    with database.session() as session:
        original = session.get(Dish, dish_id)

        assert original is not None

        original_price = original.price_paise

    try:
        with database.transaction() as session:
            session.execute(
                update(Dish)
                .where(Dish.id == dish_id)
                .values(price_paise=original_price + 100)
            )

            session.flush()

            actual = session.get(Dish, dish_id)

            assert actual is not None
            assert actual.price_paise == original_price + 100

            raise IntentionalRollback()

    except IntentionalRollback:
        pass

    with database.session() as session:
        restored = session.get(Dish, dish_id)

        assert restored is not None
        assert restored.price_paise == original_price

        assert catalog_counts(session) == expected_counts(prepared)

    print("[PASS] Transaction rollback verified.")


def verify_concurrency(prepared):
    """Run concurrent imports through separate database managers."""

    workers = 3

    barrier = Barrier(workers, timeout=60)

    def worker(worker_id):
        database = create_database("test")

        try:
            verify_database_revision(database)

            barrier.wait()

            started = perf_counter()

            result = ingest_catalog(database, prepared)

            elapsed = perf_counter() - started

            return {
                "worker": worker_id,
                "status": result.status,
                "batch_id": str(result.batch_id),
                "counts": result.counts,
                "seconds": round(elapsed, 3),
            }

        finally:
            database.dispose()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(worker, range(1, workers + 1)))

    for result in results:
        print(result)

    assert all(result["status"] == "already_imported" for result in results)

    assert len({result["batch_id"] for result in results}) == 1

    assert all(result["counts"] == expected_counts(prepared) for result in results)

    print("[PASS] Concurrent repeat ingestion verified.")


def main():
    database = None

    try:
        print("[INFO] Preparing official dataset.")

        prepared = prepare_dataset()

        database = create_database("test")

        verify_database_revision(database)

        with database.session() as session:
            assert catalog_counts(session) == expected_counts(prepared)

            isolation = session.execute(text("SHOW transaction_isolation")).scalar_one()

            assert isolation == "read committed"

        print("[PASS] Test database and isolation verified.")

        verify_rollback(database, prepared)

        verify_concurrency(prepared)

        with database.session() as session:
            assert catalog_counts(session) == expected_counts(prepared)

        print("[PASS] Final catalog counts unchanged.")
        print("[SUCCESS] Transaction verification completed.")

        return 0

    except Exception as exc:
        print(
            "[ERROR] Transaction verification failed:",
            type(exc).__name__,
        )

        return 1

    finally:
        if database is not None:
            database.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
