"""Tests for the test case list view (iteration 4, spec.md §6 and §7).

Expected values come from the spec: TC-{id} display IDs, login required,
badges for the automated flag.
"""

import re

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.test_case import TestCase
from app.services.users import create_user
from tests.conftest import TEST_PASSWORD, TEST_USERNAME

LIST = "/test-cases"


# --- access ------------------------------------------------------------------


def test_list_requires_login(client: TestClient) -> None:
    response = client.get(LIST)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


# --- empty list ----------------------------------------------------------------


def test_list_empty_state_when_no_cases(authed_client: TestClient) -> None:
    response = authed_client.get(LIST)
    assert response.status_code == 200
    assert "Test cases (0)" in response.text
    assert "No test cases yet." in response.text
    assert "<tbody" not in response.text
    # 25d: no rows, nothing to select — the selection bar would be a dead
    # control, the same reason the old Delete button was hidden on an empty
    # list (24, 25d).
    assert 'id="selection-bar"' not in response.text


# --- the three fixture cases ----------------------------------------------------


def test_list_shows_every_case_with_its_display_id(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    response = authed_client.get(LIST)
    assert response.status_code == 200
    assert "Test cases (3)" in response.text
    for case in test_cases:
        assert case.name in response.text
        assert f"TC-{case.id}" in response.text


def test_only_the_automated_case_gets_the_positive_badge(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    automated = [case for case in test_cases if case.is_automated]
    manual = [case for case in test_cases if not case.is_automated]
    assert len(automated) == 1 and len(manual) == 2

    html = authed_client.get(LIST).text
    # Exactly one badge may carry the positive variant's class, so adding an
    # automated row later cannot make this pass by accident.
    assert html.count("bg-emerald-50") == 1


def test_rows_show_each_case_type_and_team(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST).text
    for case in test_cases:
        assert case.type.name in html
        assert case.team.name in html


# --- Owner column (iteration 25c) -------------------------------------------------


def test_list_shows_the_owner_in_the_owner_column(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The fixture cases are all owned by "author"; a second user who owns one
    # of them proves the column reads the owner, not the author.
    other = create_user(db_session, "owner_two", TEST_PASSWORD)
    case = test_cases[0]
    case.owner_id = other.id
    db_session.commit()
    html = authed_client.get(LIST).text
    # The header carries the column name.
    assert ">Owner</th>" in html
    # And the username sits in the owner cell exactly once: on the row of the
    # case it owns, and nowhere else. The cell is the menu trigger's display
    # button since 25e, so the pin follows the button, not a plain td.
    owner_cells = re.findall(
        r'aria-label="Change Owner for TC-\d+"[^>]*>\s*owner_two\s*</button>', html
    )
    assert len(owner_cells) == 1


def test_deactivated_owner_still_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # Users go inactive rather than being deleted (GLOSSARY.md): a case whose
    # owner has since left must still read everywhere the list and detail
    # show it (25c, acceptance 1).
    departed = create_user(db_session, "departed", TEST_PASSWORD)
    case = test_cases[0]
    case.owner_id = departed.id
    departed.is_active = False
    db_session.commit()
    # The cell is the menu trigger's display button since 25e: the pin
    # follows the button, not a plain td (25c's original assertion).
    html = authed_client.get(LIST).text
    assert len(
        re.findall(r'aria-label="Change Owner for TC-\d+"[^>]*>\s*departed\s*</button>', html)
    ) == 1
    detail = authed_client.get(f"/test-cases/{case.id}").text
    assert "Owned by departed" in detail


def test_list_shows_user_name_and_logout_form(authed_client: TestClient) -> None:
    html = authed_client.get(LIST).text
    # The header shows the username (there is no full name, spec.md §6).
    assert TEST_USERNAME in html
    assert 'action="/logout"' in html
    assert 'name="csrf_token"' in html


# --- 25d: the row menu and the selection bar ------------------------------------


def _row_menu(html: str, case_id: int) -> str:
    """The contents of one row's popover, up to its own closing div.

    The popover holds buttons and one form and no nested div, so the first
    </div> after its id is its end — the row's td closes right behind it.
    """
    match = re.search(rf'id="row-menu-{case_id}" popover(.*?)</div>', html, re.S)
    assert match, f"no popover for row {case_id}"
    return match.group(1)


def test_every_row_has_a_menu_with_edit_clone_and_delete(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST).text
    for case in test_cases:
        # The ⋮ opens this row's own menu — its target and its id agree.
        assert f'popovertarget="row-menu-{case.id}"' in html
        assert f'id="row-menu-{case.id}" popover' in html
        menu = _row_menu(html, case.id)
        # Edit: the hx-get the detail page's Edit control uses, into the case dialog.
        assert f'hx-get="/test-cases/{case.id}/edit"' in menu
        assert 'hx-target="#case-dialog"' in menu
        assert ">Edit</button>" in menu
        # Clone: a POST with its CSRF token — a link would be a 403.
        assert f'action="/test-cases/{case.id}/clone"' in menu
        assert 'name="csrf_token"' in menu
        assert ">Clone</button>" in menu
        # Delete: the single-case dialog for THIS case, whatever the
        # checkboxes say — the menu never reaches the bulk-delete flow.
        assert f'hx-get="/test-cases/{case.id}/delete"' in menu
        assert 'hx-target="#dialog"' in menu
        assert ">Delete</button>" in menu
        assert "bulk-delete" not in menu


def test_row_menu_anchor_names_and_popover_ids_are_unique_across_rows(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # 15b's rule for the rows: every menu needs its own anchor name and
    # popover id, or every menu anchors to whichever button the browser
    # resolves first. Three rows here; a shared name would still show up,
    # and on forty it would be loud.
    html = authed_client.get(LIST).text
    anchors = re.findall(r"anchor-name:\s*(--[A-Za-z][\w-]*)", html)
    assert len(anchors) == len(set(anchors)), "an anchor name is shared"
    row_ids = re.findall(r'id="(row-menu-\d+)" popover', html)
    assert sorted(row_ids) == sorted(f"row-menu-{case.id}" for case in test_cases)
    # Each row's anchor is its popover id namespaced, as in the sidebar.
    row_anchors = [anchor for anchor in anchors if anchor.startswith("--row-menu-")]
    assert sorted(row_anchors) == sorted(f"--{menu_id}" for menu_id in row_ids)


def test_the_only_delete_control_is_the_selection_bar_s(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST).text
    # The action bar's Delete button (24) is gone: the ONLY control that
    # reaches the bulk-delete form is the one inside the selection bar.
    assert html.count('form="bulk-delete-form"') == 1
    bar = re.search(r'<div id="selection-bar".*?</div>', html, re.S)
    assert bar, "no selection bar"
    assert 'form="bulk-delete-form"' in bar.group(0)
    # Hidden until a checkbox is ticked: the hidden attribute on first
    # paint, and the count the script keeps current.
    assert re.search(r'<div id="selection-bar"[^>]*hidden', html)
    assert 'data-selection-count' in bar.group(0)
    assert "0 selected" in bar.group(0)
    # The three row menus carry their own Delete buttons and the bar's one
    # (the macro renders its label on its own line, hence the flexible
    # match) is the whole of them: no stray fourth.
    delete_buttons = re.findall(r">\s*Delete\s*</button>", html)
    assert len(delete_buttons) == len(test_cases) + 1
