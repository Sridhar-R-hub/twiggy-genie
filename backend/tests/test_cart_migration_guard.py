"""Fail-closed tests for the guarded cart migration; no network connections."""

from unittest.mock import Mock

import pytest
from sqlalchemy.engine import make_url

from backend.scripts import migrate_cart_test as guard

TEST_URL = make_url(
    f"postgresql+psycopg://test_user:fake_secret@{guard.EXPECTED_HOST}/neondb"
)
BEFORE = guard.Snapshot(guard.AUTH_REVISION, guard.VERIFIED_CATALOG_FINGERPRINT)
AFTER = guard.Snapshot(guard.CART_REVISION, guard.VERIFIED_CATALOG_FINGERPRINT)


@pytest.fixture
def workflow(monkeypatch):
    approved = Mock(return_value=TEST_URL)
    verify = Mock(return_value=BEFORE)
    upgrade = Mock()
    prompt = Mock(return_value=guard.APPROVAL)
    monkeypatch.setattr(guard, "approved_url", approved)
    monkeypatch.setattr(guard, "inspect_read_only", verify)
    monkeypatch.setattr(guard, "upgrade_atomic", upgrade)
    monkeypatch.setattr("builtins.input", prompt)
    return approved, verify, upgrade, prompt


def test_approved_url_only_connects_to_isolated_host(monkeypatch):
    monkeypatch.setattr(guard, "get_test_database_url", lambda: TEST_URL)
    monkeypatch.setattr(
        guard,
        "get_main_database_url",
        lambda: TEST_URL.set(host="main.example.test"),
    )
    assert guard.approved_url() == TEST_URL


@pytest.mark.parametrize("host", ["other.example.test", "localhost", None])
def test_unexpected_test_hosts_rejected(monkeypatch, host):
    # set(host=None) preserves the old host; construct explicitly for this case.
    invalid = TEST_URL._replace(host=host)
    monkeypatch.setattr(guard, "get_test_database_url", lambda: invalid)
    monkeypatch.setattr(
        guard, "get_main_database_url", lambda: TEST_URL.set(host="main.example.test")
    )
    with pytest.raises(guard.CartMigrationGuardError):
        guard.approved_url()


def test_test_main_collision_blocked(monkeypatch):
    monkeypatch.setattr(guard, "get_test_database_url", lambda: TEST_URL)
    monkeypatch.setattr(guard, "get_main_database_url", lambda: TEST_URL)
    with pytest.raises(guard.CartMigrationGuardError, match="endpoints match"):
        guard.approved_url()


def test_revision_graph_and_exact_connection(monkeypatch):
    # The historical cart wrapper must still bind the exact connection when
    # used at its original revision, but reject a later project head.
    graph = Mock()
    graph.get_current_head.return_value = guard.CART_REVISION
    graph.get_revision.return_value.down_revision = guard.AUTH_REVISION
    monkeypatch.setattr(guard.ScriptDirectory, "from_config", Mock(return_value=graph))
    connection = Mock()
    config = guard.migration_config(connection)
    assert config.attributes["connection"] is connection


def test_cart_wrapper_rejects_new_order_head():
    with pytest.raises(
        guard.CartMigrationGuardError, match="Unexpected local migration head"
    ):
        guard.migration_config(Mock())


def test_verify_is_read_only(workflow):
    _, verify, upgrade, prompt = workflow
    assert guard.main(["verify"]) == 0
    verify.assert_called_once_with(TEST_URL)
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_cancelled_upgrade(workflow):
    _, verify, upgrade, prompt = workflow
    prompt.return_value = "no"
    assert guard.main(["upgrade"]) == 1
    verify.assert_called_once_with(TEST_URL)
    upgrade.assert_not_called()


def test_already_migrated_upgrade_blocked(workflow):
    _, verify, upgrade, prompt = workflow
    verify.return_value = AFTER
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_upgrade_then_committed_verification(workflow):
    _, verify, upgrade, prompt = workflow
    verify.side_effect = [BEFORE, AFTER]
    assert guard.main(["upgrade"]) == 0
    prompt.assert_called_once()
    upgrade.assert_called_once_with(TEST_URL, BEFORE)
    assert verify.call_count == 2


def test_failed_commit_verification_does_not_retry(workflow):
    _, verify, upgrade, _ = workflow
    verify.side_effect = [BEFORE, BEFORE]
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_called_once()


def test_changed_configuration_blocks_connection(monkeypatch):
    monkeypatch.setattr(
        guard, "approved_url", lambda: TEST_URL.set(host="other.example.test")
    )
    connect = Mock()
    monkeypatch.setattr(guard, "create_engine", connect)
    with pytest.raises(guard.CartMigrationGuardError, match="changed after approval"):
        guard.upgrade_atomic(TEST_URL, BEFORE)
    connect.assert_not_called()


def test_preflight_error_does_not_print_secret(workflow, capsys):
    _, verify, upgrade, _ = workflow
    verify.side_effect = ValueError("sensitive-password-example")
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_not_called()
    assert "sensitive-password-example" not in capsys.readouterr().out


def test_atomic_upgrade_uses_one_transaction(monkeypatch):
    connection = Mock()
    engine = Mock()
    transaction = engine.begin.return_value
    transaction.__enter__ = Mock(return_value=connection)
    transaction.__exit__ = Mock(return_value=False)
    create_engine = Mock(return_value=engine)
    inspect_snapshot = Mock(side_effect=[BEFORE, AFTER])
    config = Mock()
    upgrade, check = Mock(), Mock()
    monkeypatch.setattr(guard, "approved_url", lambda: TEST_URL)
    monkeypatch.setattr(guard, "create_engine", create_engine)
    monkeypatch.setattr(guard, "set_local_limits", Mock())
    monkeypatch.setattr(guard, "inspect_snapshot", inspect_snapshot)
    monkeypatch.setattr(guard, "migration_config", Mock(return_value=config))
    monkeypatch.setattr(guard.command, "upgrade", upgrade)
    monkeypatch.setattr(guard.command, "check", check)
    guard.upgrade_atomic(TEST_URL, BEFORE)
    assert inspect_snapshot.call_count == 2
    upgrade.assert_called_once_with(config, guard.CART_REVISION)
    check.assert_called_once_with(config)
    transaction.__exit__.assert_called_once_with(None, None, None)
    engine.dispose.assert_called_once()


def test_drift_failure_leaves_transaction_as_error(monkeypatch):
    connection = Mock()
    engine = Mock()
    transaction = engine.begin.return_value
    transaction.__enter__ = Mock(return_value=connection)
    transaction.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(guard, "approved_url", lambda: TEST_URL)
    monkeypatch.setattr(guard, "create_engine", Mock(return_value=engine))
    monkeypatch.setattr(guard, "set_local_limits", Mock())
    monkeypatch.setattr(guard, "inspect_snapshot", Mock(side_effect=[BEFORE, AFTER]))
    monkeypatch.setattr(guard, "migration_config", Mock())
    monkeypatch.setattr(guard.command, "upgrade", Mock())
    monkeypatch.setattr(guard.command, "check", Mock(side_effect=RuntimeError("drift")))
    with pytest.raises(RuntimeError, match="drift"):
        guard.upgrade_atomic(TEST_URL, BEFORE)
    assert transaction.__exit__.call_args.args[0] is RuntimeError
    engine.dispose.assert_called_once()
