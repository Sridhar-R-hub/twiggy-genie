"""Guarded Git publication for the working Twiggy Genie source tree."""

import argparse
import re
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
ROOT_FILES = {
    ".env.example",
    ".gitignore",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "README.md",
    "REQUIREMENTS.md",
    "SECURITY.md",
    "alembic.ini",
    "finalize_genie.cmd",
    "pyproject.toml",
    "verify_genie.cmd",
}
SOURCE_SUFFIXES = {
    ".py",
    ".md",
    ".txt",
    ".ini",
    ".mako",
    ".json",
    ".ts",
    ".tsx",
    ".css",
    ".mjs",
    ".js",
    ".yml",
    ".yaml",
    ".toml",
}
SECRET_PATTERNS = (
    re.compile(rb"AIza[0-9A-Za-z_-]{35}"),
    re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(rb"(?:postgres(?:ql)?(?:\+psycopg)?://)[^\s:]+:[^\s@]+@"),
    re.compile(rb"(?:ghp_|github_pat_)[A-Za-z0-9_]{30,}"),
)
# Only these exact source-level synthetic URLs in these two test files are
# exempted. Build the values at runtime: adjacent literals can be merged by
# formatters, causing the scanner to flag its own implementation.
FIXTURE_URLS = {
    "backend/tests/test_database.py": b"".join(
        (b"postgresql://", b"test_user:fake_password@", b"localhost/test_db")
    ),
    "backend/tests/test_cart_migration_guard.py": b"".join(
        (
            b"postgresql+psycopg://",
            b"test_user:fake_secret@",
            b"{guard.EXPECTED_HOST}/neondb",
        )
    ),
}


class ReleaseError(Exception):
    """Safe publication failure."""


def git(*args: str) -> bytes:
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
    )
    if proc.returncode:
        raise ReleaseError(f"Git command failed: {args[0]}. Review locally.")
    return proc.stdout


def names(*args: str) -> list[str]:
    return [
        item.decode("utf-8", errors="strict")
        for item in git(*args).split(b"\0")
        if item
    ]


def source_path(raw: str) -> bool:
    """Allow reviewed source extensions only, not arbitrary generated files."""
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or "\\" in raw:
        return False
    if raw in ROOT_FILES or raw in {"frontend/.env.example", "backend/alembic/README"}:
        return True
    if len(path.parts) < 2:
        return False
    if any(
        part.startswith(".")
        or part
        in {
            "__pycache__",
            "node_modules",
            "coverage",
            "test-results",
            "playwright-report",
            "dist",
            "build",
            "out",
        }
        for part in path.parts[1:]
    ):
        return False
    if path.parts[:2] == (".github", "workflows"):
        return path.suffix in {".yml", ".yaml"}
    return (
        path.parts[0] in {"backend", "frontend", "docs"}
        and path.suffix in SOURCE_SUFFIXES
    )


def private_path(raw: str) -> bool:
    path = PurePosixPath(raw)
    return (
        any(
            part.startswith(".env")
            and not part.endswith(".example")
            or part in {".venv", "venv", "node_modules", ".next", "__pycache__"}
            for part in path.parts
        )
        or path.parts[:2] in {("data", "raw"), ("data", "reports")}
        or path.suffix.lower() in {".pem", ".key", ".sqlite", ".sqlite3", ".db"}
    )


def scan(path: str, content: bytes) -> bool:
    fixture = FIXTURE_URLS.get(path)
    if fixture:
        content = content.replace(fixture, b"synthetic-url@")
    if PurePosixPath(path).name.startswith(".env") and re.search(
        rb"(?im)^[ \t]*(?:GEMINI_API_KEY|JWT_SECRET_KEY|DATABASE_URL)[ \t]*"
        rb"=[ \t]*[^\s#]+",
        content,
    ):
        return False
    return not any(pattern.search(content) for pattern in SECRET_PATTERNS)


