"""Tests for the admin screens of teams and test case types (iteration 8a, spec.md §7).

Expected values come from the spec and the task: anonymous is redirected to
login, a signed-in non-admin gets 403 (not a redirect), names are unique
case-insensitively with a field error (never an IntegrityError), nothing is
ever deleted, and deactivating a team or type must leave the cases that
reference it intact — including a save of such a case that does not touch
the label (iteration 8a, section 4).
"""

import re

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType

TEAMS = "/admin/teams"
TYPES = "/admin/types"
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _select_options(html: str, select_name: str) -> list[str]:
    """The option labels of a select, in order (labels are unique enough here)."""
    block = re.search(rf'<select name="{select_name}".*?</select>', html, re.S)
    assert block, f"no {select_name} select on the page"
    return re.findall(r'<option value="\d+"[^>]*>(.*?)</option>', block.group(0))


def _new_form(authed_client: TestClient) -> str:
    html = authed_client.get("/test-cases/new").text
    assert "step_action" in html
    return html


def _teams(db_session: Session) -> list[Team]:
    return list(db_session.scalars(select(Team)).all())


def _types(db_session: Session) -> list[TestCaseType]:
    return list(db_session.scalars(select(TestCaseType)).all())


def _update_case(authed_client: TestClient, case: TestCase, **overrides) -> httpx.Response:
    """POST a save of the case's current values (plus one step), with overrides."""
    data: dict = {
        "name": case.name,
        "prerequisites": case.prerequisites or "",
        "description": case.description or "",
        "type_id": str(case.type_id),
        "team_id": str(case.team_id),
        "jira_key": case.jira_key or "",
        "step_action": [step.action for step in case.steps] or ["Open the page"],
        "step_expected_result": [step.expected_result or "" for step in case.steps] or [""],
    }
    if case.is_automated:
        data["is_automated"] = "on"
    data.update(overrides)
    data["csrf_token"] = _csrf(authed_client.get(f"/test-cases/{case.id}/edit").text)
    return authed_client.post(f"/test-cases/{case.id}", data=data)


# --- access ---------------------------------------------------------------------


def test_admin_routes_redirect_anonymous_to_login(client: TestClient) -> None:
    for path in (TEAMS, TYPES):
        response = client.get(path)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"
        # The id routes gate on auth before they would resolve the id.
        post = client.post(f"{path}/1", data={})
        assert post.status_code == 303
        assert post.headers["location"] == "/login"
    for path in (TEAMS, TYPES):
        post = client.post(path, data={"name": "Sneaky"})
        assert post.status_code == 303


def test_admin_routes_return_403_for_a_non_admin(authed_client: TestClient) -> None:
    for path in (TEAMS, TYPES):
        assert authed_client.get(path).status_code == 403
        assert authed_client.post(path, data={"name": "Nope"}).status_code == 403
        assert authed_client.post(f"{path}/1", data={"name": "Nope"}).status_code == 403
        assert (
            authed_client.post(f"{path}/1/active", data={"is_active": "false"}).status_code == 403
        )


