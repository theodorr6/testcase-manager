"""Form validation for the web layer (spec.md §6).

Pydantic models validate the *parsed* form: step parsing (repeated fields,
dropping blank rows) happens in the route, renumbering in the service, and
existence/active checks for type_id and team_id need the database, so they
stay in the route too.
"""

import re
import unicodedata

from pydantic import BaseModel, ValidationError, ValidationInfo, field_validator

from app.core.security import validate_password
from app.services.attachments import MAX_FILE_BYTES, MAX_FILES_PER_CASE


class TestCaseForm(BaseModel):
    name: str
    prerequisites: str | None
    description: str | None
    type_id: int
    team_id: int
    # Optional: a case with no folder is Unfiled (spec.md §6). It must
    # belong to team_id — the route checks that against the database.
    folder_id: int | None
    is_automated: bool
    jira_key: str | None
    # Parsed (action, expected_result) pairs in submitted order. The action is
    # stripped and a blank expected result is None: the route converts, the
    # model only validates (spec.md §6: expected_result is nullable).
    steps: list[tuple[str, str | None]]

    @field_validator("name")
    @classmethod
    def _name_required_and_trimmed(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        if len(value) > 200:
            raise ValueError("name must be 200 characters or fewer")
        return value

    @field_validator("prerequisites", "description")
    @classmethod
    def _empty_becomes_none(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        return value

    @field_validator("jira_key")
    @classmethod
    def _jira_key_trimmed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if len(value) > 40:
            raise ValueError("jira key must be 40 characters or fewer")
        return value

    # mode="before": with an int annotation, core validation rejects None
    # before an after-validator could turn it into a friendly message.
    @field_validator("type_id", "team_id", mode="before")
    @classmethod
    def _select_required(cls, value: int | None) -> int | None:
        if value is None:
            raise ValueError("required")
        return value

    @field_validator("steps")
    @classmethod
    def _at_least_one_action(
        cls, steps: list[tuple[str, str | None]]
    ) -> list[tuple[str, str | None]]:
        if not any(action.strip() for action, _ in steps):
            raise ValueError("at least one step with an action is required")
        return steps


def _managed_list_name(value: str) -> str:
    # "required" is field_errors()'s trigger for the friendly "Name is
    # required." line, the same convention TestCaseForm uses.
    value = value.strip()
    if not value:
        raise ValueError("required")
    if len(value) > 80:
        raise ValueError("name must be 80 characters or fewer")
    return value


# Mirrors the model validator so a hand-built post becomes a field message
# rather than a model ValueError at flush time (iteration 8b, test 5).
_USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,49}")


def _user_username(value: str) -> str:
    value = value.strip().lower()
    if not value:
        raise ValueError("required")
    if not _USERNAME_RE.fullmatch(value):
        raise ValueError(
            "username must be 3 to 50 characters of lowercase letters, digits, dot, "
            "underscore or hyphen, starting with a letter or digit"
        )
    return value


class UserForm(BaseModel):
    """The per-row update form on /admin/users (iteration 8b, spec.md §6)."""

    username: str
    is_admin: bool

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return _user_username(value)


class UserCreateForm(UserForm):
    """The create form on /admin/users: the update fields plus a password.

    Typed passwords are never handed back to the template, so a 400 re-render
    echoes the username and full name only (spec.md §8).
    """

    password: str
    password_confirm: str

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        if not value:
            raise ValueError("required")
        # The rule itself lives in core.security: the forms add the empty
        # check, the message and the field it lands on come from there.
        validate_password(value)
        return value

    @field_validator("password_confirm")
    @classmethod
    def _confirm(cls, value: str, info: ValidationInfo) -> str:
        if not value:
            raise ValueError("required")
        if value != info.data.get("password"):
            raise ValueError("passwords do not match")
        return value


class PasswordForm(BaseModel):
    """The per-row set-password form on /admin/users (iteration 8b, spec.md §8)."""

    password: str
    password_confirm: str

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        if not value:
            raise ValueError("required")
        validate_password(value)
        return value

    @field_validator("password_confirm")
    @classmethod
    def _confirm(cls, value: str, info: ValidationInfo) -> str:
        if not value:
            raise ValueError("required")
        if value != info.data.get("password"):
            raise ValueError("passwords do not match")
        return value


class TeamForm(BaseModel):
    """The add/rename forms on /admin/teams (iteration 8a, spec.md §6)."""

    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _managed_list_name(value)


class TestCaseTypeForm(BaseModel):
    """The add/rename forms on /admin/types (iteration 8a, spec.md §6)."""

    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _managed_list_name(value)


def _sanitize_filename(value: str) -> str:
    """What a submitted filename is stored as, for display and download.

    Strips control characters (Cc) and format characters (Cf): Cf includes
    the Unicode bidirectional overrides U+202A–U+202E and U+2066–U+2069, and
    those are the one filename problem output encoding does not solve —
    `invoice<U+202E>gnp.exe` renders to a reader as `invoiceexe.png`, and our
    downloads carry the original name (20a, section 2). A newline in one is
    log injection if it ever reaches a log.

    Then caps at 255 characters: a 4000-character name is valid input, and
    it would bloat both the row and every Content-Disposition header built
    from it. The column is str(255) (spec.md §6).
    """
    stripped = "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")
    return stripped[:255]


