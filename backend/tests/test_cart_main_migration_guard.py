"""Fail-closed main cart migration tests. All database operations are mocked."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from sqlalchemy.engine import URL

from backend.app.models import Cart
from backend.scripts import migrate_cart_main as guard
from backend.scripts import migrate_cart_test, verify_auth_database, verify_auth_main


def url(host):
    return URL.create(
        "postgresql+psycopg",
        username="neondb_owner",
        password="fake-test-secret",
        host=host,
        database="neondb",
        query={"sslmode": "require"},
    )


TARGETS = guard.Targets(url(guard.MAIN_HOST), url(guard.TEST_HOST))
AUTH_COUNTS = (
    ("addresses", 1),
    ("profile_allergens", 1),
    ("profiles", 1),
    ("users", 1),
)
BEFORE = guard.MainSnapshot(
    guard.AUTH_REVISION,
    guard.VERIFIED_CATALOG_FINGERPRINT,
    AUTH_COUNTS,
    "a" * 64,
    (),
)
AFTER = replace(
    BEFORE, revision=guard.CART_REVISION, cart_counts=guard.EMPTY_CART_COUNTS
)
TEST_READY = migrate_cart_test.Snapshot(
    guard.CART_REVISION, guard.VERIFIED_CATALOG_FINGERPRINT
)


@pytest.fixture(autouse=True)
def forbid_real_connections(monkeypatch):
    """Even a broken workflow must not open a real database connection."""

    def fail(*_args, **_kwargs):
        pytest.fail("Real database access is forbidden in unit tests.")

    monkeypatch.setattr(guard, "new_engine", fail)
    monkeypatch.setattr(migrate_cart_test, "create_engine", fail)
    monkeypatch.setattr(guard, "create_engine", fail)


@pytest.fixture
def workflow(monkeypatch):
    targets = Mock(return_value=TARGETS)
    test = Mock(return_value=TEST_READY)
    read_main = Mock(return_value=BEFORE)
    upgrade = Mock()
    prompt = Mock(return_value=guard.APPROVAL)
    monkeypatch.setattr(guard, "approved_targets", targets)
    monkeypatch.setattr(guard, "inspect_test_read_only", test)
    monkeypatch.setattr(guard, "inspect_main_read_only", read_main)
    monkeypatch.setattr(guard, "upgrade_atomic", upgrade)
    monkeypatch.setattr("builtins.input", prompt)
    return targets, test, read_main, upgrade, prompt


def test_help_requires_no_configuration(monkeypatch):
    targets = Mock(side_effect=AssertionError("configuration was accessed"))
    monkeypatch.setattr(guard, "approved_targets", targets)
    with pytest.raises(SystemExit) as exc:
        guard.main(["--help"])
    assert exc.value.code == 0
    targets.assert_not_called()


@pytest.mark.parametrize("args", [[], ["verify"]])
def test_verify_default_is_main_read_only(workflow, args):
    _, test, read_main, upgrade, prompt = workflow
    assert guard.main(args) == 0
    read_main.assert_called_once_with(TARGETS.main)
    test.assert_not_called()
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_preflight_checks_both_branches_without_upgrade(workflow):
    _, test, read_main, upgrade, prompt = workflow
    assert guard.main(["preflight"]) == 0
    test.assert_called_once_with(TARGETS.test)
    read_main.assert_called_once_with(TARGETS.main)
    upgrade.assert_not_called()
    prompt.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        migrate_cart_test.Snapshot(
            guard.AUTH_REVISION, guard.VERIFIED_CATALOG_FINGERPRINT
        ),
        migrate_cart_test.Snapshot(guard.CART_REVISION, "bad-fingerprint"),
    ],
)
def test_bad_test_checkpoint_blocks_main_access(workflow, bad):
    _, test, read_main, upgrade, prompt = workflow
    test.return_value = bad
    assert guard.main(["upgrade"]) == 1
    read_main.assert_not_called()
    upgrade.assert_not_called()
    prompt.assert_not_called()


def test_already_applied_blocks_upgrade(workflow):
    _, _, read_main, upgrade, prompt = workflow
    read_main.return_value = AFTER
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_not_called()
    prompt.assert_not_called()


@pytest.mark.parametrize(
    "decision", ["", "no", "MIGRATE-CART-TEST", "MIGRATE-AUTH-MAIN"]
)
def test_wrong_confirmation_cannot_upgrade(workflow, decision):
    _, _, _, upgrade, prompt = workflow
    prompt.return_value = decision
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_not_called()


def test_unavailable_input_cannot_upgrade(workflow):
    _, _, _, upgrade, prompt = workflow
    prompt.side_effect = EOFError()
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_not_called()


def test_confirmed_workflow_checks_committed_state(workflow):
    _, _, read_main, upgrade, prompt = workflow
    read_main.side_effect = [BEFORE, AFTER]
    assert guard.main(["upgrade"]) == 0
    upgrade.assert_called_once_with(TARGETS, BEFORE)
    prompt.assert_called_once()
    assert read_main.call_count == 2


def test_failure_does_not_retry_or_disclose_secret(workflow, capsys):
    _, _, _, upgrade, _ = workflow
    upgrade.side_effect = RuntimeError("fake-sensitive-connection-detail")
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_called_once()
    assert "fake-sensitive-connection-detail" not in capsys.readouterr().out


def test_committed_verification_failure_never_retries(workflow):
    _, _, read_main, upgrade, _ = workflow
    read_main.side_effect = [BEFORE, BEFORE]
    assert guard.main(["upgrade"]) == 1
    upgrade.assert_called_once()


def test_configuration_changed_after_commit_blocks_verification(workflow):
    targets, _, read_main, upgrade, _ = workflow
    targets.side_effect = [TARGETS, replace(TARGETS, main=url("other.example.test"))]
    assert guard.main(["upgrade"]) == 1
    read_main.assert_called_once()
    upgrade.assert_called_once()


def test_approved_urls_validate_real_configuration_loaders(monkeypatch):
    def as_text(value):
        return value.render_as_string(hide_password=False)

    def main_config(path, **_kwargs):
        target = TARGETS.main
        if path.name == ".env":
            target = target.set(host=verify_auth_main.EXPECTED_POOLED_HOST)
        return {"DATABASE_URL": as_text(target)}

    monkeypatch.setattr(verify_auth_main, "dotenv_values", main_config)
    monkeypatch.setattr(
        verify_auth_database,
        "dotenv_values",
        lambda *_args, **_kwargs: {"DATABASE_URL": as_text(TARGETS.test)},
    )
    assert guard.approved_targets() == TARGETS


@pytest.mark.parametrize(
    "which,wrong",
    [
        ("main", url(guard.TEST_HOST)),
        ("main", url(verify_auth_main.EXPECTED_POOLED_HOST)),
        ("main", url("localhost")),
        ("test", url(guard.MAIN_HOST)),
        ("test", url("other.example.test")),
    ],
)
def test_wrong_target_fails_closed(monkeypatch, which, wrong):
    targets = replace(TARGETS, **{which: wrong})
    monkeypatch.setattr(guard, "get_main_database_url", lambda: targets.main)
    monkeypatch.setattr(guard, "get_test_database_url", lambda: targets.test)
    with pytest.raises(guard.CartMigrationGuardError):
        guard.approved_targets()


@pytest.mark.parametrize(
    "field,value",
    [
        ("revision", guard.AUTH_REVISION),
        ("catalog_fingerprint", "different"),
        ("auth_counts", (("users", 2),)),
        ("auth_fingerprint", "b" * 64),
        ("cart_counts", (("cart_items", 0), ("carts", 1))),
    ],
)
def test_preservation_mismatch_rejected(field, value):
    with pytest.raises(guard.CartMigrationGuardError):
        guard.require_preserved(BEFORE, replace(AFTER, **{field: value}))


def test_preserves_nonempty_authentication_tables():
    guard.require_preserved(BEFORE, AFTER)
    assert BEFORE.auth_fingerprint not in repr(BEFORE)


def test_parent_metadata_only_excludes_cart_tables():
    original = set(Cart.metadata.tables)
    parent = guard.parent_metadata()
    assert set(parent.tables) == guard.BASE_TABLES - {"alembic_version"}
    assert set(Cart.metadata.tables) == original
    assert guard.CART_TABLES <= original


def test_auth_digest_detects_equal_count_content_change(capsys):
    connection = Mock()
    connection.execute.side_effect = [
        [("a" * 64,)],
        [("b" * 64,)],
        [("c" * 64,)],
        [("d" * 64,)],
        [("a" * 64,)],
        [("b" * 64,)],
        [("c" * 64,)],
        [("e" * 64,)],
    ]
    before_counts, before_digest = guard.auth_state(connection)
    after_counts, after_digest = guard.auth_state(connection)
    assert before_counts == after_counts == AUTH_COUNTS
    assert before_digest != after_digest
    for invocation in connection.execute.call_args_list:
        sql = str(invocation.args[0])
        assert "sha256" in sql and "SELECT row_hash FROM" in sql
    output = capsys.readouterr().out
    assert before_digest not in output and after_digest not in output
    assert "a" * 64 not in output


def test_read_only_main_rejects_wrong_url(monkeypatch):
    monkeypatch.setattr(guard, "approved_targets", lambda: TARGETS)
    with pytest.raises(guard.CartMigrationGuardError):
        guard.inspect_main_read_only(TARGETS.test)


def fake_engine(monkeypatch):
    engine, connection = Mock(), Mock()
    transaction = engine.begin.return_value
    transaction.__enter__ = Mock(return_value=connection)
    transaction.__exit__ = Mock(return_value=False)
    connect = Mock(return_value=engine)
    monkeypatch.setattr(guard, "new_engine", connect)
    monkeypatch.setattr(guard, "set_local_limits", Mock())
    return engine, connection, transaction, connect


def test_read_only_verifies_schema_in_transaction(monkeypatch):
    engine, connection, transaction, connect = fake_engine(monkeypatch)
    monkeypatch.setattr(guard, "approved_targets", lambda: TARGETS)
    monkeypatch.setattr(guard, "inspect_snapshot", Mock(return_value=BEFORE))
    schema = Mock()
    monkeypatch.setattr(guard, "check_schema", schema)
    assert guard.inspect_main_read_only(TARGETS.main) == BEFORE
    connect.assert_called_once_with(TARGETS.main)
    assert "READ ONLY" in str(connection.execute.call_args_list[0].args[0])
    schema.assert_called_once_with(connection, guard.AUTH_REVISION)
    transaction.__exit__.assert_called_once_with(None, None, None)
    engine.dispose.assert_called_once()


@pytest.fixture
def atomic(monkeypatch):
    engine, connection, transaction, connect = fake_engine(monkeypatch)
    monkeypatch.setattr(guard, "approved_targets", lambda: TARGETS)
    test = Mock()
    monkeypatch.setattr(guard, "verify_test_checkpoint", test)
    snapshot = Mock(side_effect=[BEFORE, AFTER])
    monkeypatch.setattr(guard, "inspect_snapshot", snapshot)
    schema = Mock()
    monkeypatch.setattr(guard, "check_schema", schema)
    config = Mock()
    monkeypatch.setattr(guard, "migration_config", Mock(return_value=config))
    upgrade = Mock()
    monkeypatch.setattr(guard.command, "upgrade", upgrade)
    return (
        engine,
        connection,
        transaction,
        connect,
        snapshot,
        schema,
        config,
        upgrade,
        test,
    )


def test_atomic_main_migration_locks_and_verifies(atomic):
    (
        engine,
        connection,
        transaction,
        connect,
        snapshot,
        schema,
        config,
        upgrade,
        test,
    ) = atomic
    guard.upgrade_atomic(TARGETS, BEFORE)
    connect.assert_called_once_with(TARGETS.main)
    test.assert_called_once_with(TARGETS.test)
    assert snapshot.call_count == 2
    assert schema.call_args_list[0].args == (connection, guard.AUTH_REVISION)
    assert schema.call_args_list[1].args == (connection, guard.CART_REVISION)
    assert "ACCESS EXCLUSIVE" in str(connection.execute.call_args_list[0].args[0])
    assert "SHARE ROW EXCLUSIVE" in str(connection.execute.call_args_list[1].args[0])
    upgrade.assert_called_once_with(config, guard.CART_REVISION)
    transaction.__exit__.assert_called_once_with(None, None, None)
    engine.dispose.assert_called_once()


def test_changed_targets_prevent_connection(atomic, monkeypatch):
    _, _, _, connect, _, _, _, upgrade, test = atomic
    monkeypatch.setattr(
        guard,
        "approved_targets",
        lambda: replace(TARGETS, main=url("other.example.test")),
    )
    with pytest.raises(guard.CartMigrationGuardError):
        guard.upgrade_atomic(TARGETS, BEFORE)
    connect.assert_not_called()
    upgrade.assert_not_called()
    test.assert_not_called()


def test_changed_state_blocks_ddl_and_rolls_back(atomic):
    _, _, transaction, _, snapshot, _, _, upgrade, _ = atomic
    snapshot.side_effect = [replace(BEFORE, auth_fingerprint="different")]
    with pytest.raises(guard.CartMigrationGuardError):
        guard.upgrade_atomic(TARGETS, BEFORE)
    upgrade.assert_not_called()
    assert transaction.__exit__.call_args.args[0] is guard.CartMigrationGuardError


def test_changed_auth_after_ddl_rolls_back(atomic):
    _, _, transaction, _, snapshot, _, _, upgrade, _ = atomic
    snapshot.side_effect = [BEFORE, replace(AFTER, auth_fingerprint="different")]
    with pytest.raises(guard.CartMigrationGuardError):
        guard.upgrade_atomic(TARGETS, BEFORE)
    upgrade.assert_called_once()
    assert transaction.__exit__.call_args.args[0] is guard.CartMigrationGuardError


@pytest.mark.parametrize("fails_before", [True, False])
def test_schema_drift_causes_rollback(atomic, fails_before):
    engine, _, transaction, _, _, schema, _, upgrade, _ = atomic
    schema.side_effect = (
        [RuntimeError("drift")] if fails_before else [None, RuntimeError("drift")]
    )
    with pytest.raises(RuntimeError, match="drift"):
        guard.upgrade_atomic(TARGETS, BEFORE)
    assert upgrade.call_count == (0 if fails_before else 1)
    assert transaction.__exit__.call_args.args[0] is RuntimeError
    engine.dispose.assert_called_once()


def test_application_config_points_to_test_and_is_rejected(monkeypatch):
    def invalid_main(path, **_kwargs):
        target = TARGETS.main if path.name == ".env.migration" else TARGETS.test
        return {"DATABASE_URL": target.render_as_string(hide_password=False)}

    monkeypatch.setattr(verify_auth_main, "dotenv_values", invalid_main)
    with pytest.raises(RuntimeError, match="Application database endpoint"):
        guard.approved_targets()


@pytest.mark.parametrize("field", ["password", "query"])
def test_insecure_main_config_rejected(monkeypatch, field):
    bad = (
        TARGETS.main._replace(password=None)
        if field == "password"
        else TARGETS.main.set(query={"sslmode": "disable"})
    )
    monkeypatch.setattr(
        verify_auth_main,
        "dotenv_values",
        lambda *_args, **_kwargs: {
            "DATABASE_URL": bad.render_as_string(hide_password=False)
        },
    )
    with pytest.raises(RuntimeError):
        guard.approved_targets()


def test_parent_schema_check_compares_without_cart_models(monkeypatch):
    connection = Mock()
    context = Mock()
    monkeypatch.setattr(guard, "migration_config", Mock())
    monkeypatch.setattr(guard.MigrationContext, "configure", Mock(return_value=context))
    compare = Mock(return_value=[])
    check = Mock()
    monkeypatch.setattr(guard, "compare_metadata", compare)
    monkeypatch.setattr(guard.command, "check", check)
    guard.check_schema(connection, guard.AUTH_REVISION)
    assert compare.call_args.args[0] is context
    assert set(compare.call_args.args[1].tables) == guard.BASE_TABLES - {
        "alembic_version"
    }
    check.assert_not_called()
    compare.return_value = [("unexpected drift",)]
    with pytest.raises(guard.CartMigrationGuardError):
        guard.check_schema(connection, guard.AUTH_REVISION)


def test_cart_schema_check_uses_actual_alembic_head(monkeypatch):
    connection, config = Mock(), Mock()
    monkeypatch.setattr(guard, "migration_config", Mock(return_value=config))
    compare = Mock()
    check = Mock()
    monkeypatch.setattr(guard, "compare_metadata", compare)
    monkeypatch.setattr(guard.command, "check", check)
    guard.check_schema(connection, guard.CART_REVISION)
    check.assert_called_once_with(config)
    compare.assert_not_called()


def test_main_snapshot_wrong_revision_rejected(monkeypatch):
    connection = Mock()
    db_result, role_result, version_result = Mock(), Mock(), Mock()
    db_result.scalar_one.return_value = guard.EXPECTED_DATABASE
    role_result.scalar_one.return_value = "neondb_owner"
    version_result.scalars.return_value.all.return_value = ["unapproved"]
    connection.execute.side_effect = [db_result, role_result, version_result]
    inspection = Mock()
    monkeypatch.setattr(guard, "inspect", inspection)
    with pytest.raises(guard.CartMigrationGuardError):
        guard.inspect_snapshot(connection)
    inspection.assert_not_called()
