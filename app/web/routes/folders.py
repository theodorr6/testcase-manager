"""Folder routes (iteration 11a, spec.md §7).

Every route takes require_login, not require_admin: folders organise a
team's own work, and spec.md §6 says any signed-in user manages them.
CSRF on every POST; unknown id → 404; errors re-render the page at 400
against the form that caused them.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData, QueryParams

from app.db.session import get_db
from app.models.folder import Folder
from app.models.team import Team
from app.models.user import User
from app.services import folders as folders_service
from app.services.folders import DuplicateFolderNameError, InvalidTeamError
from app.web.deps import require_csrf, require_login
from app.web.forms import FolderForm, field_errors
from app.web.templates import render, templates

router = APIRouter(prefix="/folders")

# The display term is vocabulary (GLOSSARY.md): a case with no folder.
UNFILED_LABEL = "\u2014 Unfiled \u2014"


def _team_id_from_query(params: QueryParams | FormData) -> int | None:
    # A hand-edited or bookmarked URL (or a hand-built form) must show a
    # page, not a 422 (the list page's filters degrade the same way,
    # iteration 7).
    raw = params.get("team_id")
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


def _duplicate_message(existing: str) -> str:
    return f'A folder named "{existing}" already exists in this team.'


def _team_options(db: Session) -> list[tuple[int, str]]:
    """Active teams only: a deactivated team takes new folders out of the
    question, exactly as it takes itself out of the test case forms (8a)."""
    teams = db.scalars(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).all()
    return [(t.id, t.name) for t in teams]


def _page_context(
    db: Session,
    *,
    team_id: int | None = None,
    row_errors: dict[int, str] | None = None,
    row_values: dict[int, str] | None = None,
    add_errors: dict[str, str] | None = None,
    add_name: str = "",
) -> dict[str, object]:
    team = db.get(Team, team_id) if team_id is not None else None
    rows: list[Folder] = folders_service.list_for_team(db, team_id) if team is not None else []
    team_options = _team_options(db)
    # An existing but inactive team keeps its row selectable (marked), so its
    # folders can still be renamed and deleted rather than silently lost.
    if team is not None and team.id not in {value for value, _ in team_options}:
        team_options.append((team.id, f"{team.name} (inactive)"))
    return {
        "team": team,
        "team_options": team_options,
        "rows": rows,
        "case_counts": {row.id: folders_service.count_cases(db, row.id) for row in rows},
        "row_errors": row_errors or {},
        "row_values": row_values or {},
        "add_errors": add_errors or {},
        "add_name": add_name,
    }


@router.get("", response_class=HTMLResponse)
async def folders_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    return render(
        request,
        "folders/list.html",
        _page_context(db, team_id=_team_id_from_query(request.query_params)),
        user=user,
    )


@router.post("", response_class=HTMLResponse)
async def create_folder(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    team_id = _team_id_from_query(form)
    name_value = str(form.get("name", ""))
    try:
        data = FolderForm(name=name_value)
    except ValidationError as exc:
        return render(
            request,
            "folders/list.html",
            _page_context(db, team_id=team_id, add_errors=field_errors(exc), add_name=name_value),
            user=user,
            status_code=400,
        )
    try:
        folders_service.create(db, team_id=team_id, name=data.name)
    except DuplicateFolderNameError as exc:
        return render(
            request,
            "folders/list.html",
            _page_context(
                db,
                team_id=team_id,
                add_errors={"name": _duplicate_message(str(exc.args[0]))},
                add_name=name_value,
            ),
            user=user,
            status_code=400,
        )
    except InvalidTeamError as exc:
        return render(
            request,
            "folders/list.html",
            _page_context(
                db,
                team_id=team_id,
                add_errors={"team_id": str(exc)},
                add_name=name_value,
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url=f"/folders?team_id={team_id}", status_code=303)


@router.get("/options", response_class=HTMLResponse)
async def folder_options_fragment(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    """The folder <select> for a team, and nothing else (11a, section 3).

    A fragment, not a page: rendered through the Jinja environment directly,
    the same discipline as /test-cases/step-row (iteration 5b). No CSRF — a
    GET that changes nothing. Registered before /folders/{id} so the literal
    path is not tried as an int id.

    An unknown or inactive team offers the Unfiled option alone: the select
    must always be submittable, and the create/edit route is the one that
    decides what a posted pair is allowed to mean.
    """
    team_id = _team_id_from_query(request.query_params)
    options: list[tuple[int | str, str]] = [("", UNFILED_LABEL)]
    team = db.get(Team, team_id) if team_id is not None else None
    if team is not None and team.is_active:
        options += [(f.id, f.name) for f in folders_service.list_for_team(db, team_id)]
    template = templates.env.get_template("folders/_options.html")
    return HTMLResponse(template.render(options=options))


@router.post("/{folder_id}", response_class=HTMLResponse)
async def rename_folder(
    request: Request,
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    form = await request.form()
    name_value = str(form.get("name", ""))
    try:
        data = FolderForm(name=name_value)
    except ValidationError as exc:
        return render(
            request,
            "folders/list.html",
            _page_context(
                db,
                team_id=folder.team_id,
                row_errors={folder_id: next(iter(field_errors(exc).values()))},
                row_values={folder_id: name_value},
            ),
            user=user,
            status_code=400,
        )
    try:
        folders_service.rename(db, folder, name=data.name)
    except DuplicateFolderNameError as exc:
        return render(
            request,
            "folders/list.html",
            _page_context(
                db,
                team_id=folder.team_id,
                row_errors={folder_id: _duplicate_message(str(exc.args[0]))},
                row_values={folder_id: name_value},
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url=f"/folders?team_id={folder.team_id}", status_code=303)


@router.get("/{folder_id}/delete", response_class=HTMLResponse)
async def confirm_delete(
    request: Request,
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    return render(
        request,
        "folders/confirm_delete.html",
        {"folder": folder, "case_count": folders_service.count_cases(db, folder.id)},
        user=user,
    )


@router.post("/{folder_id}/delete")
async def delete_folder(
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    team_id = folder.team_id
    folders_service.delete(db, folder)
    return RedirectResponse(url=f"/folders?team_id={team_id}", status_code=303)
