"""Test case data access (spec.md §6). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.test_case import TestCase, TestStep
from app.models.user import User


def list_all(db: Session) -> Sequence[TestCase]:
    """Every test case, newest first.

    type, team and author are eager-loaded: the list template reads all three
    per row, so lazy loading would fire three extra queries per row.
    """
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.type),
            selectinload(TestCase.team),
            selectinload(TestCase.author),
        )
        .order_by(TestCase.id.desc())
    )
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
    jira_key: str | None,
    steps: Sequence[tuple[str, str | None]],
    author: User,
) -> TestCase:
    """Insert a test case with its steps and return it.

    Takes plain arguments rather than a form model so services/ stays free of
    anything web-shaped (spec.md §5); the route unpacks the validated form.
    Steps arrive in submitted order and are numbered 1..n here: the unique
    (test_case_id, position) pair needs contiguous positions, and a gap would
    break the display order (spec.md §6).
    """
    case = TestCase(
        name=name,
        prerequisites=prerequisites,
        description=description,
        type_id=type_id,
        team_id=team_id,
        is_automated=is_automated,
        jira_key=jira_key,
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

    Eager loading for the same reason as list_all, plus the steps and the
    last editor the detail footer shows.
    """
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.type),
            selectinload(TestCase.team),
            selectinload(TestCase.author),
            selectinload(TestCase.updated_by),
            selectinload(TestCase.steps),
        )
        .where(TestCase.id == case_id)
    )
    return db.execute(stmt).scalars().one_or_none()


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
    jira_key: str | None,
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
    """
    case.name = name
    case.prerequisites = prerequisites
    case.description = description
    case.type_id = type_id
    case.team_id = team_id
    case.is_automated = is_automated
    case.jira_key = jira_key
    case.steps.clear()
    db.flush()
    case.steps = _numbered_steps(steps)
    case.updated_by_id = editor.id
    db.commit()
    db.refresh(case)
    return case


def delete(db: Session, case: TestCase) -> None:
    """Delete a test case; its steps go with it (spec.md §6)."""
    db.delete(case)
    db.commit()
