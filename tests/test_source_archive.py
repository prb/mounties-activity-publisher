"""Tests for the Pulumi Cloud Functions source archive allowlist (issue #88)."""

import ast
import subprocess
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from infrastructure.source_archive import ROOT_FILES, collect_source_files

REPO_ROOT = Path(__file__).resolve().parent.parent


def _seed_minimal_repo(root: Path) -> None:
    """Create the minimal required files for a valid deployment tree."""
    for name in ROOT_FILES:
        (root / name).write_text(f"# {name}\n")
    (root / "src").mkdir()
    (root / "src" / "__init__.py").write_text("")
    (root / "src" / "functions").mkdir()
    (root / "src" / "functions" / "searcher.py").write_text("def searcher_handler(): pass\n")


def test_real_repo_archive_contains_only_allowlisted_files() -> None:
    """The real repo archive includes runtime files and excludes secrets, venvs, tests, git."""
    files = collect_source_files(REPO_ROOT)

    assert set(ROOT_FILES).issubset(files.keys())
    assert "src/functions/searcher.py" in files
    assert "src/functions/publisher.py" in files
    assert list(files.keys()) == sorted(files.keys())

    for rel_path in files:
        assert not rel_path.endswith(".secret")
        assert not rel_path.endswith(".pyc")
        assert "__pycache__" not in rel_path
        assert not rel_path.startswith((".venv/", ".git/", "infrastructure/", "tests/"))
        assert rel_path != "requirements.txt"
        assert rel_path in ROOT_FILES or (rel_path.startswith("src/") and rel_path.endswith(".py"))


def test_excludes_secrets_venvs_git_pycache_and_requirements(tmp_path: Path) -> None:
    """Untracked secrets, venvs, bytecode, and stray requirements.txt are never archived."""
    _seed_minimal_repo(tmp_path)

    # Secrets and local clutter that FileArchive("..") used to upload.
    (tmp_path / "DISCORD_BOT_TOKEN.secret").write_text("super-secret-token")
    (tmp_path / "DISCORD_CHANNEL_ID.secret").write_text("123456789")
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "requirements.txt").write_text("requests==2.0.0\n")
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "mod.py").write_text("")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("")
    (tmp_path / "infrastructure" / "venv").mkdir(parents=True)
    (tmp_path / "infrastructure" / "venv" / "x.py").write_text("")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_foo.py").write_text("")
    (tmp_path / "src" / "__pycache__").mkdir()
    (tmp_path / "src" / "__pycache__" / "mod.cpython-314.pyc").write_bytes(b"pyc")
    (tmp_path / "src" / "__pycache__" / "stray.py").write_text("")
    (tmp_path / "src" / ".hidden").mkdir()
    (tmp_path / "src" / ".hidden" / "secret.py").write_text("")
    (tmp_path / "src" / "notes.secret").write_text("nope")

    files = collect_source_files(tmp_path)

    assert set(files.keys()) == {
        "main.py",
        "pyproject.toml",
        "src/__init__.py",
        "src/functions/searcher.py",
        "uv.lock",
    }


@pytest.mark.parametrize("missing", [*ROOT_FILES, "src"])
def test_missing_required_entry_raises(tmp_path: Path, missing: str) -> None:
    """Missing a required root file or src/ fails fast rather than deploying a broken zip."""
    _seed_minimal_repo(tmp_path)
    target = tmp_path / missing
    if target.is_dir():
        for child in sorted(target.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink()
            else:
                child.rmdir()
        target.rmdir()
    else:
        target.unlink()

    with pytest.raises(FileNotFoundError):
        collect_source_files(tmp_path)


_SAFE_NAME = st.from_regex(r"[a-z][a-z0-9_-]{0,12}", fullmatch=True)
_NON_PY_EXT = st.sampled_from([".secret", ".env", ".txt", ".json", ".pyc", ".md", ".yaml"])


@given(
    root_clutter=st.lists(st.tuples(_SAFE_NAME, _NON_PY_EXT), max_size=5),
    src_non_py=st.lists(st.tuples(_SAFE_NAME, _NON_PY_EXT), max_size=5),
    src_py=st.lists(_SAFE_NAME, max_size=5),
)
def test_allowlist_invariant(
    tmp_path_factory: pytest.TempPathFactory,
    root_clutter: list[tuple[str, str]],
    src_non_py: list[tuple[str, str]],
    src_py: list[str],
) -> None:
    """Only ROOT_FILES and non-hidden *.py files under src/ are ever included."""
    root = tmp_path_factory.mktemp("repo")
    _seed_minimal_repo(root)

    for stem, ext in root_clutter:
        (root / f"{stem}{ext}").write_text("clutter")
    for stem, ext in src_non_py:
        (root / "src" / f"{stem}{ext}").write_text("non-py")
    expected_extra_py: set[str] = set()
    for stem in src_py:
        rel = f"src/{stem}.py"
        (root / rel).write_text("# py\n")
        expected_extra_py.add(rel)

    files = collect_source_files(root)

    expected = {
        "main.py",
        "pyproject.toml",
        "uv.lock",
        "src/__init__.py",
        "src/functions/searcher.py",
        *expected_extra_py,
    }
    assert set(files.keys()) == expected


# Drift guards (issue #92): the allowlist is hand-maintained, so fail CI when the
# repository gains a runtime file it would silently leave out of the deployment.


def _tracked_files(*paths: str) -> list[str]:
    """Return git-tracked files under ``paths``, or skip outside a git checkout."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--", *paths],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.CalledProcessError:
        pytest.skip("not running in a git checkout")
    return result.stdout.split()


def test_archive_includes_every_tracked_src_file() -> None:
    """A tracked non-.py file under src/ (data, template, ...) must not be dropped."""
    files = collect_source_files(REPO_ROOT)

    missing = [
        path
        for path in _tracked_files("src")
        if "__pycache__" not in Path(path).parts and path not in files
    ]

    assert not missing, (
        f"Tracked files under src/ are not in the deployment archive: {missing}. "
        "Extend infrastructure/source_archive.py to include them."
    )


def _local_top_level_imports(source: str) -> set[str]:
    """Top-level names of absolute imports in ``source`` (relative imports skipped)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_archive_includes_local_modules_imported_by_archived_code() -> None:
    """A repository module imported by deployed code must be deployed too."""
    files = collect_source_files(REPO_ROOT)
    archived_roots = {path.split("/")[0].removesuffix(".py") for path in files}

    imported: set[str] = set()
    for rel_path, local_path in files.items():
        if rel_path.endswith(".py"):
            imported |= _local_top_level_imports(local_path.read_text())

    local = {
        name
        for name in imported
        if (REPO_ROOT / f"{name}.py").is_file() or (REPO_ROOT / name).is_dir()
    }
    missing = sorted(local - archived_roots)

    assert not missing, (
        f"Deployed code imports repository modules missing from the archive: {missing}. "
        "Extend infrastructure/source_archive.py to include them."
    )
