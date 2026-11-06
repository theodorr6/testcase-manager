"""Form validation for the web layer (spec.md §6).

Pydantic models validate the *parsed* form: step parsing (repeated fields,
dropping blank rows) happens in the route, renumbering in the service, and
existence/active checks for type_id and team_id need the database, so they
stay in the route too.
"""

from pydantic import BaseModel, ValidationError, field_validator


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
            if message.lower() == "required":
                label = {"name": "Name", "type_id": "Type", "team_id": "Team"}.get(field, field)
                message = f"{label} is required."
            else:
                message = message.capitalize()
            errors[field] = message
    return errors
