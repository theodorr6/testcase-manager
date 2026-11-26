"""Tests for detail view, edit and delete of a test case (iteration 6, spec.md §6, §7).

Expected values come from the spec: TC-{id} display IDs, steps renumbered
contiguously 1-based on every save, updated_by set on update while the author
is kept, and deleting a case deletes its steps.
"""

import re
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase, TestStep
from app.models.test_case_type import TestCaseType
from app.models.user import User

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')

# The edit form is the dialog's content (iteration 19): plain GETs redirect,
# the fragment answers only to HX-Request.
HX = {"HX-Request": "true"}


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


@pytest.fixture
def stepped_case(db_session: Session, test_cases: list[TestCase]) -> TestCase:
    """The fixture's manual Smoke/Identity case, given prerequisites and steps."""
    case = test_cases[1]
    case.prerequisites = "A signed-out browser is open"
    case.steps = [
        TestStep(position=1, action="Open the login page", expected_result="The form is shown"),
        TestStep(position=2, action="Enter a wrong password", expected_result=None),
        TestStep(position=3, action="Click Sign in", expected_result="An error message appears"),
    ]
    db_session.commit()
    return case


def _signed_in_user(db_session: Session) -> User:
    """The user authed_client signed in as (distinct from the fixture's author)."""
    user = db_session.scalars(select(User).where(User.username == "qa_lead")).one()
    return user


def _update_form(case: TestCase, **overrides) -> dict:
    """A valid update submission for the case's current values, with overrides."""
    data: dict = {
        "name": case.name,
        "prerequisites": case.prerequisites or "",
        "description": case.description or "",
        "type_id": str(case.type_id),
        "team_id": str(case.team_id),
        "step_action": [step.action for step in case.steps],
        "step_expected_result": [step.expected_result or "" for step in case.steps],
    }
    if case.is_automated:
        data["is_automated"] = "on"
    data.update(overrides)
    return data


def _update(authed_client: TestClient, case: TestCase, **overrides) -> None:
    """POST a valid update; callers assert against the database."""
    url = f"/test-cases/{case.id}"
    data = _update_form(case, **overrides)
    data["csrf_token"] = _csrf(authed_client.get(f"{url}/edit", headers=HX).text)
    response = authed_client.post(url, data=data)
    # HX-Refresh, not the 303 the page had (iteration 19): the detail page
    # is already on screen and reloads to show the new values; no body.
    assert response.status_code == 200, f"update failed: {response.status_code}"
    assert response.headers["HX-Refresh"] == "true"
    assert response.text == ""


# --- access -----------------------------------------------------------------


def test_detail_edit_delete_require_login(client: TestClient, stepped_case: TestCase) -> None:
    for path in (
        f"/test-cases/{stepped_case.id}",
        f"/test-cases/{stepped_case.id}/edit",
        f"/test-cases/{stepped_case.id}/delete",
    ):
        response = client.get(path)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_unknown_id_returns_404(authed_client: TestClient) -> None:
    for path in ("/test-cases/999999", "/test-cases/999999/edit", "/test-cases/999999/delete"):
        assert authed_client.get(path).status_code == 404


# --- detail view --------------------------------------------------------------


def test_detail_edit_button_opens_the_case_dialog(
    authed_client: TestClient, stepped_case: TestCase
) -> None:
    # The trigger: a button with hx-get, the list page's New pattern — the
    # link that navigated to the edit page is gone (iteration 19, section 5).
    html = authed_client.get(f"/test-cases/{stepped_case.id}").text
    match = re.search(
        rf'<button[^>]*hx-get="/test-cases/{stepped_case.id}/edit"[^>]*>\s*Edit\s*</button>', html
    )
    assert match, "the Edit button is gone or lost its hx-get"
    assert 'hx-target="#case-dialog"' in match.group(0)