def publish(*, commit: bool, push: bool) -> None:
    if Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve() != ROOT:
        raise ReleaseError("Run this only from the project checkout.")
    if git("branch", "--show-current").strip() != b"main":
        raise ReleaseError("Release requires the main branch.")
    if git("ls-files", "--unmerged"):
        raise ReleaseError("Resolve merge conflicts before release.")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "rebase-merge", "rebase-apply"):
        marker_path = Path(git("rev-parse", "--git-path", marker).decode().strip())
        if (ROOT / marker_path).exists():
            raise ReleaseError("Finish the active Git operation before release.")
    tracked = names("ls-files", "-z")
    if any(private_path(path) for path in tracked):
        raise ReleaseError("Private paths are already tracked. Review Git history.")
    # Confirm that a normal push would be a fast-forward. Never force or pull.
    origin = git("remote", "get-url", "origin").decode().strip()
    if origin not in {
        "https://github.com/Sridhar-R-hub/twiggy-genie.git",
        "git@github.com:Sridhar-R-hub/twiggy-genie.git",
        "https://github.com/Sridhar-R-hub/twiggy-genie",
    }:
        raise ReleaseError("Unexpected origin. Verify the Git remote locally.")
    changed = set(names("diff", "--name-only", "-z", "HEAD", "--"))
    untracked = set(names("ls-files", "--others", "--exclude-standard", "-z"))
    unexpected = sorted(path for path in changed if not source_path(path))
    if unexpected:
        print("Unreviewed tracked changes:", *unexpected, sep="\n")
        raise ReleaseError("Review unrelated changes before staging.")
    files = sorted(changed | {p for p in untracked if source_path(p)})
    if "frontend/package-lock.json" not in set(tracked) | set(files):
        raise ReleaseError("Frontend lockfile is missing; run verification first.")
    for path in files:
        local = ROOT / path
        if private_path(path) or local.is_symlink():
            raise ReleaseError(f"Unsafe release path: {path}")
        if local.exists() and (
            local.stat().st_size > 10_000_000 or not scan(path, local.read_bytes())
        ):
            raise ReleaseError(f"Review possible secret or oversized file: {path}")
    excluded = sorted(untracked - set(files))
    if excluded:
        print("Untracked files intentionally excluded:", *excluded, sep="\n")
    if files:
        git("add", "--", *files)
    staged = names("diff", "--cached", "--name-only", "-z", "--")
    for path in staged:
        if not source_path(path) or private_path(path):
            raise ReleaseError(f"Unexpected staged path: {path}")
    # All currently staged paths have already been checked on disk. Reject
    # symlink/submodule index entries; deleted paths have no staged blob.
    for path in staged:
        for entry in git("ls-files", "--stage", "-z", "--", path).split(b"\0"):
            if entry and not entry.startswith((b"100644 ", b"100755 ")):
                raise ReleaseError(f"Unsupported index entry: {path}")
        if (ROOT / path).exists() and not scan(path, git("show", ":" + path)):
            raise ReleaseError(f"Possible secret in staged content: {path}")
    git("diff", "--cached", "--check")
    print(git("diff", "--cached", "--stat").decode(errors="replace"))
    print(git("status", "--short").decode(errors="replace"))
    print("[PASS] Staged source allowlist and basic secret scan.")
    print("Review git diff --cached locally; automated scans are not exhaustive.")
    if not commit:
        print("No commit or push performed.")
        return
    if staged:
        if input("Type COMMIT-GENIE to commit reviewed source: ") != "COMMIT-GENIE":
            raise ReleaseError("Commit not approved; staged files retained.")
        git(
            "commit",
            "-m",
            "feat: finalize Twiggy Genie agent, evaluation and release workflow",
        )
    else:
        print("No staged changes; existing commit retained.")
    if push:
        if input("Type PUSH-GENIE-MAIN to publish: ") != "PUSH-GENIE-MAIN":
            raise ReleaseError("Push not approved; local commit retained.")
        git("fetch", "origin", "main")
        git("merge-base", "--is-ancestor", "origin/main", "HEAD")
        git("push", "origin", "main")
        git("fetch", "origin", "main")
        if git("rev-parse", "HEAD") != git("rev-parse", "origin/main"):
            raise ReleaseError("Remote differs from local HEAD after push.")
        print("[PASS] main and origin/main match.")
    print(git("log", "-1", "--oneline").decode(errors="replace"))
    print(git("status", "--short").decode(errors="replace"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--push", action="store_true")
    args = parser.parse_args()
    if args.push and not args.commit:
        parser.error("--push requires --commit.")
    try:
        publish(commit=args.commit, push=args.push)
    except (ReleaseError, OSError, UnicodeError, EOFError) as exc:
        if isinstance(exc, ReleaseError):
            print(f"[BLOCKED] {exc}")
        else:
            print(f"[BLOCKED] Release failed: {type(exc).__name__}.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
