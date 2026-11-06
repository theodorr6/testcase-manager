"""Team data access (spec.md §6). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.team import Team


class DuplicateTeamNameError(ValueError):
    """A team with this name already exists (case-insensitive)."""


def list_all(db: Session) -> Sequence[Team]:
    """Every team, active first, then by name (iteration 8a, section 1)."""
    stmt = select(Team).order_by(Team.is_active.desc(), func.lower(Team.name))
    return db.execute(stmt).scalars().all()


def get(db: Session, team_id: int) -> Team | None:
    return db.get(Team, team_id)


def _existing_name(db: Session, name: str, exclude_id: int | None = None) -> Team | None:
    """The row whose name matches case-insensitively, or None.

    The database's unique constraint is case-sensitive and would not catch
    "Payments" vs "payments"; the check belongs here so the route gets a
    domain error it can turn into a field message, never an IntegrityError.
    """
    stmt = select(Team).where(func.lower(Team.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Team.id != exclude_id)
    return db.execute(stmt).scalars().first()


def create(db: Session, *, name: str) -> Team:
    name = name.strip()
    if existing := _existing_name(db, name):
        raise DuplicateTeamNameError(existing.name)
    team = Team(name=name)
    db.add(team)
    db.commit()
    db.refresh(team)
    return team


def rename(db: Session, team: Team, *, name: str) -> Team:
    name = name.strip()
    if existing := _existing_name(db, name, exclude_id=team.id):
        raise DuplicateTeamNameError(existing.name)
    team.name = name
    db.commit()
    db.refresh(team)
    return team


def set_active(db: Session, team: Team, *, is_active: bool) -> Team:
    """Deactivate rather than delete: cases keep their reference (spec.md §6)."""
    team.is_active = is_active
    db.commit()
    db.refresh(team)
    return team
