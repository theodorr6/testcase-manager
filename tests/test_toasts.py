"""Tests for the write-confirmation toast (iteration 22, spec.md §9,
DECISIONS.md 2026-11-24).

The flash lives in the session: set by the route, consumed by the next FULL
page render. A fragment render must never consume it — this file exists
because that bug is invisible without a test (the iteration 22 task, §1).
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType

NEW = "/test-cases/new"
LIST = "/test-cases"
HX = {"HX-Request": "true"}
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _created(db_session: Session) -> list[TestCase]:
    return list(db_session.scalars(select(TestCase)).all())


@pytest.fixture
def team(db_session: Session) -> Team:
    t = Team(name="Payments")
    db_session.add(t)
    db_session.commit()
    return t


def _post_create(
    authed_client: TestClient, db_session: Session, **overrides
) -> tuple:
    """A valid create submission; returns (response, the created case)."""
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    team = db_session.scalars(select(Team)).first()
    assert team is not None
    data = {
        "csrf_token": _csrf(authed_client.get(NEW, headers=HX).text),
        "name": "Toast check case",
        "type_id": str(types["Smoke"].id),
        "team_id": str(team.id),
        "step_action": ["Do something"],
        "step_expected_result": ["Something happens"],
    }
    data.update(overrides)
    response = authed_client.post(LIST, data=data)
    created = _created(db_session)
    assert len(created) <= 1, "exactly one case is the shape every test below expects"
    return response, (created[0] if created else None)


def _post_update(
    authed_client: TestClient, case: TestCase, **overrides
) -> TestClient:
    """A valid update submission for the case's current values."""
    data = {
        "csrf_token": _csrf(
            authed_client.get(f"/test-cases/{case.id}/edit", headers=HX).text
        ),
        "name": case.name,
        "prerequisites": case.prerequisites or "",
        "description": case.description or "",
        "type_id": str(case.type_id),
        "team_id": str(case.team_id),
        "jira_key": case.jira_key or "",
        "step_action": [step.action for step in case.steps],
        "step_expected_result": [step.expected_result or "" for step in case.steps],
    }
    data.update(overrides)
    return authed_client.post(f"/test-cases/{case.id}", data=data)


# --- the create route -----------------------------------------------------------


def test_create_answers_refresh_not_redirect(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response, case = _post_create(authed_client, db_session)
    assert response.status_code == 204
    assert response.headers["HX-Refresh"] == "true"
    # HX-Redirect is the thing being removed; its absence is the change.
    assert "HX-Redirect" not in response.headers
    assert response.text == ""
    assert case.name == "Toast check case"


# --- the toast on the next page -------------------------------------------------


def test_toast_shows_once_with_display_id_and_link(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _post_create(authed_client, db_session)
    (case,) = _created(db_session)
    html = authed_client.get(LIST).text
    # The generated message, the link to the new case, the link label.
    assert f"TC-{case.id} created" in html
    assert f'href="/test-cases/{case.id}"' in html
    assert "View" in html
    # Announced, not only seen (spec.md §9).
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    # The case's NAME stays out of the toast — it is the message that is shown.
    toast_html = re.search(r'data-toast.*?</div>\s*</div>', html, re.S)
    assert toast_html, "the toast is not in the page"
    assert "Toast check case" not in toast_html.group(0)
    # The flash is consumed once: the page after the reload is clean.
    assert "data-toast" not in authed_client.get(LIST).text


def test_update_sets_flash_with_its_own_wording(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    _, case = _post_create(authed_client, db_session)
    response = _post_update(authed_client, case, name="Renamed for the toast")
    assert response.headers["HX-Refresh"] == "true"
    assert response.text == ""
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert f"TC-{case.id} updated" in html
    assert f'href="/test-cases/{case.id}"' in html
    # The update's message, not the create's: one at a time, last write wins.
    assert f"TC-{case.id} created" not in html
    assert "data-toast" not in authed_client.get(f"/test-cases/{case.id}").text


def test_failed_create_sets_no_flash(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    response, case = _post_create(authed_client, db_session, name="   ")
    assert response.status_code == 400
    assert case is None
    assert _created(db_session) == []
    assert "data-toast" not in authed_client.get(LIST).text


# --- the page=False rule ---------------------------------------------------------


def test_fragment_render_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, team: Team
) -> None:
    """The bug iteration 22 exists for: a fragment rendered between the write
    and the reload eats the flash, and the user sees nothing. A fragment
    therefore must not pop it — the next full page still carries the toast."""
    _post_create(authed_client, db_session)
    (case,) = _created(db_session)
    # The test case form fragment (the dialog that was open at create time)
    # and a folder dialog fragment: both are render() call sites with
    # page=False.
    for fragment_url in (NEW, "/folders/new"):
        fragment = authed_client.get(fragment_url, headers=HX)
        assert fragment.status_code == 200
        assert "data-toast" not in fragment.text  # a fragment carries no toast
    html = authed_client.get(LIST).text
    assert "data-toast" in html
    assert f"TC-{case.id} created" in html
