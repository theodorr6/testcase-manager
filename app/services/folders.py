"""Folder data access (spec.md §6). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase


class DuplicateFolderNameError(ValueError):
    """A folder with this name already exists in the team (case-insensitive)."""


class InvalidTeamError(ValueError):
    """The team a folder is being created for does not exist or is inactive."""


def list_for_team(db: Session, team_id: int) -> Sequence[Folder]:
    """The team's folders, by name (spec.md §6)."""
    stmt = select(Folder).where(Folder.team_id == team_id).order_by(func.lower(Folder.name))
    return db.execute(stmt).scalars().all()


def get(db: Session, folder_id: int) -> Folder | None:
    return db.get(Folder, folder_id)


def _existing_name(
    db: Session, team_id: int, name: str, exclude_id: int | None = None
) -> Folder | None:
    """The team's row whose name matches case-insensitively, or None.

    The database's unique (team_id, name) constraint is case-sensitive and
    would not catch "Login flow" vs "login flow"; the check belongs here so
    the route gets a domain error it can turn into a field message, never an
    IntegrityError (same rule and reasoning as teams and types, 8a). Two
    teams may both have "Login flow"; one team may not have two.
    """
    stmt = select(Folder).where(Folder.team_id == team_id, func.lower(Folder.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Folder.id != exclude_id)
    return db.execute(stmt).scalars().first()


def create(db: Session, *, team_id: int, name: str) -> Folder:
    team = db.get(Team, team_id)
    if team is None or not team.is_active:
        # Not a silently orphaned folder: a folder for a team that does not
        # exist or has been deactivated is an error (spec.md §6, 11a §2).
        raise InvalidTeamError("Choose an active team.")
    name = name.strip()
    if existing := _existing_name(db, team_id, name):
        raise DuplicateFolderNameError(existing.name)
    folder = Folder(team_id=team_id, name=name)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return folder


def rename(db: Session, folder: Folder, *, name: str) -> Folder:
    name = name.strip()
    if existing := _existing_name(db, folder.team_id, name, exclude_id=folder.id):
        raise DuplicateFolderNameError(existing.name)
    folder.name = name
    db.commit()
    db.refresh(folder)
    return folder


def delete(db: Session, folder: Folder) -> int:
    """Delete a folder, returning how many cases it unfied.

    The cases survive: ON DELETE SET NULL on TestCase.folder_id nulls their
    folder_id when the folder goes (spec.md §6). Cascading deletes here
    would be the exact opposite of what should happen.
    """
    unfiled = count_cases(db, folder.id)
    db.delete(folder)
    db.commit()
    return unfiled


def count_cases(db: Session, folder_id: int) -> int:
    """How many test cases sit in the folder: the number that tells someone
    whether deleting it is safe (11a §4)."""
    count = db.scalar(
        select(func.count()).select_from(TestCase).where(TestCase.folder_id == folder_id)
    )
    return int(count or 0)


def sidebar_teams(db: Session) -> list[dict[str, object]]:
    """The list page's sidebar: each team with its case count, its folders
    with their counts, and its unfiled count (11b, section 1).

    The counts come from ONE grouped query, and the tree is assembled in
    Python. The obvious implementation — count per team, count per folder —
    issues a query per folder, and this runs on every page load (section 2).
    An inactive team appears only while it still holds cases: it is not a
    place to file new work, but its existing cases must stay reachable.
    """
    counts: dict[int, dict[int | None, int]] = {}
    for team_id, folder_id, total in db.execute(
        select(TestCase.team_id, TestCase.folder_id, func.count()).group_by(
            TestCase.team_id, TestCase.folder_id
        )
    ).all():
        counts.setdefault(team_id, {})[folder_id] = total
    teams = db.scalars(select(Team).order_by(Team.name)).all()
    folders = db.scalars(select(Folder).order_by(Folder.team_id, func.lower(Folder.name))).all()
    folders_by_team: dict[int, list[Folder]] = {}
    for folder in folders:
        folders_by_team.setdefault(folder.team_id, []).append(folder)

    summary: list[dict[str, object]] = []
    for team in teams:
        team_counts = counts.get(team.id, {})
        total = sum(team_counts.values())
        if not team.is_active and total == 0:
            continue
        summary.append(
            {
                "id": team.id,
                "name": team.name,
                "is_active": team.is_active,
                "count": total,
                "folders": [
                    {
                        "id": folder.id,
                        "name": folder.name,
                        "count": team_counts.get(folder.id, 0),
                    }
                    for folder in folders_by_team.get(team.id, [])
                ],
                "unfiled": team_counts.get(None, 0),
            }
        )
    return summary
