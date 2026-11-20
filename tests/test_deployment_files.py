"""Deployment artifacts (iteration 9b).

The image build, the compose run and the backup itself are not unit-testable
here; these tests pin the file properties a silent edit would break: a
deleted .dockerignore line, a backup "simplified" to cp, an entrypoint that
loses its shebang, its executable bit or its migrate-before-serve ordering.
"""

import os
import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _read(relative: str) -> str:
    path = REPO_ROOT / relative
    assert path.is_file(), f"missing deployment file: {relative}"
    return path.read_text(encoding="utf-8")


def _command_lines(text: str) -> str:
    """Everything that the shell would execute: non-blank, non-comment lines."""
    return "\n".join(
        line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")
    )


def test_entrypoint_exists_and_is_executable() -> None:
    text = _read("docker-entrypoint.sh")
    assert text.startswith("#!"), "the entrypoint must start with a shebang"
    # On Windows the filesystem cannot represent the executable bit; the
    # Dockerfile's chmod +x is the guarantee that matters inside the image.
    if os.name != "nt":
        mode = (REPO_ROOT / "docker-entrypoint.sh").stat().st_mode
        assert mode & 0o111, "docker-entrypoint.sh is not executable"


def test_entrypoint_migrates_before_serving_and_fails_hard() -> None:
    text = _read("docker-entrypoint.sh")
    commands = _command_lines(text)
    assert "alembic upgrade head" in commands
    # A failed migration must exit non-zero before the server starts:
    # `set -e` followed by exec'ing the server, not the other way round.
    assert re.search(r"^set -e", commands, re.M)
    assert re.search(r"^exec ", commands, re.M)
    assert commands.index("alembic upgrade head") < commands.index("exec ")


def test_dockerignore_excludes_env_and_databases() -> None:
    lines = {
        line.strip()
        for line in _read(".dockerignore").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert ".env" in lines, "the .env file must never enter the build context"
    assert any(line.startswith("*.db") for line in lines), (
        "*.db (and its -wal/-shm/-journal companions) must never enter the build context"
    )


def test_pyproject_declares_requires_python() -> None:
    data = tomllib.loads(_read("pyproject.toml"))
    assert data["project"]["requires-python"], "pyproject must declare requires-python"


def test_uv_lock_is_committed() -> None:
    # The lockfile pins the transitive tree; without it a rebuild re-resolves.
    assert (REPO_ROOT / "uv.lock").is_file(), "uv.lock is missing — the point of iteration 12"


def test_requirements_files_are_gone() -> None:
    # A stale requirements file is a second source of truth for dependencies.
    assert not (REPO_ROOT / "requirements.txt").exists()
    assert not (REPO_ROOT / "requirements-dev.txt").exists()


def test_backup_script_uses_sqlite_backup_not_cp() -> None:
    commands = _command_lines(_read("scripts/backup.sh"))
    # .backup takes a consistent snapshot of a live WAL-mode database;
    # a cp of the file may capture a mid-write state that will not restore.
    assert ".backup" in commands
    # 20a: a cp of the flat /data/uploads directory is legitimate — files on
    # disk have no mid-write state. The rule that stays is that no cp ever
    # touches the database file or its snapshots.
    for line in commands.splitlines():
        if re.search(r"\bcp\b", line):
            assert "DB_FILE" not in line and "tcm-backup" not in line