def test_admin_nav_link_renders_for_admin_only(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    assert 'href="/admin/teams"' in admin_client.get("/test-cases").text
    assert 'href="/admin/teams"' not in authed_client.get("/test-cases").text


# --- teams: list ------------------------------------------------------------------


def test_admin_sees_the_list_active_first_and_inactive_muted(
    admin_client: TestClient, db_session: Session
) -> None:
    db_session.add_all([Team(name="Zebra"), Team(name="Alpha", is_active=False)])
    db_session.commit()
    html = admin_client.get(TEAMS).text
    # Both states are visible, and active rows sort before inactive ones.
    assert "Zebra" in html
    assert "Alpha" in html
    assert html.index("Zebra") < html.index("Alpha")
    # The inactive row is muted and offers Reactivate; the active one Deactivate.
    assert "Inactive" in html
    assert "Reactivate" in html
    assert "Deactivate" in html


# --- teams: create ------------------------------------------------------------------


def test_create_team_adds_it_to_the_create_form_select(
    admin_client: TestClient, authed_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TEAMS, data={"name": "Payments", "csrf_token": _csrf(admin_client.get(TEAMS).text)}
    )
    assert response.status_code == 303
    assert response.headers["location"] == TEAMS

    db_session.expire_all()
    assert [team.name for team in _teams(db_session)] == ["Payments"]
    assert "Payments" in _select_options(_new_form(authed_client), "team_id")


def test_duplicate_team_name_renders_field_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    db_session.add(Team(name="Payments"))
    db_session.commit()
    response = admin_client.post(
        TEAMS, data={"name": "Payments", "csrf_token": _csrf(admin_client.get(TEAMS).text)}
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    db_session.expire_all()
    assert len(_teams(db_session)) == 1


def test_team_name_differing_only_in_case_renders_field_error_not_integrity_error(
    admin_client: TestClient, db_session: Session
) -> None:
    # The database's unique constraint is case-sensitive: this 400 is the
    # service's own check, and a 500 here means it went to the database.
    db_session.add(Team(name="Payments"))
    db_session.commit()
    response = admin_client.post(
        TEAMS, data={"name": "payments", "csrf_token": _csrf(admin_client.get(TEAMS).text)}
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    db_session.expire_all()
    assert len(_teams(db_session)) == 1


def test_blank_team_name_renders_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TEAMS, data={"name": "   ", "csrf_token": _csrf(admin_client.get(TEAMS).text)}
    )
    assert response.status_code == 400
    assert "Name is required." in response.text
    db_session.expire_all()
    assert _teams(db_session) == []


def test_team_create_without_csrf_returns_403_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(TEAMS, data={"name": "No token"})
    assert response.status_code == 403
    db_session.expire_all()
    assert _teams(db_session) == []


# --- teams: rename ------------------------------------------------------------------


def test_renaming_a_team_changes_the_name_and_cases_follow(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (payments,) = [team for team in _teams(db_session) if team.name == "Payments"]
    response = admin_client.post(
        f"{TEAMS}/{payments.id}",
        data={"name": "Payments Core", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    assert response.status_code == 303
    assert response.headers["location"] == TEAMS

    db_session.expire_all()
    assert payments.name == "Payments Core"
    # The cases hold a foreign key: the detail page must show the new name.
    detail = authed_client.get(f"/test-cases/{test_cases[0].id}").text
    assert "Payments Core" in detail


def test_rename_to_an_existing_case_insensitive_name_renders_field_error(
    admin_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    identity = next(team for team in _teams(db_session) if team.name == "Identity")
    response = admin_client.post(
        f"{TEAMS}/{identity.id}",
        data={"name": "PAYMENTS", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    # The re-typed name is not wiped back to the stored one.
    assert 'value="PAYMENTS"' in response.text
    db_session.expire_all()
    assert identity.name == "Identity"


def test_rename_unknown_id_returns_404(admin_client: TestClient) -> None:
    response = admin_client.post(
        f"{TEAMS}/999999", data={"name": "Ghost", "csrf_token": _csrf(admin_client.get(TEAMS).text)}
    )
    assert response.status_code == 404


# --- teams: deactivate / reactivate ---------------------------------------------------


def test_deactivating_a_team_hides_it_but_keeps_its_cases(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (payments,) = [team for team in _teams(db_session) if team.name == "Payments"]
    response = admin_client.post(
        f"{TEAMS}/{payments.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    assert response.status_code == 303

    db_session.expire_all()
    assert payments.is_active is False
    # Gone from the create form's select...
    assert "Payments" not in _select_options(_new_form(authed_client), "team_id")
    # ...but the cases keep it, and the detail page still shows its name.
    assert test_cases[0].team_id == payments.id
    detail = authed_client.get(f"/test-cases/{test_cases[0].id}").text
    assert "Payments" in detail


def test_deactivated_team_stays_a_filter_option_when_selected(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    # Iteration 7's _with_selected: a filter on a deactivated team must not
    # reset itself to "Any" the moment the form is submitted again.
    (payments,) = [team for team in _teams(db_session) if team.name == "Payments"]
    admin_client.post(
        f"{TEAMS}/{payments.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    html = authed_client.get("/test-cases", params={"team_id": str(payments.id)}).text
    assert f'<option value="{payments.id}" selected>Payments</option>' in html


def test_reactivating_a_team_puts_it_back_in_the_select(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (payments,) = [team for team in _teams(db_session) if team.name == "Payments"]
    admin_client.post(
        f"{TEAMS}/{payments.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    response = admin_client.post(
        f"{TEAMS}/{payments.id}/active",
        data={"is_active": "true", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    assert response.status_code == 303
    assert "Payments" in _select_options(_new_form(authed_client), "team_id")


def test_active_without_csrf_returns_403_and_changes_nothing(
    admin_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    (payments,) = [team for team in _teams(db_session) if team.name == "Payments"]
    response = admin_client.post(f"{TEAMS}/{payments.id}/active", data={"is_active": "false"})
    assert response.status_code == 403
    db_session.expire_all()
    assert payments.is_active is True


# --- the section-4 trap: editing a case whose team went inactive ------------------------


def test_edit_form_of_case_with_inactive_team_carries_it_marked(
    authed_client: TestClient,
    admin_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (identity,) = [team for team in _teams(db_session) if team.name == "Identity"]
    admin_client.post(
        f"{TEAMS}/{identity.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    case = test_cases[1]
    assert case.team_id == identity.id
    html = authed_client.get(f"/test-cases/{case.id}/edit").text
    # The case's own team is still offered, marked, and selected — so a save
    # that does not touch the field posts it, not whatever option is first.
    assert f'<option value="{identity.id}" selected>Identity (inactive)</option>' in html


def test_editing_a_case_with_inactive_team_without_touching_it_keeps_the_team(
    authed_client: TestClient,
    admin_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (identity,) = [team for team in _teams(db_session) if team.name == "Identity"]
    admin_client.post(
        f"{TEAMS}/{identity.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TEAMS).text)},
    )
    case = test_cases[1]
    response = _update_case(authed_client, case)
    assert response.status_code == 303, f"the save must not 400: {response.status_code}"
    db_session.expire_all()
    assert case.team_id == identity.id


# --- types ---------------------------------------------------------------------------


def test_admin_sees_types_list_including_inactive(
    admin_client: TestClient, db_session: Session
) -> None:
    db_session.add(TestCaseType(name="Load", sort_order=9, is_active=False))
    db_session.commit()
    html = admin_client.get(TYPES).text
    for name in ("Sanity", "Smoke", "Regression", "Load"):
        assert name in html
    assert "Inactive" in html
    # Active rows sort before inactive ones, so the seeded three come first.
    assert html.index("Load") > html.index("Regression")


def test_create_type_with_sort_order_places_it_in_the_select(
    admin_client: TestClient, authed_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TYPES,
        data={"name": "Load", "sort_order": "0", "csrf_token": _csrf(admin_client.get(TYPES).text)},
    )
    assert response.status_code == 303
    assert response.headers["location"] == TYPES

    db_session.expire_all()
    (load,) = [test_type for test_type in _types(db_session) if test_type.name == "Load"]
    assert load.sort_order == 0
    # Lower sort_order first: Load leads the create form's type select.
    assert _select_options(_new_form(authed_client), "type_id") == [
        "Load",
        "Sanity",
        "Smoke",
        "Regression",
    ]


def test_duplicate_type_name_renders_field_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TYPES,
        data={
            "name": "Smoke",
            "sort_order": "0",
            "csrf_token": _csrf(admin_client.get(TYPES).text),
        },
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    db_session.expire_all()
    assert len([t for t in _types(db_session) if t.name.lower() == "smoke"]) == 1


def test_type_name_differing_only_in_case_renders_field_error_not_integrity_error(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TYPES,
        data={
            "name": "SMOKE",
            "sort_order": "0",
            "csrf_token": _csrf(admin_client.get(TYPES).text),
        },
    )
    assert response.status_code == 400
    assert "already exists" in response.text
    db_session.expire_all()
    assert len([t for t in _types(db_session) if t.name.lower() == "smoke"]) == 1


def test_blank_type_name_renders_error_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TYPES,
        data={"name": "  ", "sort_order": "0", "csrf_token": _csrf(admin_client.get(TYPES).text)},
    )
    assert response.status_code == 400
    assert "Name is required." in response.text
    db_session.expire_all()
    assert len(_types(db_session)) == 3


def test_non_numeric_sort_order_renders_field_error_not_500(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(
        TYPES,
        data={
            "name": "Load",
            "sort_order": "banana",
            "csrf_token": _csrf(admin_client.get(TYPES).text),
        },
    )
    assert response.status_code == 400
    assert "sort order" in response.text.lower()
    db_session.expire_all()
    assert len(_types(db_session)) == 3


def test_renaming_a_type_changes_the_name_and_cases_follow(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    sanity = next(test_type for test_type in _types(db_session) if test_type.name == "Sanity")
    response = admin_client.post(
        f"{TYPES}/{sanity.id}",
        data={
            "name": "Sanity Check",
            "sort_order": str(sanity.sort_order),
            "csrf_token": _csrf(admin_client.get(TYPES).text),
        },
    )
    assert response.status_code == 303

    db_session.expire_all()
    assert sanity.name == "Sanity Check"
    detail = authed_client.get(f"/test-cases/{test_cases[2].id}").text
    assert "Sanity Check" in detail


def test_renaming_a_type_stores_the_new_sort_order(
    admin_client: TestClient, authed_client: TestClient, db_session: Session
) -> None:
    load = TestCaseType(name="Load", sort_order=7)
    db_session.add(load)
    db_session.commit()
    response = admin_client.post(
        f"{TYPES}/{load.id}",
        data={"name": "Load", "sort_order": "2", "csrf_token": _csrf(admin_client.get(TYPES).text)},
    )
    assert response.status_code == 303
    db_session.expire_all()
    assert load.sort_order == 2
    # Ties break by name: at sort_order 2, Load sorts before Smoke.
    assert _select_options(_new_form(authed_client), "type_id")[:3] == [
        "Sanity",
        "Load",
        "Smoke",
    ]


def test_deactivating_a_type_hides_it_but_keeps_its_cases(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (smoke,) = [test_type for test_type in _types(db_session) if test_type.name == "Smoke"]
    admin_client.post(
        f"{TYPES}/{smoke.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TYPES).text)},
    )
    db_session.expire_all()
    assert smoke.is_active is False
    assert "Smoke" not in _select_options(_new_form(authed_client), "type_id")
    assert test_cases[1].type_id == smoke.id
    assert "Smoke" in authed_client.get(f"/test-cases/{test_cases[1].id}").text


def test_reactivating_a_type_puts_it_back_in_the_select(
    admin_client: TestClient,
    authed_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (smoke,) = [test_type for test_type in _types(db_session) if test_type.name == "Smoke"]
    for state in ("false", "true"):
        admin_client.post(
            f"{TYPES}/{smoke.id}/active",
            data={"is_active": state, "csrf_token": _csrf(admin_client.get(TYPES).text)},
        )
    assert "Smoke" in _select_options(_new_form(authed_client), "type_id")


def test_editing_a_case_with_inactive_type_without_touching_it_keeps_the_type(
    authed_client: TestClient,
    admin_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    (smoke,) = [test_type for test_type in _types(db_session) if test_type.name == "Smoke"]
    admin_client.post(
        f"{TYPES}/{smoke.id}/active",
        data={"is_active": "false", "csrf_token": _csrf(admin_client.get(TYPES).text)},
    )
    case = test_cases[1]
    response = _update_case(authed_client, case)
    assert response.status_code == 303, f"the save must not 400: {response.status_code}"
    db_session.expire_all()
    assert case.type_id == smoke.id


def test_type_rename_unknown_id_returns_404(admin_client: TestClient) -> None:
    response = admin_client.post(
        f"{TYPES}/999999",
        data={
            "name": "Ghost",
            "sort_order": "0",
            "csrf_token": _csrf(admin_client.get(TYPES).text),
        },
    )
    assert response.status_code == 404


def test_type_create_without_csrf_returns_403_and_creates_nothing(
    admin_client: TestClient, db_session: Session
) -> None:
    response = admin_client.post(TYPES, data={"name": "No token", "sort_order": "0"})
    assert response.status_code == 403
    db_session.expire_all()
    assert len(_types(db_session)) == 3
