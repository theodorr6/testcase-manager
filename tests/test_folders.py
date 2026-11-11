"""Tests for folders: model, management, assignment (iterations 11a/16, spec.md §6, §7).

Expected values come from the spec: folder names unique within a team
case-insensitively (two teams may share a name), any signed-in user manages
folders, a folder is optional on a case, and deleting a folder sets its
cases' folder_id to null — the cases survive. Since 16, management is dialog
fragments fetched from the sidebar, not a page: every operation is still a
URL that accepts a form POST, so all of this is tested over HTTP.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User

NEW = "/test-cases/new"
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


@pytest.fixture
def teams(db_session: Session) -> list[Team]:
    """Two active teams, since no fixture seeds teams (iteration 6 note)."""
    first = Team(name="Payments")
    second = Team(name="Identity")
    db_session.add_all([first, second])
    db_session.commit()
    return [first, second]


def _teams(db_session: Session) -> list[Team]:
    return list(db_session.scalars(select(Team)).all())


def _create_folder(authed_client: TestClient, db_session: Session, team: Team, name: str) -> None:
    dialog = authed_client.get(f"/folders/new?team_id={team.id}")
    assert dialog.status_code == 200
    response = authed_client.post(
        "/folders",
        data={"team_id": str(team.id), "name": name, "csrf_token": _csrf(dialog.text)},
    )
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"


def _folders_of(db_session: Session, team: Team) -> list[Folder]:
    return list(db_session.scalars(select(Folder).where(Folder.team_id == team.id)).all())


def _post_case_form(authed_client: TestClient, db_session: Session, url: str, **overrides) -> None:
    """POST a valid test case form, applying overrides over the defaults."""
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    team = _teams(db_session)[0]
    data: dict = {
        "csrf_token": _csrf(authed_client.get(NEW, headers={"HX-Request": "true"}).text),
        "name": "Folder assignment is stored on the case",
        "prerequisites": "",
        "description": "",
        "type_id": str(types["Smoke"].id),
        "team_id": str(team.id),
        "folder_id": "",
        "jira_key": "",
        "step_action": ["Do the thing"],
        "step_expected_result": ["It works"],
    }
    data.update(overrides)
    authed_client.post(url, data=data)


def test_anonymous_is_redirected_to_login_on_every_folder_route(client: TestClient):
    routes = [
        ("GET", "/folders/new"),
        ("POST", "/folders"),
        ("POST", "/folders/1"),
        ("GET", "/folders/1/edit"),
        ("GET", "/folders/1/delete"),
        ("POST", "/folders/1/delete"),
        ("GET", "/folders/options"),
    ]
    for method, url in routes:
        response = client.request(method, url)
        assert response.status_code == 303, (method, url)
        assert response.headers["location"] == "/login", (method, url)


def test_create_success_answers_204_with_no_redirect(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    """16 fix: success is a bodiless 204 with HX-Refresh, not a 303. htmx
    follows a redirect before it ever sees the header, so the 303 could only
    deliver the redirect target's page into the dialog; the location header
    must be absent outright — that is the regression this test guards."""
    team = teams[0]
    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    response = authed_client.post(
        "/folders", data={"team_id": str(team.id), "name": "Login flow", "csrf_token": token}
    )
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"
    assert "location" not in response.headers


def test_the_folders_page_is_gone(authed_client: TestClient) -> None:
    # 16: the page went with the dialog; a bookmarked URL must 404, not render
    # a bare unstyled fragment.
    assert authed_client.get("/folders").status_code == 404
    assert authed_client.get("/folders?team_id=1").status_code == 404


def test_a_signed_in_non_admin_can_create_rename_and_delete(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
):
    """Folders are not admin screens (spec.md §6) — assert the signed-in user
    really is a non-admin, so this cannot pass by running as an admin."""
    user = db_session.scalars(select(User).where(User.username == "qa_lead")).one()
    assert user.is_admin is False
    team = _teams(db_session)[0]

    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    response = authed_client.post(
        "/folders", data={"team_id": str(team.id), "name": "Login flow", "csrf_token": token}
    )
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"
    folder = _folders_of(db_session, team)[0]

    response = authed_client.post(
        f"/folders/{folder.id}", data={"name": "Sign in", "csrf_token": token}
    )
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"
    assert db_session.get(Folder, folder.id).name == "Sign in"

    response = authed_client.post(f"/folders/{folder.id}/delete", data={"csrf_token": token})
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"
    assert db_session.get(Folder, folder.id) is None


def test_create_rename_and_list_by_name(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    for name in ("zulu", "alpha", "Mango"):
        _create_folder(authed_client, db_session, team, name)

    # The options fragment lists a team's folders by name (11a's rule, kept
    # by 16) — the page that used to show it is gone.
    options = authed_client.get(f"/folders/options?team_id={team.id}")
    assert options.status_code == 200
    assert options.text.index("alpha") < options.text.index("Mango") < options.text.index("zulu")

    folder = db_session.scalars(
        select(Folder).where(Folder.team_id == team.id, Folder.name == "zulu")
    ).one()
    token = _csrf(authed_client.get(f"/folders/{folder.id}/edit").text)
    response = authed_client.post(
        f"/folders/{folder.id}", data={"name": "Beta", "csrf_token": token}
    )
    assert response.headers.get("HX-Refresh") == "true"
    assert db_session.get(Folder, folder.id).name == "Beta"
    options = authed_client.get(f"/folders/options?team_id={team.id}")
    assert "Beta" in options.text and "zulu" not in options.text


def test_duplicate_name_within_a_team_is_rejected(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")

    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    response = authed_client.post(
        "/folders", data={"team_id": str(team.id), "name": "login flow", "csrf_token": token}
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    # The 400 re-renders the dialog fragment, not a page: the dialog stays
    # open with the error visible (16, section 2).
    assert "<html" not in response.text.lower()
    assert 'action="/folders"' in response.text
    assert len(_folders_of(db_session, team)) == 1


def test_the_same_name_in_two_different_teams_is_allowed(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team_a, team_b = teams
    _create_folder(authed_client, db_session, team_a, "Login flow")
    _create_folder(authed_client, db_session, team_b, "Login flow")
    assert len(_folders_of(db_session, team_a)) == 1
    assert len(_folders_of(db_session, team_b)) == 1


def test_blank_name_is_rejected_and_creates_nothing(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    response = authed_client.post(
        "/folders", data={"team_id": str(team.id), "name": "   ", "csrf_token": token}
    )
    assert response.status_code == 400
    assert "<html" not in response.text.lower()
    assert len(_folders_of(db_session, team)) == 0


def test_deleting_a_folder_unfiles_its_cases_rather_than_deleting_them(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
):
    team = _teams(db_session)[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]
    for case in test_cases:
        case.folder_id = folder.id
    db_session.commit()

    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    response = authed_client.post(f"/folders/{folder.id}/delete", data={"csrf_token": token})
    assert response.status_code == 204
    assert response.headers.get("HX-Refresh") == "true"
    assert db_session.get(Folder, folder.id) is None
    # The cases survive, now Unfiled: that is the feature (spec.md §6).
    for case in db_session.scalars(select(TestCase)).all():
        assert case.folder_id is None


def test_delete_dialog_names_the_folder_and_its_case_count(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
):
    team = _teams(db_session)[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]
    for case in test_cases:
        case.folder_id = folder.id
    db_session.commit()

    page = authed_client.get(f"/folders/{folder.id}/delete")
    assert page.status_code == 200
    assert "Login flow" in page.text
    assert team.name in page.text
    # The count is the entire reason the confirmation exists (16, section 5).
    assert "3 test cases will be moved to Unfiled" in page.text
    assert "<html" not in page.text.lower()

    _create_folder(authed_client, db_session, team, "Checkout")
    empty_folder = db_session.scalars(
        select(Folder).where(Folder.team_id == team.id, Folder.name == "Checkout")
    ).one()
    page = authed_client.get(f"/folders/{empty_folder.id}/delete")
    assert "The folder is empty." in page.text
    assert "<html" not in page.text.lower()


def test_the_three_get_routes_return_forms_and_are_fragments(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]

    new = authed_client.get(f"/folders/new?team_id={team.id}").text
    assert 'action="/folders"' in new
    assert f'name="team_id" value="{team.id}"' in new
    assert 'name="name"' in new

    edit = authed_client.get(f"/folders/{folder.id}/edit").text
    assert f'action="/folders/{folder.id}"' in edit
    # Pre-filled with the current name (16, section 5).
    assert 'value="Login flow"' in edit

    delete = authed_client.get(f"/folders/{folder.id}/delete").text
    assert f'action="/folders/{folder.id}/delete"' in delete

    # Fragments, not pages: no <html>, no nav (16, section 1).
    for body in (new, edit, delete):
        assert "<html" not in body.lower()
        assert "<nav" not in body.lower()

    # All three carry the CSRF token, the usual way (render()).
    assert all(_csrf(body) for body in (new, edit, delete))


def test_each_dialog_form_carries_hx_post_matching_its_action(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    # hx-post is what makes htmx intercept the submit at all: without a
    # request attribute the hx-target/hx-swap are inert and the browser
    # posts natively, so a duplicate name would navigate to the bare 400
    # fragment as a page. Each form points htmx at the same URL as its
    # action.
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]

    new = authed_client.get(f"/folders/new?team_id={team.id}").text
    assert 'hx-post="/folders"' in new

    edit = authed_client.get(f"/folders/{folder.id}/edit").text
    assert f'hx-post="/folders/{folder.id}"' in edit

    delete = authed_client.get(f"/folders/{folder.id}/delete").text
    assert f'hx-post="/folders/{folder.id}/delete"' in delete


def test_post_without_csrf_is_403_and_unknown_id_is_404(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]

    response = authed_client.post("/folders", data={"team_id": str(team.id), "name": "No token"})
    assert response.status_code == 403
    assert len(_folders_of(db_session, team)) == 1  # nothing created

    # All three POSTs, not just create (16, acceptance 1).
    assert authed_client.post(f"/folders/{folder.id}", data={"name": "No token"}).status_code == 403
    assert authed_client.post(f"/folders/{folder.id}/delete").status_code == 403

    token = _csrf(authed_client.get(f"/folders/new?team_id={team.id}").text)
    assert authed_client.get("/folders/999999/delete").status_code == 404
    assert (
        authed_client.post(
            "/folders/999999", data={"name": "Ghost", "csrf_token": token}
        ).status_code
        == 404
    )
    assert (
        authed_client.post("/folders/999999/delete", data={"csrf_token": token}).status_code == 404
    )


def test_options_fragment_is_the_select_and_nothing_else(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")

    page = authed_client.get(f"/folders/options?team_id={team.id}")
    assert page.status_code == 200
    body = page.text
    assert '<select name="folder_id"' in body
    assert "Login flow" in body
    assert "Unfiled" in body
    assert "<html" not in body.lower()
    assert "<body" not in body.lower()

    # No team, and a team that does not exist, offer the Unfiled option alone.
    assert "Login flow" not in authed_client.get("/folders/options").text
    assert "Login flow" not in authed_client.get("/folders/options?team_id=999999").text


def test_creating_a_case_with_a_folder_stores_it_and_without_stores_null(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team = teams[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]

    _post_case_form(authed_client, db_session, "/test-cases", folder_id=str(folder.id))
    with_folder = db_session.scalars(
        select(TestCase).where(TestCase.name == "Folder assignment is stored on the case")
    ).all()
    assert len(with_folder) == 1
    assert with_folder[0].folder_id == folder.id

    _post_case_form(authed_client, db_session, "/test-cases", name="A case left out of any folder")
    unfiled = db_session.scalars(
        select(TestCase).where(TestCase.name == "A case left out of any folder")
    ).one()
    assert unfiled.folder_id is None


def test_posting_a_folder_from_a_different_team_is_rejected(
    authed_client: TestClient, db_session: Session, teams: list[Team]
):
    team_a, team_b = teams
    _create_folder(authed_client, db_session, team_a, "Login flow")
    folder = _folders_of(db_session, team_a)[0]

    response = authed_client.post(
        "/test-cases",
        data={
            "csrf_token": _csrf(authed_client.get(NEW, headers={"HX-Request": "true"}).text),
            "name": "Mismatched pair",
            "prerequisites": "",
            "description": "",
            "type_id": str(db_session.scalars(select(TestCaseType)).first().id),
            "team_id": str(team_b.id),
            "folder_id": str(folder.id),
            "jira_key": "",
            "step_action": ["Do the thing"],
            "step_expected_result": ["It works"],
        },
    )
    assert response.status_code == 400
    assert "Choose a folder that belongs to the team." in response.text
    assert db_session.scalar(select(TestCase).where(TestCase.name == "Mismatched pair")) is None


def test_editing_a_case_to_a_different_team_clears_its_folder(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
):
    team_a, team_b = _teams(db_session)
    case = test_cases[0]
    _create_folder(authed_client, db_session, team_a, "Login flow")
    folder = _folders_of(db_session, team_a)[0]
    case.team_id = team_a.id
    case.folder_id = folder.id
    db_session.commit()

    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    response = authed_client.post(
        f"/test-cases/{case.id}",
        data={
            # The edit form is the dialog's content since iteration 19:
            # the fragment answers only to HX-Request.
            "csrf_token": _csrf(
                authed_client.get(
                    f"/test-cases/{case.id}/edit", headers={"HX-Request": "true"}
                ).text
            ),
            "name": case.name,
            "prerequisites": case.prerequisites or "",
            "description": case.description or "",
            "type_id": str(types[case.type.name].id),
            "team_id": str(team_b.id),
            "folder_id": "",
            "jira_key": case.jira_key or "",
            "step_action": ["Do the thing"],
            "step_expected_result": ["It works"],
        },
    )
    # HX-Refresh since iteration 19: the update succeeded; no body.
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"
    updated = db_session.get(TestCase, case.id)
    assert updated.team_id == team_b.id
    assert updated.folder_id is None


def test_detail_page_shows_the_folder_name_or_unfiled(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
):
    case_with, case_without = test_cases[0], test_cases[1]
    team = _teams(db_session)[0]
    _create_folder(authed_client, db_session, team, "Login flow")
    folder = _folders_of(db_session, team)[0]
    case_with.folder_id = folder.id
    db_session.commit()

    page = authed_client.get(f"/test-cases/{case_with.id}")
    assert "Login flow" in page.text
    assert "Unfiled" not in page.text

    page = authed_client.get(f"/test-cases/{case_without.id}")
    assert "Unfiled" in page.text
    assert "Login flow" not in page.text
