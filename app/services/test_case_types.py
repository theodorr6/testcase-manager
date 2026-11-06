"""Test case type data access (spec.md §6). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.test_case_type import TestCaseType


class DuplicateTypeNameError(ValueError):
    """A test case type with this name already exists (case-insensitive)."""


def list_all(db: Session) -> Sequence[TestCaseType]:
    """Every type, active first, then by name (iteration 8a, section 1)."""
    stmt = select(TestCaseType).order_by(
        TestCaseType.is_active.desc(), func.lower(TestCaseType.name)
    )
    return db.execute(stmt).scalars().all()


def get(db: Session, type_id: int) -> TestCaseType | None:
    return db.get(TestCaseType, type_id)


def _existing_name(db: Session, name: str, exclude_id: int | None = None) -> TestCaseType | None:
    """The row whose name matches case-insensitively, or None.

    The database's unique constraint is case-sensitive and would not catch
    "Smoke" vs "smoke"; the check belongs here so the route gets a domain
    error it can turn into a field message, never an IntegrityError.
    """
    stmt = select(TestCaseType).where(func.lower(TestCaseType.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(TestCaseType.id != exclude_id)
    return db.execute(stmt).scalars().first()


def create(db: Session, *, name: str, sort_order: int) -> TestCaseType:
    name = name.strip()
    if existing := _existing_name(db, name):
        raise DuplicateTypeNameError(existing.name)
    test_type = TestCaseType(name=name, sort_order=sort_order)
    db.add(test_type)
    db.commit()
    db.refresh(test_type)
    return test_type


def update(db: Session, test_type: TestCaseType, *, name: str, sort_order: int) -> TestCaseType:
    """Rename and re-order in one save: the row's form carries both fields."""
    name = name.strip()
    if existing := _existing_name(db, name, exclude_id=test_type.id):
        raise DuplicateTypeNameError(existing.name)
    test_type.name = name
    test_type.sort_order = sort_order
    db.commit()
    db.refresh(test_type)
    return test_type


def set_active(db: Session, test_type: TestCaseType, *, is_active: bool) -> TestCaseType:
    """Deactivate rather than delete: cases keep their reference (spec.md §6)."""
    test_type.is_active = is_active
    db.commit()
    db.refresh(test_type)
    return test_type