class _AttachmentFile(BaseModel):
    """One uploaded file, from (filename, size) metadata — see the class
    docstring on AttachmentUploadForm for why this is not an UploadFile."""

    filename: str
    size: int

    @field_validator("filename")
    @classmethod
    def _filename(cls, value: str) -> str:
        return _sanitize_filename(value)

    @field_validator("size")
    @classmethod
    def _size(cls, value: int) -> int:
        # A named file of zero bytes is a mistake worth reporting, not
        # storing (20a, section 4).
        # Ready-to-show, starting uppercase: field_errors() passes such
        # messages through untouched, whereas a lowercase one would be
        # capitalised and "MB" would come back as "mb".
        if value <= 0:
            raise ValueError("Each attachment must be a non-empty file.")
        if value > MAX_FILE_BYTES:
            raise ValueError(
                f"Each attachment must be {MAX_FILE_BYTES // (1024 * 1024)} MB or smaller."
            )
        return value


class AttachmentUploadForm(BaseModel):
    """The files that ride along with the test case create POST (20a, §4).

    Built from (filename, size) pairs, NOT from UploadFile objects: this
    module stays framework-free like services/ (spec.md §10), and a Pydantic
    model that imports FastAPI is the beginning of that rule eroding.

    This model exists for consistency and legible errors — it is NOT what
    makes uploads safe. `../../etc/passwd` is a valid string and a validator
    would pass it. What makes uploads safe is the generated extensionless
    stored name, the percent-encoded header and the forced download (20a,
    sections 2 and 5).

    Two rules stay out of the model on purpose, because the next reader will
    reasonably ask:
    - The Content-Length ceiling runs in middleware, BEFORE the body is
      read; a model only sees data that has already been read, so a
      validator here would be a check that runs too late to matter.
    - Empty-filename parts are skipped before the model sees anything: that
      is the browser's way of saying "no file chosen" for an untouched file
      input, not input to reject.
    """

    files: list[_AttachmentFile]

    @field_validator("files")
    @classmethod
    def _at_most_the_count_cap(cls, files: list[_AttachmentFile]) -> list[_AttachmentFile]:
        if len(files) > MAX_FILES_PER_CASE:
            raise ValueError(f"At most {MAX_FILES_PER_CASE} attachments per test case.")
        return files


class FolderForm(BaseModel):
    """The add/rename forms on /folders (iteration 11a, spec.md §6).

    120 characters: folders.name is str(120), not the 80 of teams and types.
    """

    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("required")
        if len(value) > 120:
            raise ValueError("name must be 120 characters or fewer")
        return value


def field_errors(validation_error: ValidationError) -> dict[str, str]:
    """A ValidationError as {field name: first message}, for the template.

    One message per field is enough for a form: the user fixes what they see.
    """
    errors: dict[str, str] = {}
    for error in validation_error.errors():
        field = next((loc for loc in error["loc"] if isinstance(loc, str)), "form")
        message = error["msg"].removeprefix("Value error, ")
        if field not in errors:
            # "required" renders as "<Label> is required."; every other
            # message is shown as written, capitalising only if it does not
            # already start with a capital (shared validators such as the
            # password rule return ready-to-show sentences).
            if message.lower() == "required":
                label = {
                    "name": "Name",
                    "type_id": "Type",
                    "team_id": "Team",
                    "folder_id": "Folder",
                    "username": "Username",
                    "password": "Password",
                    "password_confirm": "Password confirmation",
                }.get(field, field)
                message = f"{label} is required."
            else:
                message = message if message[0].isupper() else message.capitalize()
            errors[field] = message
    return errors
