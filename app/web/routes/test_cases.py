"""Test case routes (spec.md §7). List, filter, search, CSV, create, detail, edit, delete."""

import csv
import io
import logging
from dataclasses import dataclass
from datetime import date
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

# UploadFile from starlette, NOT fastapi: request.form() produces Starlette
# instances, and in this FastAPI version the two are distinct classes — an
# isinstance against the fastapi one would silently filter out every file.
from starlette.datastructures import FormData, QueryParams, UploadFile

from app.db.session import get_db
from app.models.attachment import Attachment
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase, TestStep
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services import attachments as attachments_service
from app.services import folders as folders_service
from app.services import users as users_service
from app.services.test_cases import create, delete, get, search, update, update_cell
from app.web.deps import require_csrf, require_login
from app.web.forms import AttachmentUploadForm, TestCaseForm, field_errors
from app.web.redirects import safe_next
from app.web.templates import render, set_flash, templates

router = APIRouter()
log = logging.getLogger(__name__)


def _active_types(db: Session) -> list[tuple[int, str]]:
    """Active type option pairs, in insertion order (spec.md §6)."""
    types = db.scalars(
        select(TestCaseType)
        .where(TestCaseType.is_active.is_(True))
        .order_by(TestCaseType.id)  # insertion order (spec.md §6)
    ).all()
    return [(t.id, t.name) for t in types]


def _active_options(db: Session) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """(type, team) option pairs for the form selects, active rows only.

    A deactivated row is not an option; a submitted id for one is an error on
    the field, not a 500 (iteration 5a).
    """
    teams = db.scalars(select(Team).where(Team.is_active.is_(True)).order_by(Team.name)).all()
    return _active_types(db), [(t.id, t.name) for t in teams]