def test_detail_shows_fields_labels_steps_and_author(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    html = authed_client.get(f"/test-cases/{stepped_case.id}").text
    assert f"TC-{stepped_case.id} — {stepped_case.name}" in html
    # Labels as badges: type, team, and the Automated flag (Manual here).
    assert "Smoke" in html
    assert "Identity" in html
    assert "Manual" in html
    assert "Automated" not in html
    # All steps, in order.
    steps = [step for step in stepped_case.steps]
    positions = [html.find(step.action) for step in steps]
    assert all(position >= 0 for position in positions), "every step action must render"
    assert positions == sorted(positions)
    # Footer: who created it, and who owns it — labelled, because a second
    # unlabelled name next to two others would not say which is which
    # (25c, section 3).
    (author,) = db_session.scalars(select(User).where(User.username == "author")).all()
    assert author.username in html
    assert f"Owned by {author.username}" in html


def test_detail_still_serves_vendored_htmx(
    authed_client: TestClient, stepped_case: TestCase
) -> None:
    # The fragment has no <head>: the htmx script is the page's business, and
    # the page is the detail page now that edit is the dialog's content
    # (iteration 19).
    html = authed_client.get(f"/test-cases/{stepped_case.id}").text
    assert 'src="/static/js/htmx.min.js"' in html
    assert "cdn" not in html.lower()


def test_detail_empty_prerequisites_and_description_are_not_bare_blank(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    case.prerequisites = None
    case.description = None
    db_session.commit()
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert "Prerequisites" in html
    assert "Description" in html


# --- edit form ------------------------------------------------------------------


def test_edit_without_hx_request_redirects_to_the_detail(
    authed_client: TestClient, stepped_case: TestCase
) -> None:
    # The edit URL has been linkable since iteration 6 (DECISIONS.md
    # 2026-11-11, the create case): a plain visit lands on the case, not a 404.
    response = authed_client.get(f"/test-cases/{stepped_case.id}/edit")
    assert response.status_code == 303
    assert response.headers["location"] == f"/test-cases/{stepped_case.id}"


def test_edit_form_populated_with_current_selections(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    html = authed_client.get(f"/test-cases/{stepped_case.id}/edit", headers=HX).text
    # The dialog's content: a fragment, not a page — and the form posts
    # itself into #case-dialog, the edit URL this time (iteration 19).
    assert "<html" not in html
    assert "<nav" not in html
    assert f' hx-post="/test-cases/{stepped_case.id}"' in html
    assert 'hx-target="#case-dialog"' in html
    assert f'action="/test-cases/{stepped_case.id}"' in html
    assert f'value="{stepped_case.name}"' in html
    # Textareas carry their value as content, not as a value attribute.
    assert "A signed-out browser is open" in html
    # The current type and team must carry the selected attribute — the
    # string-coercion fix from iteration 2 exists for this.
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    assert f'value="{types["Smoke"].id}" selected' in html
    for other in ("Sanity", "Regression"):
        assert f'value="{types[other].id}" selected' not in html
    teams = {t.name: t for t in db_session.scalars(select(Team)).all()}
    assert f'value="{teams["Identity"].id}" selected' in html
    assert f'value="{teams["Payments"].id}" selected' not in html
    # Steps come back too (textarea content since iteration 17, not an input value).
    assert ">Enter a wrong password</textarea>" in html
    assert html.count('name="step_action"') == 3


def test_edit_form_of_case_with_no_steps_renders_rows(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # No steps stored: the form still offers the same three blank rows as new.
    html = authed_client.get(f"/test-cases/{test_cases[0].id}/edit", headers=HX).text
    assert html.count('name="step_action"') == 3


# --- update ----------------------------------------------------------------------


def test_valid_update_changes_fields(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    teams = {t.name: t for t in db_session.scalars(select(Team)).all()}
    response = authed_client.post(
        f"/test-cases/{stepped_case.id}",
        data=_update_form(
            stepped_case,
            name="Renamed at the keyboard",
            team_id=str(teams["Payments"].id),
        )
        | {
            "csrf_token": _csrf(
                authed_client.get(
                    f"/test-cases/{stepped_case.id}/edit", headers=HX
                ).text
            )
        },
    )
    # HX-Refresh, not the HX-Redirect create uses: you are already on the
    # detail page and want it to show the new values, not be sent somewhere.
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"
    assert response.text == ""

    db_session.expire_all()
    assert stepped_case.name == "Renamed at the keyboard"
    assert stepped_case.team_id == teams["Payments"].id


def test_update_clears_the_folder_when_the_team_moves(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    """25f: the rule the inline team cell and the dialog share. The dialog
    may post a folder that belongs to the NEW team — it passes the
    "belongs to the team" check — and the team still moved, so the folder is
    wrong either way. The condition must compare against the team the case
    STILL HAS: the assignment-order bug this pins made it dead, and the
    folder would have survived the team change."""
    teams = {t.name: t for t in db_session.scalars(select(Team)).all()}
    target = teams["Payments"]
    assert stepped_case.team_id != target.id
    folder = Folder(name="New-team folder", team_id=target.id)
    db_session.add(folder)
    db_session.flush()
    db_session.commit()

    _update(
        authed_client,
        stepped_case,
        team_id=str(target.id),
        folder_id=str(folder.id),
    )

    db_session.expire_all()
    assert stepped_case.team_id == target.id
    assert stepped_case.folder_id is None


def test_update_sets_updated_by_and_keeps_author_and_owner(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    author = db_session.get(User, stepped_case.author_id)
    editor = _signed_in_user(db_session)
    assert author.id != editor.id, "the assertion needs two distinguishable users"

    # Edited by the OTHER user on purpose: that is the case that would catch
    # an update that quietly re-owns the case on save (25c, section 2).
    _update(authed_client, stepped_case, name="Edited by the second user")

    db_session.expire_all()
    assert stepped_case.author_id == author.id
    assert stepped_case.owner_id == author.id
    assert stepped_case.updated_by_id == editor.id


def test_update_moves_updated_at_but_not_created_at(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    db_session.expire_all()
    created_at = stepped_case.created_at
    old_updated_at = stepped_case.updated_at

    time.sleep(0.02)
    _update(authed_client, stepped_case, name="Timestamped")

    db_session.expire_all()
    assert stepped_case.created_at == created_at
    assert stepped_case.updated_at > old_updated_at


def test_update_replaces_steps_wholesale(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    _update(
        authed_client,
        stepped_case,
        step_action=["Enter a wrong password", "Click Sign in"],
        step_expected_result=["", "An error message appears"],
    )
    db_session.expire_all()
    steps = sorted(stepped_case.steps, key=lambda step: step.position)
    assert [step.position for step in steps] == [1, 2]
    assert [(step.action, step.expected_result) for step in steps] == [
        ("Enter a wrong password", None),
        ("Click Sign in", "An error message appears"),
    ]


def test_update_reorders_steps_with_contiguous_positions(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    _update(
        authed_client,
        stepped_case,
        step_action=["Click Sign in", "Open the login page", "Enter a wrong password"],
        step_expected_result=["An error message appears", "The form is shown", ""],
    )
    db_session.expire_all()
    steps = sorted(stepped_case.steps, key=lambda step: step.position)
    assert [step.position for step in steps] == [1, 2, 3]
    assert [step.action for step in steps] == [
        "Click Sign in",
        "Open the login page",
        "Enter a wrong password",
    ]


def test_invalid_update_renders_error_and_changes_nothing(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    before_name = stepped_case.name
    response = authed_client.post(
        f"/test-cases/{stepped_case.id}",
        data=_update_form(
            stepped_case,
            name="   ",
            description="A typed description that must come back",
        )
        | {
            "csrf_token": _csrf(
                authed_client.get(
                    f"/test-cases/{stepped_case.id}/edit", headers=HX
                ).text
            )
        },
    )
    assert response.status_code == 400
    # The 400 is the fragment the dialog swaps in place, not a page.
    assert "<html" not in response.text
    assert "name" in response.text.lower()
    # Typed values come back in the form, and nothing changed in the database.
    assert "A typed description that must come back" in response.text
    db_session.expire_all()
    assert stepped_case.name == before_name
    assert stepped_case.description is None


def test_update_without_csrf_returns_403_and_changes_nothing(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    response = authed_client.post(
        f"/test-cases/{stepped_case.id}",
        data=_update_form(stepped_case, name="No token"),
    )
    assert response.status_code == 403
    db_session.expire_all()
    assert stepped_case.name != "No token"


def test_add_step_on_edit_form_adds_a_row_without_saving(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    response = authed_client.post(
        f"/test-cases/{stepped_case.id}",
        data=_update_form(stepped_case, action="add_step")
        | {
            "csrf_token": _csrf(
                authed_client.get(
                    f"/test-cases/{stepped_case.id}/edit", headers=HX
                ).text
            )
        },
    )
    assert response.status_code == 200
    # The re-render is the fragment the dialog swaps in, not a page.
    assert "<html" not in response.text
    # Three rows plus the new blank one.
    assert response.text.count('name="step_action"') == 4
    db_session.expire_all()
    assert len(stepped_case.steps) == 3


# --- delete ----------------------------------------------------------------------


def test_delete_confirmation_names_the_case_and_step_count(
    authed_client: TestClient, stepped_case: TestCase
) -> None:
    # 24b: the confirmation is the dialog's contents — a fragment, and a
    # plain GET to the URL follows the /edit precedent and redirects.
    html = authed_client.get(f"/test-cases/{stepped_case.id}/delete", headers=HX).text
    assert "<html" not in html
    assert "<nav" not in html
    assert f"TC-{stepped_case.id} — {stepped_case.name}" in html
    assert "3 steps" in html
    assert "cannot be undone" in html.lower() or "can't be undone" in html.lower()
    # 25a: the × travels with the fragment and closes through
    # requestClose(), never close() — the guard must not be skippable.
    assert 'aria-label="Close"' in html
    assert ".close()" not in html


def test_plain_get_of_the_confirmation_redirects_to_the_case(
    authed_client: TestClient, stepped_case: TestCase
) -> None:
    # The page template is gone (24b): a plain visit — bookmarked or typed —
    # lands back on the case, the shape /test-cases/new and /edit use.
    response = authed_client.get(f"/test-cases/{stepped_case.id}/delete")
    assert response.status_code == 303
    assert response.headers["location"] == f"/test-cases/{stepped_case.id}"


def test_delete_removes_case_and_its_steps(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    case_id = stepped_case.id
    response = authed_client.post(
        f"/test-cases/{case_id}/delete",
        data={
            "csrf_token": _csrf(
                authed_client.get(f"/test-cases/{case_id}/delete", headers=HX).text
            )
        },
    )
    # Non-HTMX: the 303 to the list is unchanged (24b).
    assert response.status_code == 303
    assert response.headers["location"] == "/test-cases"

    db_session.expire_all()
    assert db_session.get(TestCase, case_id) is None
    remaining = db_session.scalars(select(TestStep).where(TestStep.test_case_id == case_id)).all()
    assert remaining == []


def test_confirming_through_htmx_answers_location_to_the_list_with_flash(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    case_id = stepped_case.id
    response = authed_client.post(
        f"/test-cases/{case_id}/delete",
        headers=HX,
        data={
            "csrf_token": _csrf(
                authed_client.get(f"/test-cases/{case_id}/delete", headers=HX).text
            )
        },
    )
    assert response.status_code == 204
    # HX-Refresh would reload the case's own page — the one this request just
    # deleted — and land on the 404. HX-Location does what the 303 did:
    # back to the list (24b; flagged in progress.md against the task's
    # "HX-Refresh" wording).
    assert response.headers["HX-Location"] == "/test-cases"
    assert response.text == ""
    db_session.expire_all()
    assert db_session.get(TestCase, case_id) is None
    remaining = db_session.scalars(select(TestStep).where(TestStep.test_case_id == case_id)).all()
    assert remaining == []
    # The flash says what went, on the list the navigation brings back.
    html = authed_client.get("/test-cases").text
    assert "data-toast" in html
    assert f"TC-{case_id} deleted" in html


def test_confirmation_fragment_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The page=False rule (iteration 22, section 1) on the new fragment call
    # site: a confirmation fetched between a write and the reload must not
    # pop the flash.
    first, second = test_cases[0], test_cases[1]
    response = authed_client.post(
        f"/test-cases/{first.id}/delete",
        headers=HX,
        data={
            "csrf_token": _csrf(
                authed_client.get(f"/test-cases/{first.id}/delete", headers=HX).text
            )
        },
    )
    assert response.status_code == 204
    fragment = authed_client.get(f"/test-cases/{second.id}/delete", headers=HX)
    assert fragment.status_code == 200
    assert "data-toast" not in fragment.text
    html = authed_client.get("/test-cases").text
    assert "data-toast" in html
    assert f"TC-{first.id} deleted" in html


def test_delete_without_csrf_returns_403_and_keeps_the_case(
    authed_client: TestClient, db_session: Session, stepped_case: TestCase
) -> None:
    response = authed_client.post(f"/test-cases/{stepped_case.id}/delete", data={})
    assert response.status_code == 403
    db_session.expire_all()
    assert db_session.get(TestCase, stepped_case.id) is not None


# --- route-ordering regression ----------------------------------------------------


def test_new_form_and_step_row_still_work(authed_client: TestClient) -> None:
    # /test-cases/new and /test-cases/step-row are literal paths; the dynamic
    # /test-cases/{id} route must not have swallowed them (a 422 is the symptom).
    new_form = authed_client.get("/test-cases/new", headers={"HX-Request": "true"})
    assert new_form.status_code == 200
    assert new_form.text.count('name="step_action"') == 3

    fragment = authed_client.get("/test-cases/step-row")
    assert fragment.status_code == 200
    assert fragment.text.count('name="step_action"') == 1
