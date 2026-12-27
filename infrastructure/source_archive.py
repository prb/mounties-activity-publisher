"""Build an explicit allowlist of source files for Cloud Functions deployment.

Pulumi's ``FileArchive`` does not honor ``.gitignore`` or ``.gcloudignore``, so
archiving the repository root directly uploads local secrets (``*.secret``),
virtual environments (``.venv``, ``infrastructure/venv``), ``.git``, and tests.
Listing only the files required by the Cloud Functions runtime and Python ``uv``
buildpack prevents secret leakage and keeps the deployment archive small.
"""

from __future__ import annotations

from pathlib import Path

# Root-level files needed by the Cloud Functions runtime and Python uv buildpack.
ROOT_FILES: tuple[str, ...] = (
    "main.py",
    "pyproject.toml",
    "uv.lock",
)

SOURCE_DIR = "src"


def collect_source_files(repo_root: Path | str) -> dict[str, Path]:
    """Return ``{archive_posix_path: local_path}`` for Cloud Functions deployment.

    Includes only :data:`ROOT_FILES` and ``*.py`` files under ``src/`` (excluding
    ``__pycache__`` and hidden path segments). Entries are returned in sorted
    order for deterministic archive hashing.

    Raises:
        FileNotFoundError: If a required root file or ``src/`` directory is missing.
    """
    root = Path(repo_root).resolve()
    files: dict[str, Path] = {}

    for name in ROOT_FILES:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"Required deployment file not found: {path}")
        files[name] = path

    src_dir = root / SOURCE_DIR
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Required source directory not found: {src_dir}")

    for path in sorted(src_dir.rglob("*.py")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part == "__pycache__" or part.startswith(".") for part in rel.parts):
            continue
        files[rel.as_posix()] = path

    return dict(sorted(files.items()))