def _form_options(
    db: Session, current_case: TestCase | None = None
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Form select options: the active rows, plus the case's own inactive one.

    The edit form of a case whose team (or type) has since been deactivated
    must still carry that row, marked: without it the select has no selected
    option, and a browser posts whatever option is first — saving the edit
    would silently reassign the case to another team (iteration 8a, section 4).
    """
    types, teams = _active_options(db)
    if current_case is None:
        return types, teams
    for options, case_id, model in (
        (types, current_case.type_id, TestCaseType),
        (teams, current_case.team_id, Team),
    ):
        if case_id in {value for value, _ in options}:
            continue
        row = db.get(model, case_id)
        if row is not None:
            options.append((row.id, f"{row.name} (inactive)"))
    return types, teams


@dataclass
class ListFilters:
    """The list page's query string, after degrading broken values (section 3).

    folder_id and unfiled are kept apart: a nullable id where None means
    "no filter" cannot also express "filter for null" (11b, section 5).
    """

    q: str | None = None
    type_id: int | None = None
    team_id: int | None = None
    folder_id: int | None = None
    unfiled: bool = False
    automated: bool | None = None


def _filters_from_query(db: Session, params: QueryParams) -> ListFilters:
    """The list page's query string, broken values degraded to absent.

    These parameters arrive from URLs someone may have edited or bookmarked,
    and a broken link should show an unfiltered list, not an error page
    (iteration 7, section 2). The selection part — team_id and folder_id —
    also degrades: a link to a deleted folder shows the full list. "none" is
    the unfiled sentinel; real ids are integers, so there is no ambiguity
    (11b, section 3).
    """

    def _as_int(name: str) -> int | None:
        raw = params.get(name)
        try:
            return int(raw) if raw else None
        except ValueError:
            return None

    filters = ListFilters(
        q=params.get("q"),
        type_id=_as_int("type_id"),
        team_id=_as_int("team_id"),
        automated={"true": True, "false": False}.get(params.get("automated") or ""),
    )
    if params.get("folder_id") == "none":
        filters.unfiled = True
    else:
        filters.folder_id = _as_int("folder_id")
    _validate_selection(db, filters)
    return filters


def _validate_selection(db: Session, filters: ListFilters) -> None:
    """Existence checks the sidebar never produces but a bookmarked URL might.

    A team or folder that no longer exists degrades to absent: the link shows
    the unfiltered (or team-only) list, not a 422 or a 404 (11b, section 3).
    A folder without a team supplies its own team — the folder already
    determines its team. A folder from a different team than the one named is
    an inconsistent pair, and the folder part is the part that is dropped.
    """
    if filters.team_id is not None and db.get(Team, filters.team_id) is None:
        filters.team_id = None
    if filters.folder_id is None:
        return
    folder = db.get(Folder, filters.folder_id)
    if folder is None:
        filters.folder_id = None
        return
    if filters.team_id is None:
        filters.team_id = folder.team_id
    elif folder.team_id != filters.team_id:
        filters.folder_id = None


# The automated select's rows: the query value is a string, and absent is "".
AUTOMATED_OPTIONS = [("", "Any"), ("true", "Automated"), ("false", "Manual")]


def _with_selected(
    options: list[tuple[int, str]],
    selected_id: int | None,
    db: Session,
    model: type[Team] | type[TestCaseType],
) -> list[tuple[int, str]]:
    """The active options, plus the selected row if it has since gone inactive.

    A filter on a row that was later deactivated must keep showing itself:
    dropping it from the select would silently reset the filter to "Any" the
    moment the form is submitted again (section 2).
    """
    if selected_id is None or any(value == selected_id for value, _ in options):
        return options
    row = db.get(model, selected_id)
    if row is None:
        return options
    return options + [(row.id, row.name)]


# The display term is vocabulary (GLOSSARY.md): a case with no folder.
UNFILED_LABEL = "\u2014 Unfiled \u2014"

def _case_dialog_attrs(post_url: str) -> str:
    """The HTMX wiring the form partial carries as the dialog's content.

    One builder for both triggers (iteration 19): create posts /test-cases,
    edit posts /test-cases/{id}. The form posts itself, the response swaps
    into #case-dialog (whose 400 opt-in in base.html lets the error
    re-render land), and the success header leaves it behind.
    """
    return f'hx-post="{post_url}" hx-target="#case-dialog" hx-swap="innerHTML"'


def _folder_options(
    db: Session, team_id: int | None, current_case: TestCase | None = None
) -> list[tuple[int | str, str]]:
    """Folder select options for the create/edit form: Unfiled first, then the
    team's folders (11a, section 5).

    Without JavaScript the select cannot reload when the team changes, so an
    unknown or inactive team offers Unfiled alone. An edit keeps the case's own
    folder selectable when its team has since gone inactive: the alternative is
    a select with nothing selected, which posts the first option and silently
    changes the case (the same trap the 8a team/type options avoid).
    """
    options: list[tuple[int | str, str]] = [("", UNFILED_LABEL)]
    team = db.get(Team, team_id) if team_id is not None else None
    if team is not None and team.is_active:
        options += [(f.id, f.name) for f in folders_service.list_for_team(db, team_id)]
    elif current_case is not None and current_case.folder_id is not None:
        folder = db.get(Folder, current_case.folder_id)
        if folder is not None:
            options.append((folder.id, folder.name))
    return options


def _named_file_parts(form: FormData) -> list[UploadFile]:
    """The posted file parts that carry a filename.

    Parts with an empty filename are what a browser sends for an untouched
    file input — they are skipped silently, not an error, and they are
    filtered out before AttachmentUploadForm sees anything (20a, section 4).
    """
    return [
        part
        for part in form.getlist("files")
        if isinstance(part, UploadFile) and part.filename
    ]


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


def _stored_steps(rows: list[tuple[str, str]]) -> list[tuple[str, str | None]]:
    """Rows for the database: blank-action rows dropped, what is written is
    stripped, and a blank expected result is None (spec.md §6)."""
    return [
        (action_.strip(), expected.strip() or None) for action_, expected in rows if action_.strip()
    ]


def _parse_form(form: FormData) -> tuple[dict[str, object], list[tuple[str, str]]]:
    """Display values and raw step rows for re-rendering, from the posted form.

    The rows are unfiltered: every re-render path must show back what was
    typed, including partially filled rows (iteration 5a).
    """
    rows = _pair_steps(form)
    type_id = str(form.get("type_id", ""))
    team_id = str(form.get("team_id", ""))
    base_values = dict(
        name=str(form.get("name", "")),
        prerequisites=str(form.get("prerequisites", "")),
        description=str(form.get("description", "")),
        type_id=type_id or None,
        team_id=team_id or None,
        folder_id=str(form.get("folder_id", "")) or None,
        is_automated=form.get("is_automated") is not None,
    )
    return base_values, rows


def _rows_after_row_action(
    action: str | None, rows: list[tuple[str, str]]
) -> list[tuple[str, str]] | None:
    """The rows after an Add step / Remove submission, or None.

    Those buttons share the name "action"; only the one clicked is submitted,
    and neither saves anything. A hand-built remove index outside the rows
    re-renders them unchanged.
    """
    if action == "add_step":
        return rows + [("", "")]
    if isinstance(action, str) and action.startswith("remove_step_"):
        try:
            index = int(action.rsplit("_", 1)[1])
        except ValueError:
            index = 0
        if 1 <= index <= len(rows):
            rows = rows[: index - 1] + rows[index:]
        return rows
    return None


def _form_context(
    *,
    base_values: dict[str, object],
    steps: list[tuple[str, str]],
    errors: dict[str, str],
    types: list[tuple[int, str]],
    teams: list[tuple[int, str]],
    folders: list[tuple[int | str, str]],
    form_action: str,
    heading: str,
    form_attrs: str,
    files_submitted: bool = False,
    existing_attachments: list[Attachment] | None = None,
) -> dict[str, object]:
    """Everything the form partial needs, for create and every re-render path.

    form_action / heading are what one template serves for both New and Edit
    without forking (iteration 6, section 3). form_attrs is the dialog's
    HTMX wiring, and differs per trigger: the post URL is /test-cases for
    create and /test-cases/{id} for edit (iteration 19). files_submitted
    tells a re-render that the posted form carried files, which a 400
    silently loses — the browser cannot re-populate a file input (20a, §4).
    existing_attachments is the edit dialog's read-only list of what is
    already on the case, above the drop zone (20b, section 2) — create
    passes nothing.
    """
    return {
        **base_values,
        "steps": steps,
        "errors": errors,
        "types": types,
        "teams": teams,
        "folders": folders,
        "form_action": form_action,
        "heading": heading,
        "form_attrs": form_attrs,
        "files_submitted": files_submitted,
        # Jinja treats None and [] the same in a for-loop; passing None keeps
        # the create call sites from building an empty list.
        "existing_attachments": existing_attachments or [],
    }


def _validate_submission(
    db: Session,
    base_values: dict[str, object],
    rows: list[tuple[str, str]],
    current_case: TestCase | None = None,
) -> tuple[TestCaseForm | None, dict[str, str]]:
    """A validated form, or the field errors that block it.

    The form model cannot check the database; a submitted id that does not
    exist or is deactivated is an error on that field, not a 500. Exception:
    an edit may keep the case's own deactivated team or type — that is the
    "save without touching the labels" path, and rejecting it (or letting the
    form post a different row) would corrupt the label (iteration 8a,
    section 4).
    """

    def _form_int(value: str | None) -> int | None:
        # An empty select value (or a hand-built request) must reach the form
        # model and 400 on the field, not crash in int() with a 500.
        return int(value) if value else None

    try:
        case_form = TestCaseForm(
            name=str(base_values["name"]),
            prerequisites=str(base_values["prerequisites"]),
            description=str(base_values["description"]),
            type_id=_form_int(base_values["type_id"]),
            team_id=_form_int(base_values["team_id"]),
            folder_id=_form_int(base_values["folder_id"]),
            is_automated=bool(base_values["is_automated"]),
            steps=_stored_steps(rows),
        )
    except ValidationError as exc:
        return None, field_errors(exc)

    form_errors: dict[str, str] = {}
    test_type = db.get(TestCaseType, case_form.type_id)
    team = db.get(Team, case_form.team_id)
    if test_type is None or (
        not test_type.is_active and test_type.id != (current_case.type_id if current_case else None)
    ):
        form_errors["type_id"] = "Choose an active type."
    if team is None or (
        not team.is_active and team.id != (current_case.team_id if current_case else None)
    ):
        form_errors["team_id"] = "Choose an active team."
    if case_form.folder_id is not None:
        folder = db.get(Folder, case_form.folder_id)
        # The check the browser cannot do: a folder that does not belong to
        # the submitted team is a field error, not a saved wrong pairing
        # (11a, section 5). HTMX reloading the options is the courtesy; this
        # is the rule.
        if folder is None or folder.team_id != case_form.team_id:
            form_errors["folder_id"] = "Choose a folder that belongs to the team."
    return case_form, form_errors


def _process_submission(
    request: Request,
    db: Session,
    form: FormData,
    user: User,
    *,
    form_action: str,
    heading: str,
    current_case: TestCase | None = None,
    form_attrs: str,
) -> Response | TestCaseForm:
    """Everything POST /test-cases and POST /test-cases/{id} share, up to the
    write: a re-rendered form when the submission was a row action or failed
    validation, otherwise the validated form ready to create or update.

    Both paths answer with the bare partial, so #case-dialog swaps it in
    place (iteration 19: create and edit are the same dialog).
    """
    base_values, rows = _parse_form(form)
    row_action_rows = _rows_after_row_action(form.get("action"), rows)
    if row_action_rows is not None:
        return _render_form(
            request,
            db,
            form,
            user,
            errors={},
            steps=row_action_rows,
            form_action=form_action,
            heading=heading,
            form_attrs=form_attrs,
        )
    case_form, form_errors = _validate_submission(db, base_values, rows, current_case)
    # form_errors alone does not imply case_form is None: the database-checked
    # errors (deactivated type/team) arrive with an otherwise valid form.
    if case_form is None or form_errors:
        return _render_form(
            request,
            db,
            form,
            user,
            errors=form_errors,
            form_action=form_action,
            heading=heading,
            current_case=current_case,
            form_attrs=form_attrs,
            status_code=400,
        )
    return case_form


def _render_form(
    request: Request,
    db: Session,
    form: FormData,
    user: User,
    *,
    errors: dict[str, str],
    steps: list[tuple[str, str]] | None = None,
    form_action: str,
    heading: str,
    current_case: TestCase | None = None,
    form_attrs: str,
    status_code: int = 200,
) -> HTMLResponse:
    """The form partial re-rendered with the given errors.

    Every re-render path goes through it — the row-action re-render, a
    failed field validation, and a failed file validation (20a, section 4)
    — so a 400 that reaches any of them looks the same.
    """
    # Re-renders need the same options as the initial edit GET, so a failed
    # save on an edit keeps the case's inactive team/type selectable too.
    types, teams = _form_options(db, current_case)
    base_values, rows = _parse_form(form)
    # Folder options follow the submitted team, not the old one: an add-step
    # re-render after a team change must not offer the old team's folders.
    return render(
        request,
        "test_cases/_form.html",
        _form_context(
            base_values=base_values,
            steps=steps if steps is not None else rows,
            errors=errors,
            types=types,
            teams=teams,
            folders=_folder_options(db, base_values["team_id"], current_case),
            form_action=form_action,
            heading=heading,
            form_attrs=form_attrs,
            files_submitted=bool(_named_file_parts(form)),
            existing_attachments=current_case.attachments if current_case else None,
        ),
        user=user,
        status_code=status_code,
        # A fragment: the dialog's swap target. It must not pop the flash,
        # or a re-render between a write and the reload eats the toast
        # (iteration 22, section 1).
        page=False,
    )


@router.get("/test-cases", response_class=HTMLResponse)
# Named without a test_ prefix: pytest collects app/web/routes/test_cases.py
# as a test file (it matches test_*.py) and would try to run this route.
async def list_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    filters = _filters_from_query(db, request.query_params)
    return _render_list(request, db, filters, user)


def _render_list(
    request: Request,
    db: Session,
    filters: ListFilters,
    user: User,
) -> HTMLResponse:
    """The list page for the given filters (iteration 4)."""
    cases = search(
        db,
        q=filters.q,
        type_id=filters.type_id,
        team_id=filters.team_id,
        folder_id=filters.folder_id,
        unfiled=filters.unfiled,
        automated=filters.automated,
    )
    # The filter bar lost its Team dropdown to the sidebar (11b, section 4);
    # the Type select carries a blank "Any" row, and an inactive row that is
    # currently selected stays selectable so the filter cannot reset itself.
    type_options = [("", "Any")] + _with_selected(
        _active_types(db), filters.type_id, db, TestCaseType
    )
    sidebar = folders_service.sidebar_teams(db)
    # "none" is the unfiled sentinel in the query string (11b, section 3).
    folder_query = (
        "none"
        if filters.unfiled
        else (str(filters.folder_id) if filters.folder_id is not None else "")
    )
    # The selection lives in the URL; clearing the filters must not lose it
    # (11b, section 7), so the no-match state's clear keeps it.
    clear_params: dict[str, str] = {}
    if filters.team_id is not None:
        clear_params["team_id"] = str(filters.team_id)
    if folder_query:
        clear_params["folder_id"] = folder_query
    clear_query = urlencode(clear_params)
    has_selection = filters.team_id is not None or filters.folder_id is not None or filters.unfiled
    has_filters = (
        bool((filters.q or "").strip())
        or filters.type_id is not None
        or filters.automated is not None
    )
    export_params = {
        "q": (filters.q or "").strip(),
        "type_id": "" if filters.type_id is None else str(filters.type_id),
        "team_id": "" if filters.team_id is None else str(filters.team_id),
        "folder_id": folder_query,
        "automated": "" if filters.automated is None else str(filters.automated).lower(),
    }
    query_string = urlencode({k: v for k, v in export_params.items() if v})
    # The New test case button carries the sidebar selection into the
    # dialog's defaults (iteration 18, section 4): the team and folder you
    # are standing in should not be ones you pick again. "none" is the
    # Unfiled sentinel (11b) and means no folder, not a broken value.
    new_params: dict[str, str] = {}
    if filters.team_id is not None:
        new_params["team_id"] = str(filters.team_id)
    if filters.folder_id is not None:
        new_params["folder_id"] = str(filters.folder_id)
    elif filters.unfiled:
        new_params["folder_id"] = "none"
    new_url = "/test-cases/new" + (f"?{urlencode(new_params)}" if new_params else "")
    return render(
        request,
        "test_cases/list.html",
        {
            "cases": cases,
            "q": filters.q or "",
            "type_id": "" if filters.type_id is None else str(filters.type_id),
            "team_id": "" if filters.team_id is None else str(filters.team_id),
            "folder_id": folder_query,
            "automated": "" if filters.automated is None else str(filters.automated).lower(),
            "type_options": type_options,
            "automated_options": AUTOMATED_OPTIONS,
            "export_url": "/test-cases/export.csv" + (f"?{query_string}" if query_string else ""),
            "new_url": new_url,
            "is_filtered": has_selection or has_filters,
            "has_filters": has_filters,
            "has_selection": has_selection,
            "folder_selection": filters.folder_id is not None or filters.unfiled,
            "clear_url": "/test-cases" + (f"?{clear_query}" if clear_query else ""),
            # Named sidebar_teams: the sidebar macro is imported under the
            # name `sidebar`, which would hide a context variable of the same
            # name in the template.
            "sidebar_teams": sidebar,
            "sidebar_all_count": sum(entry["count"] for entry in sidebar),
            "selected_team_id": filters.team_id,
            "selected_folder_id": filters.folder_id,
            "selected_unfiled": filters.unfiled,
        },
        user=user,
    )


def _prefill_selection(
    db: Session, team_id: str | None, folder_id: str | None
) -> tuple[int | None, int | None]:
    """The form's defaults from the sidebar selection (iteration 18, section 4).

    The values arrive from a URL someone may have edited, so they degrade the
    way the list filters do (iteration 7): an inactive or missing team falls
    back to no selection, a folder that does not belong to the given team is
    ignored rather than an error, and "none" is the Unfiled sentinel (11b) —
    explicitly no folder, not a broken value.
    """
    selected_team: int | None = None
    if team_id:
        try:
            candidate = int(team_id)
        except ValueError:
            candidate = None
        if candidate is not None:
            team = db.get(Team, candidate)
            if team is not None and team.is_active:
                selected_team = candidate
    if folder_id == "none":
        return selected_team, None
    selected_folder: int | None = None
    if folder_id and selected_team is not None:
        try:
            candidate = int(folder_id)
        except ValueError:
            candidate = None
        if candidate is not None:
            folder = db.get(Folder, candidate)
            if folder is not None and folder.team_id == selected_team:
                selected_folder = candidate
    return selected_team, selected_folder


@router.get("/test-cases/new", response_class=HTMLResponse)
async def new_test_case(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    team_id: str | None = None,
    folder_id: str | None = None,
) -> Response:
    """The create form — a fragment for HTMX, a redirect for a plain visit.

    The redirect rather than the 404 that GET /folders gives, deliberately:
    /test-cases/new has been the normal way in since iteration 5 and may be
    bookmarked, and landing on the list is a better answer to a bookmark than
    a dead end (DECISIONS.md 2026-11-11).
    """
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url="/test-cases", status_code=303)
    types, teams = _active_options(db)
    prefilled_team, prefilled_folder = _prefill_selection(db, team_id, folder_id)
    context = _form_context(
        base_values=dict(
            name="",
            prerequisites="",
            description="",
            type_id=None,
            team_id=prefilled_team,
            folder_id=prefilled_folder,
            is_automated=False,
        ),
        steps=[("", "")] * 3,
        errors={},
        types=types,
        teams=teams,
        folders=_folder_options(db, prefilled_team),
        form_action="/test-cases",
        heading="New test case",
        form_attrs=_case_dialog_attrs("/test-cases"),
    )
    return render(request, "test_cases/_form.html", context, user=user, page=False)


@router.post("/test-cases", response_class=HTMLResponse)
async def create_test_case(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    result = _process_submission(
        request,
        db,
        form,
        user=user,
        form_action="/test-cases",
        heading="New test case",
        form_attrs=_case_dialog_attrs("/test-cases"),
    )
    if isinstance(result, Response):
        return result
    uploads = await _validated_uploads(
        form,
        request,
        db,
        user,
        form_action="/test-cases",
        heading="New test case",
        form_attrs=_case_dialog_attrs("/test-cases"),
    )
    if isinstance(uploads, Response):
        return uploads
    case = create(
        db,
        name=result.name,
        prerequisites=result.prerequisites,
        description=result.description,
        type_id=result.type_id,
        team_id=result.team_id,
        is_automated=result.is_automated,
        folder_id=result.folder_id,
        steps=result.steps,
        author=user,
    )
    # Files are written only now: the case row exists and every other field
    # has validated, so a 400 earlier left nothing on disk (20a, section 4).
    _store_uploads(db, case, uploads, user)
    # HX-Refresh, not the redirect create answered with before iteration 22:
    # you create from the list, so being thrown onto the case costs the place
    # you were working (DECISIONS.md 2026-11-24). The flash says what happened on the
    # reload's render, and the link keeps the one thing the redirect was
    # good for a click away. The flash's text is generated — the case's name
    # stays out of the cookie (iteration 22, section 1). The refresh is the
    # whole answer, so the body is empty, the folder writes' shape.
    set_flash(request, f"TC-{case.id} created", href=f"/test-cases/{case.id}", label="View")
    return Response(status_code=204, headers={"HX-Refresh": "true"})


@dataclass
class _StoredUpload:
    """One file cleared for storage: the sanitized metadata plus the bytes."""

    filename: str
    size: int
    payload: bytes
    content_type: str


async def _validated_uploads(
    form: FormData,
    request: Request,
    db: Session,
    user: User,
    *,
    form_action: str,
    heading: str,
    form_attrs: str,
    existing_count: int = 0,
    current_case: TestCase | None = None,
) -> list[_StoredUpload] | Response:
    """The posted files, read with the streaming caps and validated.

    A 400/413 re-render on the way out, or the files ready to store. Called
    only after the case's other fields have validated (20a, section 4), so
    nothing here writes before it may.

    The count cap is per CASE, not per request (20b, section 1): update
    passes how many attachments the case already has, and the check runs
    BEFORE anything is read, so an over-cap submission writes no files.
    The message names both numbers — "too many files" in front of an
    empty-looking drop zone would be baffling. Create (existing_count 0)
    keeps the model's own cap and message; the check below only fires for
    a case that already holds files.
    """
    uploads = _named_file_parts(form)
    if (
        existing_count > 0
        and existing_count + len(uploads) > attachments_service.MAX_FILES_PER_CASE
    ):
        remaining = attachments_service.MAX_FILES_PER_CASE - existing_count
        return _render_form(
            request,
            db,
            form,
            user,
            errors={
                "files": (
                    f"This case already has {existing_count} files; "
                    f"you can add {remaining} more."
                )
            },
            form_action=form_action,
            heading=heading,
            current_case=current_case,
            form_attrs=form_attrs,
            status_code=400,
        )
    read: list[tuple[UploadFile, int, bytes | None]] = []
    total_bytes = 0
    for upload in uploads:
        # Chunked read with the per-file cap; the rule lives in
        # services/attachments, shared with the API route (21b).
        size, payload = await attachments_service.read_bounded(upload.read)
        total_bytes += size
        read.append((upload, size, payload))
        if total_bytes > attachments_service.MAX_STREAMED_FILE_BYTES:
            # Cumulative cap for a chunked request that carries no
            # Content-Length, where the middleware's ceiling cannot apply
            # (20a, section 4): the per-file cap alone does not bound ten
            # files.
            return Response(
                status_code=413,
                content="The uploaded files are too large (10 files, 10 MB each).",
                media_type="text/plain",
            )
    try:
        upload_form = AttachmentUploadForm(
            files=[{"filename": upload.filename, "size": size} for upload, size, _ in read]
        )
    except ValidationError as exc:
        return _render_form(
            request,
            db,
            form,
            user,
            errors=field_errors(exc),
            form_action=form_action,
            heading=heading,
            current_case=current_case,
            form_attrs=form_attrs,
            status_code=400,
        )
    return [
        _StoredUpload(
            # meta.filename is the sanitized name; the raw submitted one is
            # display data and stops here.
            filename=meta.filename,
            size=size,
            payload=payload,
            content_type=(upload.content_type or "application/octet-stream")[:255],
        )
        # A file over the cap never gets here: AttachmentUploadForm rejected
        # it, so the payload exists for every surviving part.
        for meta, (upload, size, payload) in zip(upload_form.files, read, strict=True)
        if payload is not None
    ]


def _store_uploads(db: Session, case: TestCase, uploads: list[_StoredUpload], user: User) -> None:
    """Write the cleared files to disk and their rows to the database.

    Shared by create and update (20b): the case row must already exist and
    every other field have validated, so a 400 earlier left nothing on disk
    (20a, section 4). No extension allow-list on purpose: the download
    route is what makes the file type not matter (20a, section 4).
    """
    written: list[str] = []
    try:
        for upload in uploads:
            stored_name = attachments_service.store(upload.payload)
            written.append(stored_name)
            db.add(
                Attachment(
                    test_case_id=case.id,
                    stored_name=stored_name,
                    # The sanitized name; the raw submitted one is display
                    # data and stopped at the form model.
                    original_filename=upload.filename,
                    size_bytes=upload.size,
                    content_type=upload.content_type,
                    uploaded_by_id=user.id,
                )
            )
        db.commit()
    except Exception:
        # Whatever was written goes back to where it came from: a failure
        # that leaves files on disk is a slow leak (20a, section 4).
        for stored_name in written:
            attachments_service.delete(stored_name)
        db.rollback()
        # The log line carries no filenames: the stored names are hex, and a
        # raw submitted name in a log is log injection (20a, section 2).
        log.exception("storing the uploaded files of a test case failed")
        raise HTTPException(
            status_code=500, detail="The uploaded files could not be stored."
        ) from None


@router.get("/test-cases/step-row", response_class=HTMLResponse)
async def step_row_fragment(request: Request, user: User = Depends(require_login)) -> HTMLResponse:
    """One blank step row for the Add step button (iteration 5b, spec.md §7).

    A fragment, not a page: rendered through the Jinja environment directly, so
    it never touches render()'s base-template path. No CSRF (a GET that changes
    nothing), no database access.

    Registered before /test-cases/{id}: FastAPI matches in registration order,
    and the literal path must not be tried as an int id (the symptom is a 422).
    """
    template = templates.env.get_template("test_cases/_step_row.html")
    # position is irrelevant here: with JavaScript on, Remove deletes the DOM
    # node and the button's value is never submitted; the display number is a
    # CSS counter, so the server does not need to know where the row lands.
    return HTMLResponse(
        template.render(action="", expected_result="", position=0, show_remove=True)
    )


@router.get("/test-cases/export.csv")
async def export_csv(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> Response:
    """The current filter as a CSV download (section 4).

    Registered before /test-cases/{case_id}: in registration order, the
    literal path must not be tried as an int id (the symptom is a 422).
    Honours the same query parameters as the list page, so what downloads
    is what is on screen. No matches is a header-row-only file with a 200,
    not a 404 and not an empty body.

    Encoded as utf-8-sig: Excel on Windows misreads plain UTF-8 and mangles
    non-ASCII characters; the BOM is what makes it open correctly.
    """
    filters = _filters_from_query(db, request.query_params)
    cases = search(
        db,
        q=filters.q,
        type_id=filters.type_id,
        team_id=filters.team_id,
        folder_id=filters.folder_id,
        unfiled=filters.unfiled,
        automated=filters.automated,
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "ID",
            "Name",
            "Type",
            "Team",
            "Automated",
            # The file matches the on-screen order (25c, section 3): Owner
            # after Automated.
            "Owner",
            "Prerequisites",
            "Description",
            "Steps",
        ]
    )
    for case in cases:
        # Steps flatten into one cell: one line per step, "n. action → expected",
        # a step with no expected result showing the action alone.
        steps = "\n".join(
            _step_line(position, step) for position, step in enumerate(case.steps, start=1)
        )
        writer.writerow(
            [
                f"TC-{case.id}",
                case.name,
                case.type.name,
                case.team.name,
                "Yes" if case.is_automated else "No",
                case.owner.username,
                case.prerequisites or "",
                case.description or "",
                steps,
            ]
        )
    filename = f"test-cases-{date.today().isoformat()}.csv"
    return Response(
        content=buffer.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _step_line(position: int, step: TestStep) -> str:
    if step.expected_result:
        return f"{position}. {step.action} → {step.expected_result}"
    return f"{position}. {step.action}"


def _case_ids(form: FormData) -> list[int]:
    """The posted case_id values as distinct ints; broken values dropped.

    A hand-built request may carry anything: a non-integer is ignored
    rather than 500ing, and duplicates collapse (a checkbox per row makes
    them impossible from the page itself).
    """
    ids: list[int] = []
    for raw in form.getlist("case_id"):
        try:
            value = int(raw)
        except ValueError:
            continue
        if value not in ids:
            ids.append(value)
    return ids


# The one-shot notice for an empty (or all-broken) selection: the dialog
# carries it (a full page in a dialog is the 16 bug) — never a confirmation
# for zero.
BULK_DELETE_EMPTY_MESSAGE = "Select at least one test case before deleting."


@router.post("/test-cases/bulk-delete", response_class=HTMLResponse)
async def bulk_delete_confirm(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> HTMLResponse:
    """Step 1 of the bulk delete: the selection becomes a confirmation
    (spec.md §7, iteration 24; the dialog since 24b — the fragment for HTMX,
    the page for a native submission).

    Registered before /test-cases/{case_id}: in registration order the
    literal path must not be tried as an int id (the symptom is a 422), the
    same rule step-row and export.csv follow.
    """
    form = await request.form()
    ids = _case_ids(form)
    is_htmx = request.headers.get("HX-Request") == "true"
    if not is_htmx:
        # spec.md §4: the web UI requires JavaScript, and a plain browser gets
        # a redirect to the list — the shape /test-cases/new and /edit use —
        # never an unstyled fallback (DECISIONS.md 2026-11-11). A selection in
        # hand changes nothing: the confirmation is a dialog's contents, and a
        # plain browser cannot open the dialog. The URL still ACCEPTS the form
        # POST (spec.md §4's kept rule) — it answers the redirect.
        return RedirectResponse(url="/test-cases", status_code=303)
    if not ids:
        # The message rides the dialog fragment: a full page here would
        # be swapped into the dialog (24b, section 3).
        return render(
            request,
            "test_cases/_bulk_delete.html",
            {"message": BULK_DELETE_EMPTY_MESSAGE},
            user=user,
            page=False,
        )
    # Count only, no names: the decision on record (DECISIONS.md 2026-11-25).
    # next goes through the shared guard (iteration 24, section 3) — and the
    # confirm step validates it again, because a confirmation can be edited
    # before it is submitted. page=False: a fragment must not pop the flash.
    return render(
        request,
        "test_cases/_bulk_delete.html",
        {"case_ids": ids, "next_path": safe_next(str(form.get("next") or ""))},
        user=user,
        page=False,
    )


@router.post("/test-cases/bulk-delete/confirm")
async def bulk_delete_execute(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    """Step 2: delete the selection (spec.md §7, iteration 24).

    Registered before /test-cases/{case_id}/delete, for the same reason as
    the step-1 route above.
    """
    form = await request.form()
    ids = _case_ids(form)
    next_path = safe_next(str(form.get("next") or ""))
    is_htmx = request.headers.get("HX-Request") == "true"
    if not ids:
        # Nothing ever offers this (the dialog's confirm form only renders
        # with at least one id), but a hand-built POST must not 500 and must
        # not delete: the dialog gets the message fragment, a plain browser
        # the redirect, like step 1.
        if is_htmx:
            return render(
                request,
                "test_cases/_bulk_delete.html",
                {"message": BULK_DELETE_EMPTY_MESSAGE},
                user=user,
                page=False,
            )
        return RedirectResponse(url=next_path, status_code=303)
    # Per case, through the single-case path: the attachment rows and FILES
    # go with them, and the commit-then-unlink ordering (20a) is preserved.
    # A case someone else deleted between the two steps is skipped, not an
    # error — and the flash counts what actually went, not what was posted.
    deleted = 0
    for case_id in ids:
        case = get(db, case_id)
        if case is None:
            continue
        delete(db, case)
        deleted += 1
    set_flash(
        request,
        "1 test case deleted" if deleted == 1 else f"{deleted} test cases deleted",
    )
    if is_htmx:
        # HX-Refresh reloads the list the dialog sits on; the flash reports
        # the count on that render. A 303 would be followed by the XHR
        # before htmx saw the header — the shape 16g fixed for the folder
        # writes — so the answer is bodiless 204, as there.
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(url=next_path, status_code=303)


def _require_case(db: Session, case_id: int):
    case = get(db, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    return case


@router.get("/test-cases/{case_id}", response_class=HTMLResponse)
async def case_detail(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    case = _require_case(db, case_id)
    return render(
        request,
        "test_cases/detail.html",
        {"case": case},
        user=user,
    )


@router.get("/test-cases/{case_id}/edit", response_class=HTMLResponse)
async def edit_test_case(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> Response:
    """The edit form — a fragment for HTMX, a redirect for a plain visit.

    Same shape as GET /test-cases/new (iteration 18), and the redirect for
    the same reason: the edit URL has been linkable since iteration 6.
    _require_case runs first, so an unknown id is a 404 either way.
    """
    case = _require_case(db, case_id)
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url=f"/test-cases/{case_id}", status_code=303)
    types, teams = _form_options(db, case)
    context = _form_context(
        base_values=dict(
            name=case.name,
            prerequisites=case.prerequisites or "",
            description=case.description or "",
            type_id=case.type_id,
            team_id=case.team_id,
            folder_id=case.folder_id,
            is_automated=case.is_automated,
        ),
        steps=[(step.action, step.expected_result or "") for step in case.steps]
        or [("", "")] * 3,  # a stepless case edits like a new one
        errors={},
        types=types,
        teams=teams,
        folders=_folder_options(db, case.team_id, case),
        form_action=f"/test-cases/{case_id}",
        heading=f"Edit TC-{case_id}",
        form_attrs=_case_dialog_attrs(f"/test-cases/{case_id}"),
        # The read-only list above the drop zone (20b, section 2); get()
        # eager-loads attachments, so this is not a per-row query.
        existing_attachments=case.attachments,
    )
    return render(request, "test_cases/_form.html", context, user=user, page=False)


@router.post("/test-cases/{case_id}", response_class=HTMLResponse)
async def update_test_case(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    case = _require_case(db, case_id)
    form = await request.form()
    result = _process_submission(
        request,
        db,
        form,
        user=user,
        form_action=f"/test-cases/{case_id}",
        heading=f"Edit TC-{case_id}",
        current_case=case,
        form_attrs=_case_dialog_attrs(f"/test-cases/{case_id}"),
    )
    if isinstance(result, Response):
        return result
    # The files ride the update the way they ride the create (20b, section 1):
    # same caps, same streaming read, same cleanup. Before 20b this route
    # never looked at the parts — the dialog already rendered the drop zone
    # (the shared partial, since 19), so a file chosen while editing was
    # accepted by the UI and silently thrown away. existing_count makes the
    # cap per case, not per request: a case with 8 may receive 2 more.
    uploads = await _validated_uploads(
        form,
        request,
        db,
        user,
        form_action=f"/test-cases/{case_id}",
        heading=f"Edit TC-{case_id}",
        form_attrs=_case_dialog_attrs(f"/test-cases/{case_id}"),
        existing_count=len(case.attachments),
        current_case=case,
    )
    if isinstance(uploads, Response):
        return uploads
    update(
        db,
        case,
        name=result.name,
        prerequisites=result.prerequisites,
        description=result.description,
        type_id=result.type_id,
        team_id=result.team_id,
        is_automated=result.is_automated,
        folder_id=result.folder_id,
        steps=result.steps,
        editor=user,
    )
    # Uploading on update ADDS; it never replaces (20b, sections 1 and 3).
    # The case row exists and every field validated, so a 400 earlier left
    # nothing on disk — the same rule as create (20a, section 4).
    _store_uploads(db, case, uploads, user)
    # HX-Refresh, not the redirect create used before iteration 22: you are
    # already on the case's detail page and want it to show the new values,
    # not be sent somewhere. The flash confirms the save on the
    # reload's render — an app that confirms a create but says nothing on
    # save is worse than one that does neither (DECISIONS.md 2026-11-24).
    set_flash(request, f"TC-{case.id} updated", href=f"/test-cases/{case.id}", label="View")
    return Response(content="", headers={"HX-Refresh": "true"})


# The inline-editable fields (spec.md §6, Inline editing). The allowlist is
# the mapping: a field not in it has no route — the 404 is the answer, and
# nothing here may look a column up by attribute name from {field}: that would
# make every model column writable from a URL, author_id and created_at
# included (25e, section 1). Each field keeps its own
# small save path because each validates differently (25e, section 2).
CELL_FIELDS = ("type_id", "team_id", "is_automated", "owner_id")

# The Automated cell's rows: two options, kept two like the other menus on
# purpose — one interaction to learn (25e, section 2).
AUTOMATED_CELL_OPTIONS = [("false", "Manual"), ("true", "Automated")]


def _cell_value(case: TestCase, field: str) -> str:
    """The case's current value for a cell, as a string: the menu marks the
    current option by comparing against it, and the comparison is by str —
    an un-coerced int id would never match."""
    if field == "is_automated":
        return "true" if case.is_automated else "false"
    if field == "type_id":
        return str(case.type_id)
    if field == "team_id":
        return str(case.team_id)
    return str(case.owner_id)


def _allow_if_current(db: Session, model: type, raw: str, current_id: int):
    """The row behind a posted id: an active row, or the case's OWN row when it
    has since been deactivated.

    The rule the dialog's form uses (iteration 8a): a case never loses its
    type or owner because someone retired the row, and a posted id for any
    other inactive row — or a broken one — is a field error, not a 500.
    """
    try:
        row_id = int(raw)
    except ValueError:
        return None
    row = db.get(model, row_id)
    if row is None or (not row.is_active and row.id != current_id):
        return None
    return row


def _owner_options(db: Session, case: TestCase) -> list[tuple[int, str]]:
    """Active users in the admin list's order (username, lowercase), plus the
    case's own owner when they have since been deactivated — the same rule the
    team picker uses (spec.md §6)."""
    options = [(u.id, u.username) for u in users_service.list_all(db) if u.is_active]
    if not any(value == case.owner_id for value, _ in options):
        owner = db.get(User, case.owner_id)
        if owner is not None:
            options.append((owner.id, f"{owner.username} (inactive)"))
    return options


def _cell_context(
    db: Session, case: TestCase, field: str, value: str, error: str | None
) -> dict[str, object]:
    """Everything the editor fragment needs, for the GET and the 400 re-render."""
    if field == "type_id":
        # The form's own rule: active types, plus the case's own deactivated
        # one, marked — the same options the edit dialog offers (8a, section 4).
        options = _form_options(db, case)[0]
    elif field == "team_id":
        # The same rule the dialog's team picker uses (25f, section 1):
        # active teams, plus the case's own deactivated one, marked.
        options = _form_options(db, case)[1]
    elif field == "owner_id":
        options = _owner_options(db, case)
    else:
        options = AUTOMATED_CELL_OPTIONS
    return {
        "case": case,
        "field": field,
        "value": value,
        "options": options,
        "error": error,
    }


def _validated_cell_value(
    db: Session, case: TestCase, field: str, raw: str
) -> tuple[object, str | None]:
    """A posted cell value, validated the way the dialog validates it, or the
    error that re-renders the editor (25e, section 4)."""
    if field == "type_id":
        if test_type := _allow_if_current(db, TestCaseType, raw, case.type_id):
            return test_type.id, None
        return None, "Choose an active type."
    if field == "is_automated":
        if raw not in ("true", "false"):
            return None, "Choose Automated or Manual."
        return raw == "true", None
    if field == "owner_id":
        if owner := _allow_if_current(db, User, raw, case.owner_id):
            return owner.id, None
        return None, "Choose an active user."
    if field == "team_id":
        if team := _allow_if_current(db, Team, raw, case.team_id):
            return team.id, None
        return None, "Choose an active team."
    return None, "Unknown cell field."



@router.get("/test-cases/{case_id}/cell/{field}", response_class=HTMLResponse)
async def cell_editor(
    request: Request,
    case_id: int,
    field: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> HTMLResponse:
    """The cell menu's options (spec.md §7, 25e⁴) — the fragment the trigger
    fetches into the popover's body on the first open (lazily: the list has
    no pagination and §2 caps it around a thousand cases, so four menus per
    row up front is a few thousand popovers for nothing). The cell is never
    a form control (spec.md §6), so there is no editor to swap in. Fragment:
    page=False, so it must not pop the flash (iteration 22)."""
    if field not in CELL_FIELDS:
        # The route does not exist for this field: a 404, not a 400 (25e, §1).
        raise HTTPException(status_code=404, detail="Not found")
    case = _require_case(db, case_id)
    # The menu's current value, as a string: the check compares by str.
    value = _cell_value(case, field)
    return render(
        request, "test_cases/_cell.html", _cell_context(db, case, field, value, None),
        user=user, page=False,
    )


@router.post("/test-cases/{case_id}/cell/{field}", response_class=HTMLResponse)
async def save_cell(
    request: Request,
    case_id: int,
    field: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> HTMLResponse:
    """Save one field (spec.md §7, 25e) and answer with the cell's wrapper
    (25e⁴): the display the row shows, plus the menu now empty. The option's
    form swaps the wrapper (outerHTML), so this one response closes the menu
    and rebinds the new trigger in the same htmx-performed swap.

    A validation failure answers the SAME wrapper at 400, with the error in
    the menu body: the options are server-rendered, so only a hand-built
    request can fail validation, and the status is part of the API, the way
    the dialogs' 400s are. The cell is untouched by the swap — nothing is
    discarded.
    """
    if field not in CELL_FIELDS:
        raise HTTPException(status_code=404, detail="Not found")
    case = _require_case(db, case_id)
    form = await request.form()
    raw = str(form.get("value", ""))
    value, error = _validated_cell_value(db, case, field, raw)
    if error is not None:
        return render(
            request,
            "test_cases/_cell_display.html",
            _cell_context(db, case, field, raw, error) | {"value": _cell_value(case, field)},
            user=user, status_code=400, page=False,
        )
    # The write goes through the service, with the editor recorded exactly as a
    # dialog save's (25e, section 4): the route owns no write of its own.
    # Captured BEFORE the write: a team change's flash names the folder that is
    # about to be cleared, which no longer exists after update_cell.
    team_moved = field == "team_id" and value != case.team_id
    cleared_folder = None
    if team_moved:
        cleared_folder = db.get(Folder, case.folder_id) if case.folder_id else None
        new_team = db.get(Team, value)
    update_cell(db, case, field=field, value=value, editor=user)
    if team_moved:
        # The one cell that answers HX-Refresh instead of the wrapper swap the
        # other three get (spec.md §6, 25f, section 2) — it reads as an
        # inconsistency, and this is why: a team change clears the folder and
        # moves the sidebar's team and folder counts, and if the list is
        # filtered by team or folder the row no longer belongs in it. More of
        # the page changed than the cell did, so the page reloads. The 204 has
        # no body to swap: the reload is the whole answer.
        # The list has no folder column, so a cleared folder is otherwise
        # invisible (25f, section 2): the flash says so, naming it.
        message = f"TC-{case.id} moved to {new_team.name}"
        if cleared_folder is not None:
            message += f", removed from {cleared_folder.name}"
        set_flash(request, message)
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    # The same macro the list row renders, so the two sides of the swap cannot
    # drift.
    return render(
        request,
        "test_cases/_cell_display.html",
        {"case": case, "field": field},
        user=user,
        page=False,
    )


@router.get("/test-cases/{case_id}/attachments/{attachment_id}")
async def download_attachment(
    case_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> Response:
    """An attachment as a download (spec.md §7, 20a section 5).

    The security crux of the feature: the file is ALWAYS
    application/octet-stream and Content-Disposition: attachment, never the
    stored content_type, never inline. Served inline, an uploaded .html or
    .svg runs as script on our own origin, with the session cookie in scope
    — the answer to anyone who later argues for `inline` to preview a
    screenshot. It is never served from the static mount either: that has no
    authentication and would serve inline.
    """
    attachment = db.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id,
            # 404 rather than a redirect: do not confirm an id exists
            # elsewhere (20a, section 5).
            Attachment.test_case_id == case_id,
        )
    )
    if attachment is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    path = attachments_service.resolve(attachment.stored_name)
    if not path.is_file():
        # The database and the disk can disagree after a restore; a missing
        # file is a 404 here, and the detail page still renders its row.
        raise HTTPException(status_code=404, detail="Attachment not found")

    filename = attachment.original_filename
    # The header is BUILT, never by interpolating the name into it: a
    # filename containing a quote or a newline can close the header and
    # inject others (response splitting) (20a, section 5). filename* is the
    # RFC 5987 percent-encoded form, with a plain ASCII filename= fallback
    # sanitised to a safe subset for anything that ignores the encoded form.
    encoded = quote(filename, safe="")
    fallback = "".join(
        ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in filename
    ) or "download"
    disposition = f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{encoded}'
    return Response(
        content=path.read_bytes(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


def _require_attachment(db: Session, case_id: int, attachment_id: int) -> Attachment:
    """An attachment that belongs to that case, or a 404.

    The same rule as the download, for the same reason: an id that belongs
    elsewhere must not be confirmed as existing (20a, section 5).
    """
    attachment = db.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id,
            Attachment.test_case_id == case_id,
        )
    )
    if attachment is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return attachment


@router.get("/test-cases/{case_id}/attachments/{attachment_id}/delete", response_class=HTMLResponse)
async def confirm_attachment_delete(
    request: Request,
    case_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> Response:
    """The delete confirmation — one deliberate click, not two accidental
    ones (20b, section 2): the folder-delete pattern, the dialog's contents
    since 24b. A plain visit to the URL follows the case-delete precedent:
    a redirect to the detail, not a 404 and not an unstyled fragment
    (DECISIONS.md 2026-11-11). A foreign attachment is a 404 either way —
    the download's rule, so an id that belongs elsewhere is not confirmed as
    existing.
    """
    case = _require_case(db, case_id)
    attachment = _require_attachment(db, case_id, attachment_id)
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url=f"/test-cases/{case_id}", status_code=303)
    # page=False: a fragment fetched between a write and the reload must not
    # pop the flash (iteration 22, section 1).
    return render(
        request,
        "test_cases/_delete_file.html",
        {"case": case, "attachment": attachment},
        user=user,
        page=False,
    )


@router.post("/test-cases/{case_id}/attachments/{attachment_id}/delete")
async def delete_attachment(
    request: Request,
    case_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    """Remove one attachment: the row, then the file (spec.md §7, 20b;
    the dialog confirmation since 24b)."""
    attachment = _require_attachment(db, case_id, attachment_id)
    stored_name = attachment.stored_name
    db.delete(attachment)
    # Commit the row deletion FIRST, then unlink — the 20a ordering: a
    # leftover file is cheap to find and delete, a missing one is not
    # recoverable (20a, §3).
    db.commit()
    attachments_service.delete(stored_name)
    # Generated text, the filename out of the cookie (iteration 22, section 1).
    set_flash(request, "File deleted")
    if request.headers.get("HX-Request") == "true":
        # The case still exists, so HX-Refresh is safe here — unlike the
        # case delete, whose own page the refresh would 404 on (24b).
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(url=f"/test-cases/{case_id}", status_code=303)


@router.get("/test-cases/{case_id}/delete", response_class=HTMLResponse)
async def confirm_delete(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
) -> Response:
    """The delete confirmation — the dialog's contents since 24b.

    The page it used to be is gone: the detail page's Delete control opens
    #dialog with hx-get, and a plain visit to the URL follows the /edit and
    /test-cases/new precedent — a redirect to the case, not a 404 and not an
    unstyled fragment (DECISIONS.md 2026-11-11). _require_case runs first, so
    an unknown id is a 404 either way.
    """
    case = _require_case(db, case_id)
    if request.headers.get("HX-Request") != "true":
        return RedirectResponse(url=f"/test-cases/{case_id}", status_code=303)
    # page=False: a fragment fetched between a write and the reload must not
    # pop the flash (iteration 22, section 1).
    return render(request, "test_cases/_delete.html", {"case": case}, user=user, page=False)


@router.post("/test-cases/{case_id}/delete")
async def delete_test_case(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    """Delete the case — the dialog's confirm since 24b; the 303 to the list
    stays for a native submission."""
    case = _require_case(db, case_id)
    delete(db, case)
    # Generated text, the case's name out of the cookie (iteration 22,
    # section 1); the toast shows on the list the user lands on.
    set_flash(request, f"TC-{case.id} deleted")
    if request.headers.get("HX-Request") == "true":
        # HX-Refresh would reload the case's own page — deleted by this very
        # request — and the user would land on the 404. HX-Location does
        # what the 303 below did: back to the list (24b).
        return Response(status_code=204, headers={"HX-Location": "/test-cases"})
    return RedirectResponse(url="/test-cases", status_code=303)


@router.post("/test-cases/{case_id}/clone")
async def clone_test_case(
    request: Request,
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    """Duplicate a case (spec.md §6 Cloning, §7).

    Reuses the shared create, not a second insert path: the step numbering
    and the author/owner defaults live there, and a clone that built its own
    row would drift from them. What it copies is the spec's list and nothing
    else: no external_id (it is unique, and it names ONE automation test —
    copying it would violate the constraint or steal the original's identity),
    no attachments (a file belongs to the case it was uploaded for), and no
    inherited author or owner — the clone is a new case created by whoever
    cloned it, so both are that user, consistent with 25c.
    """
    source = _require_case(db, case_id)
    # name is str(200): truncate the ORIGINAL, not the prefix, so a long name
    # still reads as a copy rather than failing the insert (spec.md §6).
    prefix = "Copy of "
    case = create(
        db,
        name=prefix + source.name[: 200 - len(prefix)],
        prerequisites=source.prerequisites,
        description=source.description,
        type_id=source.type_id,
        team_id=source.team_id,
        is_automated=source.is_automated,
        # The source's folder belongs to the source's team, and both are
        # copied from the same row — the "must belong to team_id" rule holds.
        folder_id=source.folder_id,
        # The relationship is ordered by position (spec.md §6), so this is
        # the display order the steps must keep.
        steps=[(step.action, step.expected_result) for step in source.steps],
        author=user,
        # external_id stays create's default (None): see the docstring.
    )
    # The flash is generated with a View link to the new case, as create does
    # (iteration 22, section 1: the case's name stays out of the cookie), and
    # the 303 lands back on the list — where the user is standing; the toast
    # carries the way to the copy.
    set_flash(request, f"TC-{case.id} cloned", href=f"/test-cases/{case.id}", label="View")
    return RedirectResponse(url="/test-cases", status_code=303)
