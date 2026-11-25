"""Tests for inline cell editing (iteration 25e, spec.md §6 Inline editing, §7).

Four fields are editable from the list: Type, Automated, Jira key, Owner. Team
is deliberately absent — it is 25f (changing a team clears the folder).

Expected values come from the spec: the field name is an allowlist (an
unknown field is a 404, not a writable column), the Type and Owner pickers
offer active rows plus the case's own deactivated one, and the Jira key is
validated by the dialog's rule (trim, empty → null, 40 characters or fewer).
"""

import re
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services.users import create_user
from tests.conftest import TEST_PASSWORD

LIST = "/test-cases"


def _csrf_token(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _get_cell(client: TestClient, case_id: int, field: str):
    return client.get(f"/test-cases/{case_id}/cell/{field}")


def _post_cell(client: TestClient, case_id: int, field: str, value: str, csrf: str | None):
    data = {"value": value}
    if csrf is not None:
        data["csrf_token"] = csrf
    return client.post(f"/test-cases/{case_id}/cell/{field}", data=data)


def _type(db_session: Session, name: str) -> TestCaseType:
    return db_session.scalars(select(TestCaseType).where(TestCaseType.name == name)).one()


def _reloaded(db_session: Session, case_id: int) -> TestCase:
    db_session.expire_all()
    return db_session.get(TestCase, case_id)


# --- saving the four fields ---------------------------------------------------


def test_type_cell_saves_and_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)
    smoke = _type(db_session, "Smoke")

    response = _post_cell(authed_client, case.id, "type_id", str(smoke.id), csrf)

    assert response.status_code == 200
    # The answer is the cell, DISPLAYED: the new badge, the display button's
    # hx-get back on it, and no editor left in place.
    # The badge renders its label on its own line; match whitespace-flexible.
    assert re.search(rf">\s*{smoke.name}\s*</span>", response.text)
    assert f'hx-get="/test-cases/{case.id}/cell/type_id"' in response.text
    assert "data-cell-editor" not in response.text
    assert _reloaded(db_session, case.id).type_id == smoke.id


def test_automated_cell_saves_and_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    assert case.is_automated is True
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "is_automated", "false", csrf)

    assert response.status_code == 200
    assert re.search(r">\s*Manual\s*</span>", response.text)
    assert "data-cell-editor" not in response.text
    assert _reloaded(db_session, case.id).is_automated is False


def test_owner_cell_saves_and_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    other = create_user(db_session, "owner_two", TEST_PASSWORD)
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "owner_id", str(other.id), csrf)

    assert response.status_code == 200
    assert other.username in response.text
    assert "data-cell-editor" not in response.text
    assert _reloaded(db_session, case.id).owner_id == other.id


def test_jira_key_cell_saves_and_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "jira_key", "QA-9999", csrf)

    assert response.status_code == 200
    assert "QA-9999" in response.text
    assert "data-cell-editor" not in response.text
    assert _reloaded(db_session, case.id).jira_key == "QA-9999"


def test_inline_save_moves_updated_by_and_updated_at(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """An inline change is an edit (25e, §4): a case that silently keeps a
    stale 'last edited by' is worse than one that is not editable at all."""
    case = test_cases[0]
    author = create_user(db_session, "stale_editor", TEST_PASSWORD)
    stale = case.updated_at - timedelta(hours=1)
    case.updated_by_id = author.id
    case.updated_at = stale
    db_session.commit()
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "jira_key", "QA-4242", csrf)

    assert response.status_code == 200
    saved = _reloaded(db_session, case.id)
    signer_in = db_session.scalars(select(User).where(User.username == "qa_lead")).one()
    assert saved.updated_by_id == signer_in.id
    assert saved.updated_at > stale


# --- the allowlist ------------------------------------------------------------


def test_fields_outside_the_allowlist_are_404_and_write_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """author_id, created_at and owner-spelled-wrong are columns, not routes:
    the 404 is the answer, and nothing is written (25e, §1)."""
    case = test_cases[0]
    before = _reloaded(db_session, case.id)
    csrf = _csrf_token(authed_client.get(LIST).text)

    for field in ("author_id", "created_at", "owner"):
        assert _get_cell(authed_client, case.id, field).status_code == 404
        assert _post_cell(authed_client, case.id, field, "1", csrf).status_code == 404

    after = _reloaded(db_session, case.id)
    assert after.author_id == before.author_id
    assert after.created_at == before.created_at
    assert after.jira_key == before.jira_key
    assert after.owner_id == before.owner_id


def test_post_without_csrf_is_403_and_writes_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    before = _reloaded(db_session, case.id).jira_key

    response = _post_cell(authed_client, case.id, "jira_key", "QA-7777", None)

    assert response.status_code == 403
    assert _reloaded(db_session, case.id).jira_key == before


def test_case_outside_the_allowlist_rules_applies_before_the_case_lookup(
    authed_client: TestClient, db_session: Session
) -> None:
    """An unknown field is a 404 even for a case that does not exist: the
    route does not exist for that field, full stop."""
    assert _get_cell(authed_client, 999999, "owner").status_code == 404


