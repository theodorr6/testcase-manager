"""The JSON API's request and response models (spec.md §7, 21b).

The request names things by NAME, not id (21b §4): a caller deriving a case
from an automation test file knows names; it does not know this
application's primary keys, and making it call three endpoints to translate
them is a worse API.
"""

from pydantic import BaseModel, Field, field_validator


class StepIn(BaseModel):
    action: str
    expected_result: str | None = None

    @field_validator("action")
    @classmethod
    def _action(cls, value: str) -> str:
        # The web form drops blank-action rows; a machine caller gets a
        # 422 instead — silently dropping a step an agent intended is worse.
        value = value.strip()
        if not value:
            raise ValueError("action is required")
        return value

    @field_validator("expected_result")
    @classmethod
    def _expected_result(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class TestCaseIn(BaseModel):
    external_id: str | None = None
    name: str
    team: str
    folder: str | None = None
    type: str
    is_automated: bool = False
    jira_key: str | None = None
    prerequisites: str | None = None
    description: str | None = None
    # At least one: a stepless case cannot be created through the web UI, so
    # it is not creatable through the API either (the web form's rule, 5a).
    steps: list[StepIn] = Field(min_length=1)

    @field_validator("external_id")
    @classmethod
    def _external_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        # The column is str(200) (spec.md §6): bound it here, not at flush
        # time as an IntegrityError.
        if len(value) > 200:
            raise ValueError("external_id must be 200 characters or fewer")
        return value

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        if len(value) > 200:
            raise ValueError("name must be 200 characters or fewer")
        return value

    @field_validator("folder")
    @classmethod
    def _folder(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("jira_key")
    @classmethod
    def _jira_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if len(value) > 40:
            raise ValueError("jira_key must be 40 characters or fewer")
        return value

    @field_validator("prerequisites", "description")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value or None


class NamedRef(BaseModel):
    """A team, type or folder as listed: id for reference, name for display."""

    id: int
    name: str


class MeOut(BaseModel):
    """GET /api/me: the token's user and the label it was minted with."""

    username: str
    label: str | None


class StepOut(BaseModel):
    position: int
    action: str
    expected_result: str | None


class AttachmentOut(BaseModel):
    id: int
    filename: str
    size_bytes: int


class TestCaseOut(BaseModel):
    """One case as JSON: the names, not the ids (21b §5).

    It is what a client uses to verify what the API stored, and what a
    human uses to see the same.
    """

    id: int
    display_id: str
    external_id: str | None
    name: str
    prerequisites: str | None
    description: str | None
    type: str
    team: str
    folder: str | None
    is_automated: bool
    jira_key: str | None
    steps: list[StepOut]
    attachments: list[AttachmentOut]


class TestCaseWriteOut(BaseModel):
    """POST /api/test-cases: the case that was created or updated."""

    id: int
    display_id: str
    url: str
    created: bool


class AttachmentWriteOut(BaseModel):
    id: int
    filename: str
    size_bytes: int
