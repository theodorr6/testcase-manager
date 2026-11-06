"""Admin routes for the managed lists: teams and test case types (spec.md §7).

Every route takes require_admin (403, not a redirect: a signed-in non-admin
is authenticated and simply may not be here — spec.md §8); every POST takes
require_csrf. Errors re-render the page at 400 against the form that caused
them: with several forms on one page, a floating message does not say which
one it belongs to.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.db.session import get_db
from app.models.user import User
from app.services import teams as teams_service
from app.services import test_case_types as types_service
from app.services.teams import DuplicateTeamNameError
from app.services.test_case_types import DuplicateTypeNameError
from app.web.deps import require_admin, require_csrf
from app.web.forms import TeamForm, TestCaseTypeForm, field_errors
from app.web.templates import render

router = APIRouter(prefix="/admin")

# The /active endpoints take the desired state as a form field (one route for
# both directions); anything other than true/false is a hand-built request.
_ACTIVE_VALUES = {"true": True, "false": False}


def _active_value(form: FormData) -> bool | None:
    return _ACTIVE_VALUES.get(form.get("is_active") or "")


def _add_errors(exc: ValidationError) -> dict[str, str]:
    return field_errors(exc)


# --- teams --------------------------------------------------------------------


def _teams_context(
    db: Session,
    *,
    row_errors: dict[int, dict[str, str]] | None = None,
    active_errors: dict[int, str] | None = None,
    add_errors: dict[str, str] | None = None,
    add_name: str = "",
    rename_values: dict[int, str] | None = None,
) -> dict[str, object]:
    return {
        "rows": teams_service.list_all(db),
        "row_errors": row_errors or {},
        "active_errors": active_errors or {},
        "add_errors": add_errors or {},
        "add_name": add_name,
        "rename_values": rename_values or {},
    }


@router.get("/teams", response_class=HTMLResponse)
async def teams_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
) -> HTMLResponse:
    return render(request, "admin/teams.html", _teams_context(db), user=user)


@router.post("/teams", response_class=HTMLResponse)
async def create_team(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    try:
        team_form = TeamForm(name=str(form.get("name", "")))
    except ValidationError as exc:
        return render(
            request,
            "admin/teams.html",
            _teams_context(db, add_errors=_add_errors(exc), add_name=str(form.get("name", ""))),
            user=user,
            status_code=400,
        )
    try:
        teams_service.create(db, name=team_form.name)
    except DuplicateTeamNameError:
        return render(
            request,
            "admin/teams.html",
            _teams_context(
                db,
                add_errors={"name": "A team with this name already exists."},
                add_name=team_form.name,
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url="/admin/teams", status_code=303)


@router.post("/teams/{team_id}", response_class=HTMLResponse)
async def rename_team(
    team_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    team = teams_service.get(db, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    form = await request.form()
    name_value = str(form.get("name", ""))
    try:
        team_form = TeamForm(name=name_value)
    except ValidationError as exc:
        return render(
            request,
            "admin/teams.html",
            _teams_context(
                db,
                row_errors={team_id: _add_errors(exc)},
                rename_values={team_id: name_value},
            ),
            user=user,
            status_code=400,
        )
    try:
        teams_service.rename(db, team, name=team_form.name)
    except DuplicateTeamNameError:
        return render(
            request,
            "admin/teams.html",
            _teams_context(
                db,
                row_errors={team_id: {"name": "A team with this name already exists."}},
                rename_values={team_id: team_form.name},
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url="/admin/teams", status_code=303)


@router.post("/teams/{team_id}/active", response_class=HTMLResponse)
async def set_team_active(
    team_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    team = teams_service.get(db, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    is_active = _active_value(await request.form())
    if is_active is None:
        return render(
            request,
            "admin/teams.html",
            _teams_context(db, active_errors={team_id: "State must be true or false."}),
            user=user,
            status_code=400,
        )
    teams_service.set_active(db, team, is_active=is_active)
    return RedirectResponse(url="/admin/teams", status_code=303)


# --- test case types -------------------------------------------------------------


def _types_context(
    db: Session,
    *,
    row_errors: dict[int, dict[str, str]] | None = None,
    active_errors: dict[int, str] | None = None,
    add_errors: dict[str, str] | None = None,
    add_name: str = "",
    add_sort_order: str = "",
    rename_values: dict[int, str] | None = None,
    rename_sort_values: dict[int, str] | None = None,
) -> dict[str, object]:
    return {
        "rows": types_service.list_all(db),
        "row_errors": row_errors or {},
        "active_errors": active_errors or {},
        "add_errors": add_errors or {},
        "add_name": add_name,
        "add_sort_order": add_sort_order,
        "rename_values": rename_values or {},
        "rename_sort_values": rename_sort_values or {},
    }


@router.get("/types", response_class=HTMLResponse)
async def types_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
) -> HTMLResponse:
    return render(request, "admin/types.html", _types_context(db), user=user)


@router.post("/types", response_class=HTMLResponse)
async def create_type(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    name_value = str(form.get("name", ""))
    sort_value = str(form.get("sort_order", ""))
    try:
        type_form = TestCaseTypeForm(name=name_value, sort_order=sort_value)
    except ValidationError as exc:
        return render(
            request,
            "admin/types.html",
            _types_context(
                db, add_errors=_add_errors(exc), add_name=name_value, add_sort_order=sort_value
            ),
            user=user,
            status_code=400,
        )
    try:
        types_service.create(db, name=type_form.name, sort_order=type_form.sort_order)
    except DuplicateTypeNameError:
        return render(
            request,
            "admin/types.html",
            _types_context(
                db,
                add_errors={"name": "A type with this name already exists."},
                add_name=type_form.name,
                add_sort_order=sort_value,
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url="/admin/types", status_code=303)


@router.post("/types/{type_id}", response_class=HTMLResponse)
async def rename_type(
    type_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    test_type = types_service.get(db, type_id)
    if test_type is None:
        raise HTTPException(status_code=404, detail="Test case type not found")
    form = await request.form()
    name_value = str(form.get("name", ""))
    sort_value = str(form.get("sort_order", ""))
    try:
        type_form = TestCaseTypeForm(name=name_value, sort_order=sort_value)
    except ValidationError as exc:
        return render(
            request,
            "admin/types.html",
            _types_context(
                db,
                row_errors={type_id: _add_errors(exc)},
                rename_values={type_id: name_value},
                rename_sort_values={type_id: sort_value},
            ),
            user=user,
            status_code=400,
        )
    try:
        types_service.update(db, test_type, name=type_form.name, sort_order=type_form.sort_order)
    except DuplicateTypeNameError:
        return render(
            request,
            "admin/types.html",
            _types_context(
                db,
                row_errors={type_id: {"name": "A type with this name already exists."}},
                rename_values={type_id: type_form.name},
                rename_sort_values={type_id: str(type_form.sort_order)},
            ),
            user=user,
            status_code=400,
        )
    return RedirectResponse(url="/admin/types", status_code=303)


@router.post("/types/{type_id}/active", response_class=HTMLResponse)
async def set_type_active(
    type_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    _csrf: None = Depends(require_csrf),
) -> Response:
    test_type = types_service.get(db, type_id)
    if test_type is None:
        raise HTTPException(status_code=404, detail="Test case type not found")
    is_active = _active_value(await request.form())
    if is_active is None:
        return render(
            request,
            "admin/types.html",
            _types_context(db, active_errors={type_id: "State must be true or false."}),
            user=user,
            status_code=400,
        )
    types_service.set_active(db, test_type, is_active=is_active)
    return RedirectResponse(url="/admin/types", status_code=303)
