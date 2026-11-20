"""Attachment file storage (spec.md §6). Framework-free like its neighbours.

This module owns the FILES on disk; the rows are the model's and the route's
job. What makes uploads safe is not validation — `../../etc/passwd` is a
valid string and a validator would pass it. It is the generated extensionless
stored name, so nothing a user types ever reaches a filesystem path, and the
download route's encoded header and forced download (iteration 20a, sections
2 and 5).
"""

import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import IO

from app.core.config import get_settings

# The human's limits (DECISIONS.md 2026-11-20), in one place. The form model
# and the streaming checks import these rather than restating them.
MAX_FILES_PER_CASE = 10
MAX_FILE_BYTES = 10 * 1024 * 1024
# The Content-Length ceiling the middleware checks before the body is read:
# the per-file cap times the count cap, plus headroom for the multipart
# envelope and the case's other form fields.
UPLOAD_BODY_CEILING = MAX_FILES_PER_CASE * MAX_FILE_BYTES + 1_000_000
# The cumulative byte cap a streamed body may carry. Chunked requests have
# no Content-Length, so the ceiling cannot apply to them; the per-file cap
# alone does not bound ten files, so the total is bounded while streaming.
MAX_STREAMED_FILE_BYTES = MAX_FILES_PER_CASE * MAX_FILE_BYTES


def _upload_dir() -> Path:
    """UPLOAD_DIR, created if missing (the app is the thing that owns it)."""
    directory = Path(get_settings().UPLOAD_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def resolve(stored_name: str) -> Path:
    """A stored name as a path INSIDE UPLOAD_DIR.

    The names are generated, so this check passes today; it is cheap, and
    the day someone passes a user value through it is the day it matters
    (20a, section 3).
    """
    root = _upload_dir().resolve()
    candidate = (root / stored_name).resolve()
    if not candidate.is_relative_to(root):
        # The stored name never reaches the log message: a raw filename in a
        # log is log injection (20a, section 2).
        raise ValueError("stored name resolves outside UPLOAD_DIR")
    return candidate


def store(data: bytes | IO[bytes]) -> str:
    """Write one uploaded file and return its stored name.

    The name is uuid4 hex with NO extension: nothing a user types may reach
    a filesystem path, and two people uploading log.txt cannot collide
    (20a, section 2). The submitted filename is a column, used for display
    and for the download's filename, and nothing else.
    """
    stored_name = uuid.uuid4().hex
    target = resolve(stored_name)
    if isinstance(data, (bytes, bytearray, memoryview)):
        target.write_bytes(bytes(data))
    else:
        with target.open("wb") as out:
            shutil.copyfileobj(data, out)
    return stored_name


def delete(stored_name: str) -> None:
    """Delete one file. A file that is already gone is not an error: the
    database and the disk can disagree after a restore (20a, section 3)."""
    resolve(stored_name).unlink(missing_ok=True)


def delete_case_files(stored_names: Iterable[str]) -> None:
    """Delete every file of a case, one at a time; missing files skipped."""
    for stored_name in stored_names:
        delete(stored_name)
