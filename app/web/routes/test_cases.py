"""Test case routes (spec.md §7). Iteration 5a: list + create, no JavaScript."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core.config import get_settings
from app.db.session import get_db
from app.models.team import Team
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services.test_cases import create, list_all
from app.web.deps import require_csrf, require_login
from app.web.forms import TestCaseForm, field_errors
from app.web.templates import render, templates

router = APIRouter()


def _active_options(db: Session) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """(type, team) option pairs for the form selects, active rows only.

    A deactivated row is not an option; a submitted id for one is an error on
    the field, not a 500 (iteration 5a).
    """
    types = db.scalars(
        select(TestCaseType)
        .where(TestCaseType.is_active.is_(True))
        .order_by(TestCaseType.sort_order, TestCaseType.name)
    ).all()
    teams = db.scalars(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).all()
    return [(t.id, t.name) for t in types], [(t.id, t.name) for t in teams]


def _pair_steps(form: FormData) -> list[tuple[str, str]]:
    """Pair step_action / step_expected_result by position.

    The two lists can arrive at different lengths; missing values are empty
    strings, never an error (iteration 5a, rule 3).
    """
    actions = form.getlist("step_action")
    expected = form.getlist("step_expected_result")
    count = max(len(actions), len(expected), 1)
    return [
        (actions[i] if i < len(actions) else "", expected[i] if i < len(expected) else "")
        for i in range(count)
    ]


def _form_context(
    *,
    name: str,
    prerequisites: str,
    description: str,
    type_id: object,
    team_id: object,
    is_automated: bool,
    jira_key: str,
    steps: list[tuple[str, str]],
    errors: dict[str, str],
    types: list[tuple[int, str]],
    teams: list[tuple[int, str]],
) -> dict[str, object]:
    return {
        "name": name,
        "prerequisites": prerequisites,
        "description": description,
        "type_id": type_id,
        "team_id": team_id,
        "is_automated": is_automated,
        "jira_key": jira_key,
        "steps": steps,
        "errors": errors,
        "types": types,
        "teams": teams,
    }


@router.get("/test-cases", response_class=HTMLResponse)
# Named without a test_ prefix: pytest collects app/web/routes/test_cases.py
# as a test file (it matches test_*.py) and would try to run this route.
async def list_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    cases = list_all(db)
    # The template may not read settings itself (spec.md §10); the Jira base
    # URL is passed in so the cell can link or plain-text per spec §6.
    return render(
        request,
        "test_cases/list.html",
        {"cases": cases, "jira_base_url": get_settings().JIRA_BASE_URL},
        user=user,
    )


@router.get("/test-cases/new", response_class=HTMLResponse)
async def new_test_case(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    types, teams = _active_options(db)
    context = _form_context(
        name="",
        prerequisites="",
        description="",
        type_id=None,
        team_id=None,
        is_automated=False,
        jira_key="",
        steps=[("", "")] * 3,
        errors={},
        types=types,
        teams=teams,
    )
    return render(request, "test_cases/form.html", context, user=user)


@router.post("/test-cases", response_class=HTMLResponse)
async def create_test_case(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    types, teams = _active_options(db)
    # Raw rows, unfiltered: every re-render path must show back what was typed,
    # including partially filled rows (iteration 5a).
    rows = _pair_steps(form)
    action = form.get("action")
    type_id = str(form.get("type_id", ""))
    team_id = str(form.get("team_id", ""))
    base_values = dict(
        name=str(form.get("name", "")),
        prerequisites=str(form.get("prerequisites", "")),
        description=str(form.get("description", "")),
        type_id=type_id or None,
        team_id=team_id or None,
        is_automated=form.get("is_automated") is not None,
        jira_key=str(form.get("jira_key", "")),
        types=types,
        teams=teams,
    )

    # The Add step / Remove buttons share the name "action"; only the one that
    # was clicked is submitted. Neither creates anything.
    if action == "add_step":
        context = _form_context(steps=rows + [("", "")], errors={}, **base_values)
        return render(request, "test_cases/form.html", context, user=user)
    if isinstance(action, str) and action.startswith("remove_step_"):
        try:
            index = int(action.rsplit("_", 1)[1])
        except ValueError:
            index = 0
        if 1 <= index <= len(rows):
            rows = rows[: index - 1] + rows[index:]
        context = _form_context(steps=rows, errors={}, **base_values)
        return render(request, "test_cases/form.html", context, user=user)

    # Only a submission without an action button attempts to create. An empty
    # select value (or a hand-built request) must reach the form model and
    # 400 on the field, not crash in int() with a 500.
    def _form_int(value: str) -> int | None:
        return int(value) if value else None

    # Stored values, not display values: the row is kept if the action is
    # non-blank, but what is written is stripped, and a blank expected result
    # is None, matching the other empty-to-None conversions (spec.md §6).
    stored_steps = [
        (action_.strip(), expected or None) for action_, expected in rows if action_.strip()
    ]
    try:
        case_form = TestCaseForm(
            name=base_values["name"],
            prerequisites=base_values["prerequisites"],
            description=base_values["description"],
            type_id=_form_int(type_id),
            team_id=_form_int(team_id),
            is_automated=base_values["is_automated"],
            jira_key=base_values["jira_key"],
            steps=stored_steps,
        )
    except ValidationError as exc:
        context = _form_context(steps=rows, errors=field_errors(exc), **base_values)
        return render(request, "test_cases/form.html", context, user=user, status_code=400)

    # The form model cannot check the database; a submitted id that does not
    # exist or is deactivated is an error on that field, not a 500.
    form_errors: dict[str, str] = {}
    test_type = db.get(TestCaseType, case_form.type_id)
    team = db.get(Team, case_form.team_id)
    if test_type is None or not test_type.is_active:
        form_errors["type_id"] = "Choose an active type."
    if team is None or not team.is_active:
        form_errors["team_id"] = "Choose an active team."

    if form_errors:
        context = _form_context(steps=rows, errors=form_errors, **base_values)
        return render(request, "test_cases/form.html", context, user=user, status_code=400)

    create(
        db,
        name=case_form.name,
        prerequisites=case_form.prerequisites,
        description=case_form.description,
        type_id=case_form.type_id,
        team_id=case_form.team_id,
        is_automated=case_form.is_automated,
        jira_key=case_form.jira_key,
        steps=case_form.steps,
        author=user,
    )
    return RedirectResponse(url="/test-cases", status_code=303)


@router.get("/test-cases/step-row", response_class=HTMLResponse)
async def step_row_fragment(request: Request, user: User = Depends(require_login)) -> HTMLResponse:
    """One blank step row for the Add step button (iteration 5b, spec.md §7).

    A fragment, not a page: rendered through the Jinja environment directly, so
    it never touches render()'s base-template path. No CSRF (a GET that changes
    nothing), no database access.
    """
    template = templates.env.get_template("test_cases/_step_row.html")
    # position is irrelevant here: with JavaScript on, Remove deletes the DOM
    # node and the button's value is never submitted; the display number is a
    # CSS counter, so the server does not need to know where the row lands.
    return HTMLResponse(
        template.render(action="", expected_result="", position=0, show_remove=True)
    )
