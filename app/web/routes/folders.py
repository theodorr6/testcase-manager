"""Folder routes (iteration 11a, spec.md §7; the dialog shape since 16).

Every route takes require_login, not require_admin: folders organise a
team's own work, and spec.md §6 says any signed-in user manages them.
CSRF on every POST; unknown id → 404; errors re-render the dialog
fragment at 400 (htmx is configured to swap 400s — see base.html), and
success answers with HX-Refresh. The three GET routes return the dialog
fragments; there is no folder management page (16, DECISIONS.md 2026-11-11).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData, QueryParams

from app.db.session import get_db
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


def _hx_refresh() -> Response:
    """HX-Refresh is the deliberate dull option (16, section 3): the page
    reloads, the sidebar shows the new folder, and the dialog is gone. An
    out-of-band sidebar swap is nicer and several times the code, and at five
    users and a sub-100ms render there is nothing to win. htmx reads the
    header and reloads the page itself, so the answer is a bodiless 204 —
    not a 303, which the XHR would follow before htmx saw the header, and
    htmx would swap the target's full page into the dialog. 204 is also
    htmx's no-swap-by-default status, a second line of defence against that
    swap. No location at all: folder management has been HTMX-only since 16
    (DECISIONS.md 2026-11-11), so there is no non-HTMX client to land on a
    page."""
    return Response(status_code=204, headers={"HX-Refresh": "true"})


@router.get("")
async def folders_page_gone() -> None:
    """The /folders page went in 16. Without this, a GET on a path that only
    serves POSTs would 405, which reads as "wrong method" rather than "this
    page is gone"; the 404 says it plainly."""
    raise HTTPException(status_code=404, detail="Not found")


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
    team = db.get(Team, team_id) if team_id is not None else None
    try:
        data = FolderForm(name=name_value)
    except ValidationError as exc:
        # Re-render the dialog fragment, not a page: htmx is configured to
        # swap 400s (base.html), so the dialog stays open with the error.
        # page=False: the dialog's fragment must not pop the flash (iteration 22).
        return render(
            request,
            "folders/_new.html",
            {"team": team, "name": name_value, "errors": field_errors(exc)},
            user=user,
            status_code=400,
            page=False,
        )
    try:
        folders_service.create(db, team_id=team_id, name=data.name)
    except DuplicateFolderNameError as exc:
        return render(
            request,
            "folders/_new.html",
            {
                "team": team,
                "name": name_value,
                "errors": {"name": _duplicate_message(str(exc.args[0]))},
            },
            user=user,
            status_code=400,
            page=False,
        )
    except InvalidTeamError as exc:
        return render(
            request,
            "folders/_new.html",
            {"team": team, "name": name_value, "errors": {"team_id": str(exc)}},
            user=user,
            status_code=400,
            page=False,
        )
    return _hx_refresh()


@router.get("/new", response_class=HTMLResponse)
async def new_folder_dialog(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    """The create-folder dialog's contents (16, spec.md §7).

    A fragment, not a page: the <dialog> in base.html is the swap target,
    the same discipline as /test-cases/step-row (5b) and /folders/options.
    Rendered through render() so it carries the CSRF token.
    """
    team_id = _team_id_from_query(request.query_params)
    team = db.get(Team, team_id) if team_id is not None else None
    errors: dict[str, str] = {}
    if team is None:
        # The sidebar menu always sends a team; a hand-built URL without one
        # gets a field error, not a form pointing at nothing.
        errors = {"team_id": "Choose a team."}
    return render(
        request,
        "folders/_new.html",
        {"team": team, "name": "", "errors": errors},
        user=user,
        page=False,
    )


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


@router.get("/{folder_id}/edit", response_class=HTMLResponse)
async def edit_folder_dialog(
    request: Request,
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    """The rename dialog's contents (16, spec.md §7): a fragment for the same
    <dialog>, rendered through render() for the CSRF token."""
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    return render(
        request,
        "folders/_edit.html",
        {"folder": folder, "name": folder.name, "error": None},
        user=user,
        page=False,
    )


@router.get("/{folder_id}/delete", response_class=HTMLResponse)
async def delete_folder_dialog(
    request: Request,
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    """The delete confirmation's contents (16, spec.md §7): a fragment for
    the same <dialog>. The case count is why the confirmation exists."""
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    return render(
        request,
        "folders/_delete.html",
        {"folder": folder, "case_count": folders_service.count_cases(db, folder.id)},
        user=user,
        page=False,
    )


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
            "folders/_edit.html",
            {"folder": folder, "name": name_value, "error": next(iter(field_errors(exc).values()))},
            user=user,
            status_code=400,
            page=False,
        )
    try:
        folders_service.rename(db, folder, name=data.name)
    except DuplicateFolderNameError as exc:
        return render(
            request,
            "folders/_edit.html",
            {"folder": folder, "name": name_value, "error": _duplicate_message(str(exc.args[0]))},
            user=user,
            status_code=400,
            page=False,
        )
    return _hx_refresh()


@router.post("/{folder_id}/delete")
async def delete_folder(
    folder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    folder = folders_service.get(db, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    folders_service.delete(db, folder)
    return _hx_refresh()
