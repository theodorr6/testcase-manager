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
        steps=[
            TestStep(position=position, action=action, expected_result=expected_result)
            for position, (action, expected_result) in enumerate(steps, start=1)
        ],
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case
