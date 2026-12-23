"""No-network tests for the dedicated guarded order migration."""

from unittest.mock import Mock

import pytest

from backend.scripts import migrate_orders as guard


def snapshot(revision, *, digest="preserved", orders=()):
    return guard.Snapshot(
        revision,
        guard.VERIFIED_CATALOG_FINGERPRINT,
        tuple((table, 0) for table in sorted(guard.PRESERVED_TABLES)),
        digest,
        orders,
    )


BEFORE = snapshot(guard.CART_REVISION)
AFTER = snapshot(guard.ORDER_REVISION, orders=guard.EMPTY_ORDERS)


def test_order_migration_graph():
    connection = Mock()
    config = guard.migration_config(connection)
    assert config.attributes["connection"] is connection
    metadata = guard.parent_metadata()
    assert set(metadata.tables) == guard.PARENT_TABLES - {"alembic_version"}
    assert not any(
        c.name == "uq_carts_id_user_id" for c in metadata.tables["carts"].constraints
    )


@pytest.mark.parametrize(
    "after",
    [
        snapshot(guard.CART_REVISION),
        snapshot(guard.ORDER_REVISION, digest="changed", orders=guard.EMPTY_ORDERS),
        snapshot(guard.ORDER_REVISION, orders=(("orders", 1),)),
    ],
)
def test_drift_or_nonempty_new_tables_fail(after):
    with pytest.raises(guard.CartMigrationGuardError):
        guard.require_preserved(BEFORE, after)


def test_valid_post_migration_state():
    guard.require_preserved(BEFORE, AFTER)


@pytest.fixture
def workflow(monkeypatch):
    url = Mock(host="isolated.example.test")
    resolve = Mock(return_value=url)
    verify = Mock(return_value=BEFORE)
    upgrade = Mock()
    prompt = Mock(return_value="MIGRATE-ORDERS-TEST")
    monkeypatch.setattr(guard, "_url", resolve)
    monkeypatch.setattr(guard, "verify", verify)
    monkeypatch.setattr(guard, "upgrade", upgrade)
    monkeypatch.setattr("builtins.input", prompt)
    return url, verify, upgrade, prompt


@pytest.mark.parametrize("action", ["preflight", "verify"])
def test_read_only_commands(workflow, action):
    url, verify, upgrade, prompt = workflow
    assert guard.main(["--target", "test", action]) == 0
    verify.assert_called_once_with("test", url)
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_invalid_confirmation_no_write(workflow):
    _, _, upgrade, prompt = workflow
    prompt.return_value = "no"
    assert guard.main(["--target", "test", "upgrade"]) == 1
    upgrade.assert_not_called()


def test_approved_test_upgrade_verifies_committed_state(workflow):
    url, verify, upgrade, _ = workflow
    verify.side_effect = [BEFORE, AFTER]
    assert guard.main(["--target", "test", "upgrade"]) == 0
    upgrade.assert_called_once_with("test", url, BEFORE)


def test_main_requires_isolated_checkpoint(workflow, monkeypatch):
    _, _, upgrade, prompt = workflow
    monkeypatch.setattr(
        guard,
        "_verify_isolated_checkpoint",
        Mock(side_effect=guard.CartMigrationGuardError("Test migration pending")),
    )
    assert guard.main(["--target", "main", "upgrade"]) == 1
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_changed_target_rejected_before_connect(monkeypatch):
    original = Mock()
    monkeypatch.setattr(guard, "_url", Mock(return_value=Mock()))
    engine = Mock()
    monkeypatch.setattr(guard, "new_engine", engine)
    with pytest.raises(guard.CartMigrationGuardError):
        guard.upgrade("test", original, BEFORE)
    engine.assert_not_called()