# --- the Jira key rule, shared with the dialog --------------------------------


def test_invalid_jira_key_400s_with_the_editor_still_in_place(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """41 characters is over the dialog's 40 (the same validator, 25e, §2):
    the 400 comes back with the editor and the error, still in place — a 200
    would swap in the display cell and silently discard what was typed
    (25e, §4)."""
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)
    too_long = "QA-" + "x" * 38

    response = _post_cell(authed_client, case.id, "jira_key", too_long, csrf)

    assert response.status_code == 400
    # The editor, with the error and the typed value echoed back.
    assert "data-cell-editor" in response.text
    assert "40 characters" in response.text
    assert f'value="{too_long}"' in response.text
    # And the stored value is unchanged.
    assert _reloaded(db_session, case.id).jira_key == "QA-1001"


def test_clearing_the_jira_key_stores_none(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """Empty clears it: the stored value is null, not an empty string (the
    dialog's rule — '' means no key, and the display treats null as absent)."""
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "jira_key", "", csrf)

    assert response.status_code == 200
    assert _reloaded(db_session, case.id).jira_key is None


# --- the pickers' deactivated-row rule ----------------------------------------


def test_type_picker_contains_deactivated_current_type(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The rule the forms already use: a case never loses its type because
    someone retired one — the picker keeps the case's own inactive row."""
    case = test_cases[0]
    current = _reloaded(db_session, case.id).type
    current.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "type_id").text

    assert f">{current.name} (inactive)</option>" in html
    # The active types are still offered.
    assert ">Smoke</option>" in html
    assert ">Sanity</option>" in html


def test_type_picker_excludes_a_deactivated_type_the_case_does_not_have(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    assert _reloaded(db_session, case.id).type_id != _type(db_session, "Smoke").id
    smoke = _type(db_session, "Smoke")
    smoke.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "type_id").text

    assert ">Smoke" not in html


def test_owner_picker_follows_the_same_rule(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """Same rule as Type (spec.md §6): active users, plus the current owner
    when they have since been deactivated — a case never loses its owner by
    someone leaving."""
    case = test_cases[0]
    departed = create_user(db_session, "departed", TEST_PASSWORD)
    stranger = create_user(db_session, "stranger", TEST_PASSWORD)
    departed.is_active = False
    stranger.is_active = False
    case.owner_id = departed.id
    db_session.commit()

    html = _get_cell(authed_client, case.id, "owner_id").text

    assert f">{departed.username} (inactive)</option>" in html
    assert f">{stranger.username}" not in html
    # The signer-in is offered, and in the admin list's order (username).
    assert ">qa_lead</option>" in html


# --- the fragments -------------------------------------------------------------


def test_editor_is_a_fragment(authed_client: TestClient, test_cases: list[TestCase]) -> None:
    case = test_cases[0]
    for field in ("type_id", "is_automated", "owner_id", "jira_key"):
        response = _get_cell(authed_client, case.id, field)
        assert response.status_code == 200
        assert "<html" not in response.text
        assert "<nav" not in response.text


def test_editor_render_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """page=False (iteration 22): a fragment fetched between the write and
    the reload must not pop the flash, or the toast is eaten."""
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)
    # Clone sets a flash and 303s: the toast is pending for the next full page.
    clone = authed_client.post(f"/test-cases/{case.id}/clone", data={"csrf_token": csrf})
    assert clone.status_code == 303

    editor = _get_cell(authed_client, case.id, "type_id")
    assert editor.status_code == 200
    assert "data-toast" not in editor.text

    html = authed_client.get(LIST).text
    assert "data-toast" in html


# --- the list and the editor wiring ---------------------------------------------


def test_list_cells_are_buttons_that_open_the_editor(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """The display cell is a <button>, not a div with a click handler (25e,
    §3): keyboard-reachable, and it announces itself."""
    case = test_cases[0]
    html = authed_client.get(LIST).text
    for field in ("type_id", "is_automated", "owner_id", "jira_key"):
        assert f'hx-get="/test-cases/{case.id}/cell/{field}"' in html
    assert 'aria-label="Edit Type for TC-' in html
    assert 'aria-label="Edit Jira key for TC-' in html
    # The row menu's button is the only other trigger in the row's last cell;
    # the four editors are <button type="button">, per the §9 hand-cursor rule.
    assert "cursor-pointer" in html


def test_editor_saves_on_its_own_and_carries_the_original(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """The select saves on change, the text input on Enter or blur, and the
    editor carries the display cell it replaced — what Escape restores
    without a request (25e, §3)."""
    case = test_cases[0]
    select_html = _get_cell(authed_client, case.id, "type_id").text
    assert 'hx-trigger="change"' in select_html
    assert "autofocus" in select_html
    assert 'name="value"' in select_html
    assert "data-cell-original" in select_html
    # The CSRF token rides the editor's own form: a save is a write.
    assert 'name="csrf_token"' in select_html

    input_html = _get_cell(authed_client, case.id, "jira_key").text
    assert 'hx-trigger="keyup.enter, blur"' in input_html
    assert f'value="{case.jira_key}"' in input_html
