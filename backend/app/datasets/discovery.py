"""Locate original dataset assets without altering their identifiers or contents."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

REQUIRED_FILES = (
    "README.md",
    "restaurants.json",
    "restaurants.csv",
    "dishes.json",
    "dishes.csv",
    "intents.json",
)


class DatasetDiscoveryError(ValueError):
    """Dataset inputs are absent or cannot be selected unambiguously."""


@dataclass(frozen=True)
class DatasetFiles:
    """Resolved source-file locations for one dataset bundle."""

    directory: Path
    files: dict[str, Path]


def _dataset_files(directory: Path) -> dict[str, Path]:
    return {
        name: directory / name
        for name in REQUIRED_FILES
        if (directory / name).is_file()
    }


def discover_dataset(
    dataset_dir: str | Path | None = None,
    *,
    project_root: str | Path | None = None,
) -> DatasetFiles:
    """Find one complete dataset recursively beneath project ``data/raw``.

    An explicit directory bypasses recursive search, but is still required to
    contain every named input file. Default discovery is independent of cwd.
    """
    if dataset_dir is not None:
        directory = Path(dataset_dir).expanduser().resolve()
        found = _dataset_files(directory)
        missing = [name for name in REQUIRED_FILES if name not in found]
        if missing:
            raise DatasetDiscoveryError(
                f"Dataset directory {directory} is missing required file(s): "
                f"{', '.join(missing)}"
            )
        return DatasetFiles(directory=directory, files=found)

    root = (
        Path(project_root).expanduser().resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[3]
    )
    raw_root = root / "data" / "raw"
    if not raw_root.is_dir():
        raise DatasetDiscoveryError(
            f"Raw dataset directory does not exist: {raw_root}. Obtain and extract "
            "the official dataset under data/raw, or pass --dataset-dir."
        )

    complete: list[Path] = []
    partials: list[tuple[int, Path, list[str]]] = []
    for candidate in sorted(path for path in raw_root.rglob("*") if path.is_dir()):
        found = _dataset_files(candidate)
        if len(found) == len(REQUIRED_FILES):
            complete.append(candidate.resolve())
        elif found:
            missing = [name for name in REQUIRED_FILES if name not in found]
            partials.append((len(found), candidate.resolve(), missing))

    complete = sorted(set(complete))
    if len(complete) > 1:
        paths = "; ".join(str(path) for path in complete)
        raise DatasetDiscoveryError(
            f"Multiple complete dataset directories found under {raw_root}: {paths}. "
            "Select one with --dataset-dir."
        )
    if not complete:
        if partials:
            best_count = max(count for count, _, _ in partials)
            best = [
                (path, missing)
                for count, path, missing in partials
                if count == best_count
            ]
            descriptions = "; ".join(
                f"{path} (missing: {', '.join(missing)})" for path, missing in best
            )
            raise DatasetDiscoveryError(
                f"No complete dataset found under {raw_root}. Closest location(s): "
                f"{descriptions}."
            )
        raise DatasetDiscoveryError(
            f"No dataset files found under {raw_root}. Obtain and extract the official "
            "dataset, or pass --dataset-dir."
        )

    directory = complete[0]
    return DatasetFiles(directory=directory, files=_dataset_files(directory))


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Return a deterministic SHA-256 digest while reading in bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()
