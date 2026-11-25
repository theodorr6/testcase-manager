"""Tests for creating a test case without JavaScript (iteration 5a, spec.md §6, §7).

Expected values come from the spec: TC-{id} display IDs, steps renumbered
contiguously 1-based, at least one step with a non-blank action, jira_key stored
as None when empty, the author recorded on create.
"""

import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase, TestStep
from app.models.test_case_type import TestCaseType
from app.models.user import User

NEW = "/test-cases/new"
CREATE = "/test-cases"
HX = {"HX-Request": "true"}
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _post_form(
    authed_client: TestClient, db_session: Session, headers: dict | None = None, **overrides
):
    """POST a valid form to /test-cases, applying overrides over the defaults.

    headers goes on the request, not the form: the one-behaviour create
    (iteration 18) must answer the same with and without HX-Request.
    """
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    team = db_session.scalars(select(Team)).first()
    assert team is not None
    data: dict = {
        "csrf_token": _csrf(authed_client.get(NEW, headers=HX).text),
        "name": "Login rejects a wrong password",
        "prerequisites": "",
        "description": "The login page is open in a browser",
        "type_id": str(types["Smoke"].id),
        "team_id": str(team.id),
        "jira_key": "QA-3003",
        "step_action": ["Enter a wrong password", "Click Sign in"],
        "step_expected_result": ["", "An error message appears"],
    }
    data.update(overrides)
    return authed_client.post(CREATE, data=data, headers=headers or {})


def _submit(authed_client: TestClient, db_session: Session, **overrides) -> None:
    """Submit and ignore the response; callers assert against the database."""
    _post_form(authed_client, db_session, **overrides)


@pytest.fixture
def team(db_session: Session) -> Team:
    t = Team(name="Payments")
    db_session.add(t)
    db_session.commit()
    return t


def _created(db_session: Session) -> list[TestCase]:
    return list(db_session.scalars(select(TestCase)).all())


# --- GET /test-cases/new -------------------------------------------------------


def test_new_form_requires_login(client: TestClient) -> None:
    response = client.get(NEW)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_new_without_hx_request_redirects_to_the_list(
    authed_client: TestClient, db_session: Session
) -> None:
    # A plain (bookmarked) visit to /test-cases/new lands on the list rather
    # than 404ing like GET /folders: the URL has been the normal way in since
    # iteration 5 (DECISIONS.md 2026-11-11), and a list is a better answer
    # to a bookmark than a dead end.
    response = authed_client.get(NEW)
    assert response.status_code == 303
    assert response.headers["location"] == "/test-cases"


def test_new_with_hx_request_returns_the_form_partial(authed_client: TestClient) -> None:
    # The dialog's content: a fragment, not a page — no <html, no nav — and a
    # form that posts itself into the dialog, CSRF included.
    response = authed_client.get(NEW, headers=HX)
    assert response.status_code == 200
    html = response.text
    assert "<html" not in html
    assert "<nav" not in html
    assert '<form method="post" action="/test-cases"' in html
    assert 'hx-post="/test-cases"' in html
    assert 'hx-target="#case-dialog"' in html
    assert 'name="csrf_token"' in html
    # 25a: the × travels with the fragment (a static child of the swap
    # target would be wiped), and closes through requestClose(), not
    # close() — the guard must not be skippable.
    assert 'aria-label="Close"' in html
    assert ".close()" not in html


def test_new_form_renders_three_blank_step_rows(authed_client: TestClient) -> None:
    response = authed_client.get(NEW, headers=HX)
    assert response.status_code == 200
    assert response.text.count('name="step_action"') == 3
    assert response.text.count('name="step_expected_result"') == 3


# --- pre-fill from the sidebar (iteration 18, section 4) -------------------------


