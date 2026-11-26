"""Test case data access (spec.md §6). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.attachment import Attachment
from app.models.test_case import TestCase, TestStep
from app.models.user import User
from app.services import attachments as attachments_service


def search(
    db: Session,
    *,
    q: str | None = None,
    type_id: int | None = None,
    team_id: int | None = None,
    folder_id: int | None = None,
    unfiled: bool = False,
    automated: bool | None = None,
) -> Sequence[TestCase]:
    """Test cases matching the given filters, newest first (spec.md §7).

    No arguments means everything: the unfiltered list is just search(db). An
    absent filter is left out of the query entirely rather than expressed as a
    tautology. type, team, author and owner are eager-loaded for the same
    reason as the old list_all: the list template reads all four per row, and
    a relationship the template reads per row is one query per row unless it
    is loaded up front.

    `q` matches name or description case-insensitively. Both sides are
    lowercased explicitly — SQLite's LIKE is case-insensitive for ASCII today,
    but that is an accident the code must not depend on — and the term's
    LIKE wildcards are escaped, so a search for "100%" finds a literal
    percent sign, not every name.
    """
    stmt = select(TestCase).options(
        selectinload(TestCase.type),
        selectinload(TestCase.team),
        selectinload(TestCase.owner),
        selectinload(TestCase.author),
    )
    conditions = []
    term = (q or "").strip()
    if term:
        escaped = term.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        conditions.append(
            or_(
                func.lower(TestCase.name).like(like, escape="\\"),
                func.lower(TestCase.description).like(like, escape="\\"),
            )
        )
    if type_id is not None:
        conditions.append(TestCase.type_id == type_id)
    if team_id is not None:
        conditions.append(TestCase.team_id == team_id)
    if folder_id is not None:
        conditions.append(TestCase.folder_id == folder_id)
    if unfiled:
        # A nullable id where None means "no filter" cannot also mean
        # "filter for null", so the unfiled selection is its own flag (11b, section 5).
        conditions.append(TestCase.folder_id.is_(None))
    if automated is not None:
        conditions.append(TestCase.is_automated.is_(automated))
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = stmt.order_by(TestCase.id.desc())
    return db.execute(stmt).scalars().all()


def create(
    db: Session,
    *,
    name: str,
    prerequisites: str | None,
    description: str | None,
    type_id: int,
    team_id: int,
    is_automated: bool,
    folder_id: int | None,
    steps: Sequence[tuple[str, str | None]],
    author: User,
    external_id: str | None = None,
) -> TestCase:
    """Insert a test case with its steps and return it.

    Takes plain arguments rather than a form model so services/ stays free of
    anything web-shaped (spec.md §5); the route unpacks the validated form.
    folder_id is optional: a case with no folder is Unfiled (spec.md §6),
    and it must belong to team_id — the route checks that. external_id is the
    automation test's own identifier (spec.md §6): the web UI never sets it,
    the API route does, and it is the key the upsert turns on.
    Steps arrive in submitted order and are numbered 1..n here: the unique
    (test_case_id, position) pair needs contiguous positions, and a gap would
    break the display order (spec.md §6).

    owner_id is not an argument: a new case is owned by whoever created it
    (spec.md §6), and update never touches it either — reassigning is 25e's
    job, in place, from the list.
    """
    case = TestCase(
        name=name,
        prerequisites=prerequisites,
        description=description,
        type_id=type_id,
        team_id=team_id,
        is_automated=is_automated,
        folder_id=folder_id,
        external_id=external_id,
        owner_id=author.id,
        author_id=author.id,
        updated_by_id=author.id,
        steps=_numbered_steps(steps),
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def _numbered_steps(steps: Sequence[tuple[str, str | None]]) -> list[TestStep]:
    """Submitted-order rows as TestSteps numbered 1..n (spec.md §6)."""
    return [
        TestStep(position=position, action=action, expected_result=expected_result)
        for position, (action, expected_result) in enumerate(steps, start=1)
    ]


def get(db: Session, case_id: int) -> TestCase | None:
    """A test case by id, with everything the detail and edit pages read.

    Eager loading for the same reason as search, plus the steps and the
    owner and last editor the detail footer shows.
    """
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.type),
            selectinload(TestCase.team),
            selectinload(TestCase.owner),
            selectinload(TestCase.author),
            selectinload(TestCase.updated_by),
            selectinload(TestCase.steps),
            selectinload(TestCase.folder),
            # The detail page's Files section reads the uploader per row.
            selectinload(TestCase.attachments).selectinload(Attachment.uploaded_by),
        )
        .where(TestCase.id == case_id)
    )
    return db.execute(stmt).scalars().one_or_none()


def _set_team(case: TestCase, team_id: int) -> bool:
    """Set the case's team, and clear its folder when the team moved.

    A folder belongs to one team, so a changed team means the old folder is
    wrong. Clear it rather than match by name: simpler, and the user sees
    what they are getting (11a, section 5; DECISIONS.md 2026-11-07 settled
    the name-match question against). The dialog's update and the inline
    update_cell both call this (25f, section 2), so the two edit paths
    cannot disagree, and the clearing has exactly one home.

    The comparison is against the team the case STILL HAS: the caller must
    not assign case.team_id first, or the condition is dead and the folder
    survives the change. Returns whether the team moved, so a caller can say
    so to the user (25f's flash)."""
    if team_id == case.team_id:
        return False
    case.folder_id = None
    case.team_id = team_id
    return True


def update(
    db: Session,
    case: TestCase,
    *,
    name: str,
    prerequisites: str | None,
    description: str | None,
    type_id: int,
    team_id: int,
    is_automated: bool,
    folder_id: int | None,
    steps: Sequence[tuple[str, str | None]],
    editor: User,
) -> TestCase:
    """Overwrite a case's fields and its whole step list, and record the editor.

    Steps are deleted and recreated rather than diffed: they have no identity
    anyone refers to, and the unique (test_case_id, position) pair makes
    in-place reordering collide with itself. The delete is flushed before the
    new rows are assigned: a plain reassignment leaves the flush ordering to
    chance, and an INSERT can land before the old row's DELETE and break the
    unique constraint. updated_at is the model's onupdate, so it is never set
    here.

    owner_id is deliberately absent: editing a case does not reassign it,
    and an update that quietly re-owns on save is the kind of thing nobody
    notices until the wrong person is chased about a failing test (25c).
    """
    case.name = name
    case.prerequisites = prerequisites
    case.description = description
    case.type_id = type_id
    case.is_automated = is_automated
    # The shared team rule (25f, section 2). When the team moved, the posted
    # folder is wrong whatever team it belongs to — _set_team cleared the
    # case's — so it must not be put back; only a same-team save keeps the
    # posted folder.
    if not _set_team(case, team_id):
        case.folder_id = folder_id
    case.steps.clear()
    db.flush()
    case.steps = _numbered_steps(steps)
    case.updated_by_id = editor.id
    db.commit()
    db.refresh(case)
    return case


def update_cell(
    db: Session,
    case: TestCase,
    *,
    field: str,
    value: object,
    editor: User,
) -> TestCase:
    """Set ONE field of a case and record the editor (25e, section 4).

    An inline change is an edit: updated_by and updated_at move exactly as a
    dialog save's do — a case that silently keeps a stale "last edited by" is
    worse than one that is not editable here at all. The commit/refresh is the
    same single write the dialog's update uses, so the route adds no write of
    its own.

    field is an explicit table, one entry per inline-editable field
    (spec.md §6): never an attribute name looked up from the URL, which would
    make every model column writable from a URL — author_id and created_at
    included. The route's allowlist decides whether the route
    exists; this guard keeps the service honest if a second caller appears.
    """
    if field == "type_id":
        case.type_id = value
    elif field == "is_automated":
        case.is_automated = value
    elif field == "owner_id":
        case.owner_id = value
    elif field == "team_id":
        # The team's consequences ride the shared rule (25f, section 2):
        # a moved team clears the folder, as the dialog's update does.
        _set_team(case, value)
    else:
        raise ValueError(f"{field} is not an inline-editable field")
    # updated_at is the model's onupdate, as in update().
    case.updated_by_id = editor.id
    db.commit()
    db.refresh(case)
    return case


def delete(db: Session, case: TestCase) -> None:
    """Delete a test case; its steps and its attachment rows go with it
    (spec.md §6), and its files leave the disk afterwards.

    Commit the database change FIRST, then unlink — the other order reads as
    the tidier one. Unlink first and a failed commit leaves rows pointing at
    files that no longer exist, permanently; a leftover file on disk is
    cheap to find and delete, a missing one is not recoverable (20a, §3).
    """
    stored_names = [attachment.stored_name for attachment in case.attachments]
    db.delete(case)
    db.commit()
    attachments_service.delete_case_files(stored_names)
