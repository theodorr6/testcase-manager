"""Form validation for the web layer (spec.md §6).

Pydantic models validate the *parsed* form: step parsing (repeated fields,
dropping blank rows) happens in the route, renumbering in the service, and
existence/active checks for type_id and team_id need the database, so they
stay in the route too.
"""

import re

from pydantic import BaseModel, ValidationError, ValidationInfo, field_validator

from app.core.security import validate_password


class TestCaseForm(BaseModel):
    name: str
    prerequisites: str | None
    description: str | None
    type_id: int
    team_id: int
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


def _user_full_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("required")
    if len(value) > 120:
        raise ValueError("full name must be 120 characters or fewer")
    return value


class UserForm(BaseModel):
    """The per-row update form on /admin/users (iteration 8b, spec.md §6)."""

    username: str
    full_name: str
    is_admin: bool

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return _user_username(value)

    @field_validator("full_name")
    @classmethod
    def _full_name(cls, value: str) -> str:
        return _user_full_name(value)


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
    sort_order: int

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _managed_list_name(value)

    @field_validator("sort_order", mode="before")
    @classmethod
    def _sort_order(cls, value: object) -> int:
        # A blank sort order is legitimate ("no preference"), and a hand-built
        # request may send anything: both must land on the field as a message,
        # never in int() with a 500.
        if value is None or str(value).strip() == "":
            return 0
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError("sort order must be a whole number") from None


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
                    "username": "Username",
                    "full_name": "Full name",
                    "password": "Password",
                    "password_confirm": "Password confirmation",
                }.get(field, field)
                message = f"{label} is required."
            else:
                message = message if message[0].isupper() else message.capitalize()
            errors[field] = message
    return errors