def test_new_prefills_team_and_folder_from_the_query(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    folder = Folder(name="Login flow", team_id=team.id)
    db_session.add(folder)
    db_session.commit()
    html = authed_client.get(
        NEW, headers=HX, params={"team_id": str(team.id), "folder_id": str(folder.id)}
    ).text
    assert f'<option value="{team.id}" selected>' in html
    assert f'<option value="{folder.id}" selected>' in html


def test_new_ignores_a_folder_from_another_team(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # A hand-edited URL with a mismatched pair degrades the way the list
    # filters do: the folder part is dropped, not an error (iteration 7).
    other = Team(name="Other group")
    db_session.add(other)
    db_session.commit()
    foreign = Folder(name="Foreign", team_id=other.id)
    db_session.add(foreign)
    db_session.commit()
    html = authed_client.get(
        NEW, headers=HX, params={"team_id": str(team.id), "folder_id": str(foreign.id)}
    ).text
    assert f'<option value="{team.id}" selected>' in html
    # Only the selected team's folders are offered at all (checked on the
    # folder select alone: a type option may share the id).
    folder_select = re.search(r'<select name="folder_id".*?</select>', html, re.S).group(0)
    assert f'<option value="{foreign.id}"' not in folder_select


def test_new_folder_id_none_selects_no_folder(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # "none" is the Unfiled sentinel (11b): no folder, not an error.
    folder = Folder(name="Unpicked", team_id=team.id)
    db_session.add(folder)
    db_session.commit()
    html = authed_client.get(
        NEW, headers=HX, params={"team_id": str(team.id), "folder_id": "none"}
    ).text
    folder_select = re.search(r'<select name="folder_id".*?</select>', html, re.S)
    assert folder_select and "selected" not in folder_select.group(0)
    assert f'<option value="{team.id}" selected>' in html


def test_new_unknown_team_selects_none(authed_client: TestClient, db_session: Session) -> None:
    team = Team(name="Known team")
    db_session.add(team)
    db_session.commit()
    html = authed_client.get(NEW, headers=HX, params={"team_id": "999999"}).text
    team_select = re.search(r'<select name="team_id".*?</select>', html, re.S)
    assert team_select, "the active team's option must still be offered"
    assert "selected" not in team_select.group(0)


def test_new_inactive_team_falls_back_to_no_selection(
    authed_client: TestClient, db_session: Session
) -> None:
    dormant = Team(name="Dormant group", is_active=False)
    db_session.add(dormant)
    db_session.commit()
    html = authed_client.get(NEW, headers=HX, params={"team_id": str(dormant.id)}).text
    team_select = re.search(r'<select name="team_id".*?</select>', html, re.S)
    assert team_select
    assert "selected" not in team_select.group(0)


# --- create --------------------------------------------------------------------


def test_valid_submission_creates_case_and_refreshes(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    response = _post_form(authed_client, db_session)
    cases = _created(db_session)
    assert len(cases) == 1
    case = cases[0]
    # HX-Refresh with a flash, not the HX-Redirect create answered with
    # before iteration 22: you create from the list, so the reload stays
    # there and the toast links to the new case (DECISIONS.md 2026-11-24).
    # The refresh is the whole answer, so the body is empty.
    assert response.headers["HX-Refresh"] == "true"
    assert "HX-Redirect" not in response.headers
    assert response.text == ""
    assert case.name == "Login rejects a wrong password"
    assert case.description == "The login page is open in a browser"
    assert case.prerequisites is None
    assert case.jira_key == "QA-3003"
    assert case.type_id == types["Smoke"].id
    assert case.team_id == team.id


def test_author_owner_and_updated_by_are_the_signed_in_user(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # authed_client signs in as the user it creates itself; the `user` fixture
    # would collide on its username, so look the signed-in row up directly.
    _submit(authed_client, db_session)
    (case,) = _created(db_session)
    (owner,) = db_session.scalars(select(User)).all()
    assert case.author_id == owner.id
    # A new case is owned by whoever created it (spec.md §6), with no form
    # field for it: the dialog does not ask (25c, section 2).
    assert case.owner_id == owner.id
    assert case.updated_by_id == owner.id


def test_is_automated_absent_stores_false(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(authed_client, db_session)
    (case,) = _created(db_session)
    assert case.is_automated is False


def test_is_automated_present_stores_true(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(authed_client, db_session, is_automated="on")
    (case,) = _created(db_session)
    assert case.is_automated is True


def test_empty_jira_key_stores_none(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(authed_client, db_session, jira_key="")
    (case,) = _created(db_session)
    assert case.jira_key is None


def test_blank_expected_result_stores_none(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # spec.md §6: expected_result is nullable. "" and None are two
    # representations of nothing, and IS NULL must find the blank ones.
    _submit(
        authed_client,
        db_session,
        step_action=["Enter a wrong password", "Click Sign in"],
        step_expected_result=["", "An error message appears"],
    )
    (case,) = _created(db_session)
    steps = sorted(case.steps, key=lambda step: step.position)
    assert steps[0].expected_result is None
    assert steps[1].expected_result == "An error message appears"


def test_whitespace_only_expected_result_stores_none(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # Same empty-vs-null split as the blank case: "  " must not survive as a value.
    _submit(
        authed_client,
        db_session,
        step_action=["Enter a wrong password", "Click Sign in"],
        step_expected_result=["   ", "An error message appears"],
    )
    (case,) = _created(db_session)
    steps = sorted(case.steps, key=lambda step: step.position)
    assert steps[0].expected_result is None


def test_action_is_stripped_before_storing(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(
        authed_client,
        db_session,
        step_action=["  Enter a wrong password  ", "Click Sign in"],
        step_expected_result=["", "An error message appears"],
    )
    (case,) = _created(db_session)
    steps = sorted(case.steps, key=lambda step: step.position)
    assert steps[0].action == "Enter a wrong password"


def test_implicit_submission_without_action_field_creates_case(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # A browser's implicit submission (Enter in a field) sends no `action`
    # field. That must mean Save, never Add step or Remove (iteration 5b,
    # carry-over a).
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    response = authed_client.post(
        CREATE,
        data={
            "csrf_token": _csrf(authed_client.get(NEW, headers=HX).text),
            "name": "Saved by pressing Enter",
            "type_id": str(types["Smoke"].id),
            "team_id": str(team.id),
            "step_action": ["Do something"],
            "step_expected_result": ["Something happens"],
        },
    )
    (case,) = _created(db_session)
    # The toast's refresh, not a redirect (iteration 22).
    assert response.headers["HX-Refresh"] == "true"
    assert "HX-Redirect" not in response.headers
    assert response.text == ""
    assert case.name == "Saved by pressing Enter"
    assert len(case.steps) == 1


# --- steps -----------------------------------------------------------------------


def test_steps_stored_with_positions_1_2_3_in_submitted_order(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(
        authed_client,
        db_session,
        step_action=["Open the login page", "Enter a wrong password", "Click Sign in"],
        step_expected_result=["The form is shown", "No error yet", "An error message appears"],
    )
    (case,) = _created(db_session)
    steps: list[TestStep] = sorted(case.steps, key=lambda step: step.position)
    assert [step.position for step in steps] == [1, 2, 3]
    assert [(step.action, step.expected_result) for step in steps] == [
        ("Open the login page", "The form is shown"),
        ("Enter a wrong password", "No error yet"),
        ("Click Sign in", "An error message appears"),
    ]


def test_blank_action_row_is_dropped_and_survivors_renumbered(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _submit(
        authed_client,
        db_session,
        step_action=["Enter a wrong password", "", "Click Sign in"],
        step_expected_result=["", "An orphaned expectation", "An error message appears"],
    )
    (case,) = _created(db_session)
    steps = sorted(case.steps, key=lambda step: step.position)
    # Not 1 and 3: the gap would break the contiguous-position rule (spec.md §6).
    assert [step.position for step in steps] == [1, 2]
    assert [step.action for step in steps] == ["Enter a wrong password", "Click Sign in"]
    # The orphaned expectation died with its blank row.
    assert all(step.expected_result != "An orphaned expectation" for step in steps)


def test_all_steps_blank_renders_error_and_creates_nothing(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response = _post_form(
        authed_client,
        db_session,
        step_action=["", ""],
        step_expected_result=["", ""],
    )
    assert response.status_code == 400
    assert "step" in response.text.lower()
    assert _created(db_session) == []


# --- iteration 17: the step rows are a four-column grid ----------------------------

STEP_GRID = "md:grid-cols-[1.25rem_minmax(0,1fr)_minmax(0,1fr)_5.5rem]"


class _StepRowCells(HTMLParser):
    """Counts the direct children of every [data-step-row] div."""

    def __init__(self) -> None:
        super().__init__()
        self.depth = 0
        self.counts: list[int] = []
        self.current = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "div" and "data-step-row" in dict(attrs):
            assert self.depth == 0, "nested step rows are not a thing"
            self.depth, self.current = 1, 0
        elif self.depth == 1:
            self.current += 1
            if tag == "div":
                self.depth += 1  # the empty button cell

    def handle_endtag(self, tag: str) -> None:
        if self.depth and tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.counts.append(self.current)


def _cell_counts(html: str) -> list[int]:
    parser = _StepRowCells()
    parser.feed(html)
    return parser.counts



def test_both_step_fields_are_textareas_with_aria_labels(authed_client: TestClient) -> None:
    # step_action used to be an <input>: one line of action and a placeholder
    # that sat lower than its textarea neighbour. Both are textareas now, and
    # the aria-labels replace <label>s, whose ids are duplicated across rows.
    html = authed_client.get(NEW, headers=HX).text
    assert '<input type="text" name="step_action"' not in html
    assert html.count('<textarea name="step_action"') == 3
    assert html.count('<textarea name="step_expected_result"') == 3
    assert html.count('aria-label="Step action"') == 3
    assert html.count('aria-label="Step expected result"') == 3


class _StepRowButtonParent(HTMLParser):
    """Records each Remove button's parent element (tag, attrs)."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, dict]] = []
        self.parents: list[tuple[str, dict]] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = dict(attrs)
        if (
            tag == "button"
            and (a.get("value") or "").startswith("remove_step_")
            and self.stack  # the button always sits inside the row div
        ):
            self.parents.append(self.stack[-1])
        self.stack.append((tag, a))

    def handle_endtag(self, tag: str) -> None:
        # Pop down to the matching open tag; tolerates parser drift.
        while self.stack and self.stack[-1][0] != tag:
            self.stack.pop()
        if self.stack:
            self.stack.pop()


def test_remove_button_is_wrapped_in_a_plain_div_cell(authed_client: TestClient) -> None:
    # A button that is a direct child of the row grid is sized to the cell:
    # align-items and justify-items are stretch by default, so it fills the
    # 5.5rem column and the row's height. The plain <div> is the grid cell;
    # the button inside it is content-sized, like Add step (iteration 17 fix).
    html = authed_client.get(NEW, headers=HX).text
    parser = _StepRowButtonParent()
    parser.feed(html)
    assert [tag for tag, _ in parser.parents] == ["div"] * 3
    for _, attrs in parser.parents:
        assert "data-step-row" not in attrs  # not the grid itself
        assert "class" not in attrs  # a plain div, no classes needed


def test_new_form_rows_have_four_cells(authed_client: TestClient) -> None:
    # Number, action, expected, button — even the rows that carry a Remove
    # button, so a row with one and a row without keep the same template.
    assert _cell_counts(authed_client.get(NEW, headers=HX).text) == [4, 4, 4]


def test_single_row_form_renders_the_empty_button_cell(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # With nothing to remove the fourth cell must still be there: an auto
    # column would collapse and the two fields would stretch back into the
    # button's space (iteration 17, the original bug).
    _post_form(
        authed_client,
        db_session,
        step_action=["Open the login page"],
        step_expected_result=["The form is shown"],
    )
    (case,) = _created(db_session)
    html = authed_client.get(f"/test-cases/{case.id}/edit", headers=HX).text
    assert _cell_counts(html) == [4]
    assert 'value="remove_step_"' not in html


def test_column_header_shares_the_rows_grid_and_hides_below_md(
    authed_client: TestClient,
) -> None:
    html = authed_client.get(NEW, headers=HX).text
    # The header and the three rows are the only users of the template, and
    # the header is the only one of them that is hidden below md (there the
    # rows stack, and a two-column header would be a lie).
    # <div[^>]*: the rows carry data-step-row before their class attribute.
    grid_divs = re.findall(r'<div[^>]*class="([^"]*' + re.escape(STEP_GRID) + r'[^"]*)"', html)
    assert len(grid_divs) == 4
    (header_class,) = [classes for classes in grid_divs if "hidden" in classes]
    header = re.search(r'<div class="' + re.escape(header_class) + r'">(.*?)</div>', html, re.S)
    assert header
    assert ">Action</span>" in header.group(1)
    assert ">Expected result</span>" in header.group(1)
    # Plain text, not <label>: the field ids repeat on every row, so a label
    # would point at whichever row the browser picked first.
    assert "<label" not in header.group(1)


def test_step_action_newline_round_trips_create_edit_and_detail(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # A textarea action may wrap; the newline must survive storage, the edit
    # form and the detail page (whitespace-pre-line is what renders it).
    _post_form(
        authed_client,
        db_session,
        step_action=["Open Settings → Privacy\ntap Clear data"],
        step_expected_result=["It closes"],
    )
    (case,) = _created(db_session)
    (step,) = case.steps
    assert step.action == "Open Settings → Privacy\ntap Clear data"

    edit = authed_client.get(f"/test-cases/{case.id}/edit", headers=HX).text
    assert ">Open Settings → Privacy\ntap Clear data</textarea>" in edit

    detail = authed_client.get(f"/test-cases/{case.id}").text
    assert len(re.findall(r'<td class="[^"]*whitespace-pre-line[^"]*">', detail)) >= 2
    assert "Open Settings → Privacy" in detail
    assert "tap Clear data" in detail


# --- re-render on validation error -------------------------------------------------


def test_missing_name_preserves_other_submitted_values(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response = _post_form(
        authed_client,
        db_session,
        name="   ",
        step_action=["Open the login page"],
        step_expected_result=["The form is shown"],
    )
    assert response.status_code == 400
    assert "name" in response.text.lower()
    # The form must come back filled, not emptied: a silent wipe is the bug.
    assert "The login page is open in a browser" in response.text
    assert ">Open the login page</textarea>" in response.text
    # The 400 re-renders the partial for the dialog to swap in place: no page
    # chrome in it.
    assert "<html" not in response.text
    assert _created(db_session) == []


def test_create_is_one_behaviour_with_and_without_hx(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # POST /test-cases has no branch on HX-Request: the 400-with-partial
    # answer is the API, and a plain client gets the same fragment.
    for headers in (None, HX):
        response = _post_form(
            authed_client,
            db_session,
            headers=headers,
            name="   ",
            step_action=["Open the login page"],
            step_expected_result=["The form is shown"],
        )
        assert response.status_code == 400
        assert "<html" not in response.text
    assert _created(db_session) == []


def test_deactivated_type_renders_error_and_creates_nothing(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    types["Smoke"].is_active = False
    db_session.commit()
    response = _post_form(authed_client, db_session)
    assert response.status_code == 400
    assert "type" in response.text.lower()
    assert _created(db_session) == []


def test_empty_type_select_renders_error_not_500(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # A select with nothing chosen posts an empty string; int() on it would
    # have been a 500. It must land on the field as a validation error.
    response = _post_form(authed_client, db_session, type_id="", team_id="")
    assert response.status_code == 400
    assert "Type is required." in response.text
    assert _created(db_session) == []


# --- CSRF ---------------------------------------------------------------------------


def test_post_without_csrf_returns_403_and_creates_nothing(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    team_row = db_session.scalars(select(Team)).first()
    response = authed_client.post(
        CREATE,
        data={
            "name": "No token",
            "type_id": str(types["Smoke"].id),
            "team_id": str(team_row.id),
            "step_action": ["Do something"],
            "step_expected_result": ["Something"],
        },
    )
    assert response.status_code == 403
    assert _created(db_session) == []


# --- add step / remove step (no JavaScript) ---------------------------------------------


def test_add_step_rerenders_with_one_more_row_preserving_values(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response = _post_form(
        authed_client,
        db_session,
        action="add_step",
        name="Half-typed case",
        step_action=["Enter a wrong password", "Click Sign in", "Partly typed"],
        step_expected_result=["", "An error message appears", ""],
    )
    assert response.status_code == 200
    assert response.text.count('name="step_action"') == 4
    assert 'value="Half-typed case"' in response.text
    # The step fields are textareas since iteration 17: the value is content, not an attribute.
    assert ">Partly typed</textarea>" in response.text
    assert _created(db_session) == []


def test_remove_step_rerenders_without_that_row(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response = _post_form(
        authed_client,
        db_session,
        action="remove_step_2",
        name="Three rows",
        step_action=["First row", "To be removed", "Third row"],
        step_expected_result=["one", "two", "three"],
    )
    assert response.status_code == 200
    html = response.text
    assert html.count('name="step_action"') == 2
    assert ">First row</textarea>" in html
    assert "To be removed" not in html
    assert ">Third row</textarea>" in html
    assert _created(db_session) == []


def test_single_row_form_offers_no_remove_button(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # Two rows, remove one; the remaining single row must not offer Remove.
    response = _post_form(
        authed_client,
        db_session,
        action="remove_step_2",
        step_action=["Only row", "Spare row"],
        step_expected_result=["", ""],
    )
    assert response.status_code == 200
    assert response.text.count('name="step_action"') == 1
    assert "remove_step_" not in response.text
    assert "add_step" in response.text


def test_add_step_and_remove_buttons_skip_browser_validation(authed_client: TestClient) -> None:
    # Iteration 7, carry-over a: these buttons do not save, so they must not
    # run the form's constraint validation (the required Name field blocked
    # them with JavaScript disabled). Weak test — it asserts the attribute,
    # not the browser behaviour; the real check is manual. Moved here from
    # test_test_cases.py (iteration 8a, carry-over b): it exercises the form
    # page, and the other file covers the list.
    html = authed_client.get(NEW, headers=HX).text
    add = re.search(r'<button[^>]*value="add_step"[^>]*>', html)
    assert add, "Add step button missing"
    assert "formnovalidate" in add.group(0)
    removes = re.findall(r'<button[^>]*value="remove_step_\d+"[^>]*>', html)
    assert len(removes) == 3
    assert all("formnovalidate" in row for row in removes)


# --- iteration 5b: HTMX layer -------------------------------------------------------

STEP_ROW = "/test-cases/step-row"


def test_step_row_endpoint_requires_login(client: TestClient) -> None:
    response = client.get(STEP_ROW)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_step_row_endpoint_returns_a_fragment(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response = authed_client.get(STEP_ROW)
    assert response.status_code == 200
    html = response.text
    assert html.count('name="step_action"') == 1
    assert html.count('name="step_expected_result"') == 1
    # A fragment, not a page: inheriting base.html is the bug this catches.
    assert "<html" not in html
    assert "<body" not in html


def test_form_partial_wires_add_step(authed_client: TestClient) -> None:
    html = authed_client.get(NEW, headers=HX).text
    assert 'hx-get="/test-cases/step-row"' in html
    assert 'hx-swap="beforeend"' in html


def test_detail_page_serves_vendored_htmx(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    # The fragment has no <head>: the htmx script is the page's business,
    # and the edit fragment's page is the detail page (iteration 19).
    _submit(authed_client, db_session)
    (case,) = _created(db_session)
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert 'src="/static/js/htmx.min.js"' in html
    assert "cdn" not in html.lower()


# --- the dialog and the list page's button (iteration 18, section 2) --------------


def test_list_page_button_opens_the_case_dialog(
    authed_client: TestClient, db_session: Session
) -> None:
    html = authed_client.get("/test-cases").text
    match = re.search(
        r'<button[^>]*hx-get="/test-cases/new"[^>]*>\s*New test case\s*</button>', html
    )
    assert match, "the New test case button is gone or lost its hx-get"
    assert 'hx-target="#case-dialog"' in match.group(0)


def test_list_page_button_carries_the_sidebar_selection(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    html = authed_client.get("/test-cases", params={"team_id": str(team.id)}).text
    assert f'hx-get="/test-cases/new?team_id={team.id}"' in html


def test_list_page_button_carries_the_unfiled_sentinel(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    html = authed_client.get(
        "/test-cases", params={"team_id": str(team.id), "folder_id": "none"}
    ).text
    # &amp;: Jinja escapes the attribute; the browser decodes it back to &.
    assert f'hx-get="/test-cases/new?team_id={team.id}&amp;folder_id=none"' in html


def test_base_carries_the_case_dialog(authed_client: TestClient) -> None:
    html = authed_client.get("/test-cases").text
    # .*? up to ></dialog>: [^>]* cannot span the oncancel handler, whose
    # arrow functions contain > of their own.
    match = re.search(r'<dialog id="case-dialog".*?></dialog>', html, re.S)
    assert match, "no case dialog in base.html"
    tag = match.group(0)
    # The dialog must not scroll: Save and Cancel stay visible, and only the
    # steps area scrolls (the max-h-64 is on [data-steps] in the form).
    assert "max-h-[90vh]" in tag
    assert "overflow" not in tag
    # Escape and Cancel prompt only on a change: the cancel-event intercept
    # compares the current form against the snapshot taken when the dialog
    # opened (iteration 19 — the old "any field non-empty" rule would have
    # prompted on every edit close, populated or not).
    assert "oncancel" in tag
    assert "this.dataset.formSnapshot" in tag
    # The guard from the showModal fix: inner swaps (step rows, folder
    # options) bubble their after-swap to the dialog, and it must be a no-op.
    # The snapshot is taken in the same !this.open branch (iteration 19):
    # the 400 re-render swaps a form into an already-open dialog, and
    # re-snapshotting there would record unsaved work as the baseline.
    assert "if (!this.open) {" in tag
    assert "this.showModal()" in tag
    # 25a: everything that closes the dialog — Escape, Cancel, the × — goes
    # through requestClose(), never close(): close() bypasses the cancel
    # guard and would discard unsaved work. The closing flag lets the
    # re-fired cancel pass through without re-prompting.
    assert "this.requestClose()" in tag
    assert ".close()" not in tag
    assert "this.dataset.closing" in tag
    # The dirty-check string is built by one named helper in base.html
    # (19-fix): the oncancel and the after-swap snapshot both call it,
    # and neither inlines its own copy — a second copy would drift and
    # the guard would misbehave silently (an added-but-untouched step
    # row prompts on Escape).
    assert tag.count("caseFormState(f)") >= 2
    assert "FormData" not in tag


def test_base_defines_the_form_state_helper_once(authed_client: TestClient) -> None:
    html = authed_client.get("/test-cases").text
    # Exactly one definition, in an inline <script> (the app serves no
    # CSP; a strict one would already break the existing inline handlers).
    assert html.count("function caseFormState(f)") == 1
    # The htmx script tag has a src, so a bare <script> is the inline one.
    match = re.search(r"<script>(.*?)</script>", html, re.S)
    assert match, "the helper's inline <script> is gone"
    body = match.group(1)
    assert "function caseFormState(f)" in body
    # The rule: entries whose value is empty after trimming are omitted
    # from the string, on both sides of the comparison.
    assert ".trim()" in body
