"""Unit tests for ingestion CLI safety and target selection."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.scripts import ingest_dataset as cli

MAIN_HOST = "ep-aged-hill-bih7wkh2.c-5.ap-southeast-1.aws.neon.tech"

TEST_HOST = "ep-cool-firefly-bic8u48o.c-5.ap-southeast-1.aws.neon.tech"


def fake_url(
    host,
    database="neondb",
    sslmode="require",
    driver="postgresql",
):
    """Construct synthetic credentials for offline tests."""
    return f"{driver}://fake_user:fake_password@{host}/{database}?sslmode={sslmode}"


@pytest.fixture
def configured_urls(monkeypatch):
    urls = {
        ".env": fake_url(
            MAIN_HOST.replace(
                ".c-5.",
                "-pooler.c-5.",
            )
        ),
        ".env.migration": fake_url(MAIN_HOST),
        ".env.migration-test": fake_url(TEST_HOST),
    }

    monkeypatch.setattr(
        cli,
        "read_database_url",
        lambda filename: urls[filename],
    )

    return urls


@pytest.fixture
def prepared():
    return SimpleNamespace(
        manifest_hash="a" * 64,
        warnings=(),
        catalog=SimpleNamespace(
            intent_count=40,
            counts={
                "restaurants": 120,
                "dishes": 3000,
                "allergens": 7,
                "dish_allergens": 3133,
                "intents": 40,
            },
        ),
    )


@pytest.fixture
def cli_mocks(monkeypatch, prepared):
    mocks = SimpleNamespace(
        prepare=MagicMock(return_value=prepared),
        validate=MagicMock(),
        database=MagicMock(),
        create=MagicMock(),
        revision=MagicMock(),
        ingest=MagicMock(),
    )

    mocks.create.return_value = mocks.database

    monkeypatch.setattr(
        cli,
        "prepare_dataset",
        mocks.prepare,
    )

    monkeypatch.setattr(
        cli,
        "validate_manifest",
        mocks.validate,
    )

    monkeypatch.setattr(
        cli,
        "create_database",
        mocks.create,
    )

    monkeypatch.setattr(
        cli,
        "verify_database_revision",
        mocks.revision,
    )

    monkeypatch.setattr(
        cli,
        "ingest_catalog",
        mocks.ingest,
    )

    return mocks


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(
        sys,
        "argv",
        ["ingest_dataset", *args],
    )

    return cli.main()


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--dry-run", "--target", "main"],
        ["--dry-run", "--target", "test"],
        ["--verify-only"],
        ["--target", "invalid"],
        ["--dry-run", "--verify-only"],
    ],
)
def test_invalid_arguments(
    monkeypatch,
    cli_mocks,
    args,
):
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, *args)

    assert exc.value.code == 2

    cli_mocks.prepare.assert_not_called()
    cli_mocks.create.assert_not_called()
    cli_mocks.ingest.assert_not_called()


def test_help_requires_no_database(
    monkeypatch,
    cli_mocks,
    capsys,
):
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "--help")

    assert exc.value.code == 0

    assert "--dry-run" in capsys.readouterr().out

    cli_mocks.create.assert_not_called()


def test_dry_run_never_connects(
    monkeypatch,
    cli_mocks,
    capsys,
):
    assert (
        run_cli(
            monkeypatch,
            "--dry-run",
        )
        == 0
    )

    cli_mocks.prepare.assert_called_once()
    cli_mocks.validate.assert_called_once()

    cli_mocks.create.assert_not_called()
    cli_mocks.revision.assert_not_called()
    cli_mocks.ingest.assert_not_called()

    assert "6261" in capsys.readouterr().out


@pytest.mark.parametrize(
    "target",
    ["test", "main"],
)
def test_cancelled_confirmation(
    monkeypatch,
    cli_mocks,
    target,
):
    monkeypatch.setattr(
        "builtins.input",
        lambda _: "CANCEL",
    )

    assert (
        run_cli(
            monkeypatch,
            "--target",
            target,
        )
        == 1
    )

    cli_mocks.create.assert_called_once_with(target)

    cli_mocks.ingest.assert_not_called()

    cli_mocks.database.dispose.assert_called_once()


@pytest.mark.parametrize(
    ("target", "confirmation"),
    [
        ("test", "INGEST-TEST"),
        ("main", "INGEST-MAIN"),
    ],
)
def test_confirmed_ingestion(
    monkeypatch,
    cli_mocks,
    prepared,
    target,
    confirmation,
):
    monkeypatch.setattr(
        "builtins.input",
        lambda _: confirmation,
    )

    cli_mocks.ingest.return_value = SimpleNamespace(
        status="imported",
        batch_id=uuid4(),
        manifest_hash=prepared.manifest_hash,
        counts=cli.expected_counts(prepared),
    )

    assert (
        run_cli(
            monkeypatch,
            "--target",
            target,
        )
        == 0
    )

    cli_mocks.ingest.assert_called_once_with(
        cli_mocks.database,
        prepared,
    )

    cli_mocks.database.dispose.assert_called_once()


def test_wrong_target_confirmation(
    monkeypatch,
    cli_mocks,
):
    monkeypatch.setattr(
        "builtins.input",
        lambda _: "INGEST-TEST",
    )

    assert (
        run_cli(
            monkeypatch,
            "--target",
            "main",
        )
        == 1
    )

    cli_mocks.ingest.assert_not_called()


def test_revision_failure_blocks_ingestion(
    monkeypatch,
    cli_mocks,
):
    cli_mocks.revision.side_effect = cli.IngestionCLIError("Unexpected schema revision")

    assert (
        run_cli(
            monkeypatch,
            "--target",
            "test",
        )
        == 1
    )

    cli_mocks.ingest.assert_not_called()

    cli_mocks.database.dispose.assert_called_once()


def test_preparation_failure_blocks_database(
    monkeypatch,
    cli_mocks,
):
    cli_mocks.prepare.side_effect = ValueError("Synthetic preparation failure")

    assert (
        run_cli(
            monkeypatch,
            "--target",
            "test",
        )
        == 1
    )

    cli_mocks.create.assert_not_called()
    cli_mocks.ingest.assert_not_called()


def test_ingestion_failure_hides_sensitive_details(
    monkeypatch,
    cli_mocks,
    capsys,
):
    monkeypatch.setattr(
        "builtins.input",
        lambda _: "INGEST-TEST",
    )

    cli_mocks.ingest.side_effect = RuntimeError("synthetic_secret_password")

    assert (
        run_cli(
            monkeypatch,
            "--target",
            "test",
        )
        == 1
    )

    captured = capsys.readouterr()

    assert "RuntimeError" in captured.err

    assert "synthetic_secret_password" not in (captured.out + captured.err)

    cli_mocks.database.dispose.assert_called_once()


def test_verify_only_never_ingests(
    monkeypatch,
    cli_mocks,
    prepared,
):
    session = cli_mocks.database.session.return_value.__enter__.return_value

    batch = SimpleNamespace(id=uuid4())

    session.execute.return_value.scalar_one_or_none.return_value = batch

    verifier = MagicMock(return_value=cli.expected_counts(prepared))

    monkeypatch.setattr(
        cli,
        "verify_catalog",
        verifier,
    )

    confirmation = MagicMock()

    monkeypatch.setattr(
        "builtins.input",
        confirmation,
    )

    assert (
        run_cli(
            monkeypatch,
            "--target",
            "test",
            "--verify-only",
        )
        == 0
    )

    cli_mocks.ingest.assert_not_called()
    confirmation.assert_not_called()

    verifier.assert_called_once_with(
        session,
        prepared,
        batch.id,
    )

    first_statement = session.execute.call_args_list[0]

    assert "SET TRANSACTION READ ONLY" in str(first_statement.args[0])


@pytest.mark.parametrize(
    "target",
    ["test", "main"],
)
def test_valid_database_target(
    monkeypatch,
    configured_urls,
    target,
):
    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    assert cli.create_database(target) is (manager.return_value)

    settings = manager.call_args.args[0]

    expected = (
        configured_urls[".env.migration-test"]
        if target == "test"
        else configured_urls[".env.migration"]
    )

    assert settings.database_url.get_secret_value() == expected

    assert settings.database_pool_size == 1


@pytest.mark.parametrize(
    "url",
    [
        fake_url(MAIN_HOST),
        fake_url("unexpected.example.com"),
        fake_url(
            TEST_HOST.replace(
                ".c-5.",
                "-pooler.c-5.",
            )
        ),
        fake_url(
            TEST_HOST,
            database="wrong_database",
        ),
        fake_url(
            TEST_HOST,
            sslmode="disable",
        ),
        fake_url(
            TEST_HOST,
            driver="mysql",
        ),
        fake_url("ep-cool-firefly-bic8u48o.example.com"),
    ],
)
def test_unsafe_test_database_rejected(
    monkeypatch,
    configured_urls,
    url,
):
    configured_urls[".env.migration-test"] = url

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(cli.IngestionCLIError):
        cli.create_database("test")

    manager.assert_not_called()


def test_main_cannot_target_test_database(
    monkeypatch,
    configured_urls,
):
    configured_urls[".env.migration"] = fake_url(TEST_HOST)

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(cli.IngestionCLIError):
        cli.create_database("main")

    manager.assert_not_called()


def test_unexpected_application_endpoint(
    monkeypatch,
    configured_urls,
):
    configured_urls[".env"] = fake_url("unexpected.example.com")

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(cli.IngestionCLIError):
        cli.create_database("test")

    manager.assert_not_called()


def test_missing_configuration(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        cli,
        "PROJECT_ROOT",
        tmp_path,
    )

    with pytest.raises(
        cli.IngestionCLIError,
        match="configuration file is missing",
    ):
        cli.read_database_url(".env")


def test_missing_database_url(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        cli,
        "PROJECT_ROOT",
        tmp_path,
    )

    (tmp_path / ".env").write_text(
        "APP_NAME=Test\n",
        encoding="utf-8",
    )

    with pytest.raises(
        cli.IngestionCLIError,
        match="DATABASE_URL is missing",
    ):
        cli.read_database_url(".env")


@pytest.mark.parametrize(
    ("database_name", "revisions", "valid"),
    [
        ("neondb", ["0e6e4822aea2"], True),
        ("wrong_database", ["0e6e4822aea2"], False),
        ("neondb", [], False),
        ("neondb", ["wrong_revision"], False),
        ("neondb", ["revision1", "revision2"], False),
    ],
)
def test_database_revision_validation(
    database_name,
    revisions,
    valid,
):
    database = MagicMock()

    session = database.session.return_value.__enter__.return_value

    session.execute.return_value.scalar_one.return_value = database_name

    session.execute.return_value.scalars.return_value.all.return_value = revisions

    if valid:
        cli.verify_database_revision(database)
    else:
        with pytest.raises(cli.IngestionCLIError):
            cli.verify_database_revision(database)


@pytest.mark.parametrize(
    "option",
    [
        "host=unexpected.example.com",
        "hostaddr=127.0.0.1",
        "dbname=wrong_database",
        "service=unexpected_service",
        "options=-csearch_path%3Dunexpected",
        "port=5433",
        "user=unexpected_user",
    ],
)
def test_connection_override_rejected(
    monkeypatch,
    configured_urls,
    option,
):
    configured_urls[".env.migration-test"] += f"&{option}"

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(
        cli.IngestionCLIError,
        match="Unsupported connection URL options",
    ):
        cli.create_database("test")

    manager.assert_not_called()


def test_full_hostname_mismatch_rejected(
    monkeypatch,
    configured_urls,
):
    configured_urls[".env.migration-test"] = fake_url(
        "ep-cool-firefly-bic8u48o.unexpected.aws.neon.tech"
    )

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(cli.IngestionCLIError):
        cli.create_database("test")

    manager.assert_not_called()


def test_application_override_rejected(
    monkeypatch,
    configured_urls,
):
    configured_urls[".env"] += "&hostaddr=127.0.0.1"

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    with pytest.raises(cli.IngestionCLIError):
        cli.create_database("test")

    manager.assert_not_called()


def test_channel_binding_supported(
    monkeypatch,
    configured_urls,
):
    configured_urls[".env.migration-test"] += "&channel_binding=require"

    manager = MagicMock()

    monkeypatch.setattr(
        cli,
        "DatabaseManager",
        manager,
    )

    assert cli.create_database("test") is (manager.return_value)
