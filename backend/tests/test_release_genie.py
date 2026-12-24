"""Offline release safety checks; no actual remote operations."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.scripts import release_genie as release


class TestReleaseGenie(unittest.TestCase):
    def test_source_paths_exclude_private_files(self):
        for path in (
            "frontend/package-lock.json",
            "backend/app/main.py",
            ".env.example",
            "frontend/.env.example",
            ".github/workflows/ci.yml",
        ):
            self.assertTrue(release.source_path(path), path)
        for path in (
            ".env",
            "data/raw/intents.json",
            "data/reports/genie-evaluation.json",
            "backend/.env.production",
            "frontend/node_modules/example/index.js",
            "auth_migration_review.sql",
            "../backend/app/main.py",
        ):
            self.assertFalse(release.source_path(path), path)

    def test_secret_scan_uses_no_secret_output(self):
        self.assertTrue(release.scan(".env.example", b"DATABASE_URL=\nPORT=8000"))
        self.assertFalse(release.scan("backend/app/main.py", b"AIza" + b"x" * 35))
        self.assertFalse(release.scan(".env.example", b"GEMINI_API_KEY=" + b"x"))
        self.assertFalse(release.scan("backend/a.py", b"postgresql://" + b"u:p@host"))
        self.assertTrue(
            release.scan(
                "backend/tests/test_database.py",
                release.FIXTURE_URLS["backend/tests/test_database.py"],
            )
        )

    def test_release_scanner_can_scan_its_own_source(self):
        path = Path(release.__file__)
        self.assertTrue(
            release.scan("backend/scripts/release_genie.py", path.read_bytes())
        )
        for filename, fixture in release.FIXTURE_URLS.items():
            with self.subTest(filename=filename):
                self.assertTrue(release.scan(filename, fixture))
                self.assertFalse(
                    release.scan("backend/scripts/release_genie.py", fixture)
                )
                # An unrelated credential in the fixture file still fails.
                other_url = b"".join((b"postgresql://", b"user:other@host/db"))
                self.assertFalse(release.scan(filename, fixture + b"\n" + other_url))

    def test_stage_only_in_temporary_repo(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def git(*args):
                return subprocess.run(
                    ["git", *args],
                    cwd=root,
                    check=True,
                    capture_output=True,
                ).stdout

            git("init", "-b", "main")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "Test")
            git(
                "remote",
                "add",
                "origin",
                "https://github.com/Sridhar-R-hub/twiggy-genie.git",
            )
            (root / "README.md").write_text("Initial\n", encoding="utf-8")
            (root / "frontend").mkdir()
            (root / "frontend/package-lock.json").write_text("{}\n", encoding="utf-8")
            git("add", "README.md", "frontend/package-lock.json")
            git("commit", "-m", "fixture")
            (root / "README.md").write_text("Updated\n", encoding="utf-8")
            (root / ".env").write_text("PRIVATE=fixture", encoding="utf-8")
            (root / "auth_migration_review.sql").write_text(
                "SELECT 1;", encoding="utf-8"
            )
            with patch.object(release, "ROOT", root):
                release.publish(commit=False, push=False)
                self.assertEqual(
                    git("diff", "--cached", "--name-only").strip(), b"README.md"
                )
                git("add", ".env")
                with self.assertRaisesRegex(release.ReleaseError, "Private paths"):
                    release.publish(commit=False, push=False)
