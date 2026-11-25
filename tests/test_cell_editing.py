"""Tests for inline cell editing (iteration 25e, spec.md §6 Inline editing, §7).

Three fields are editable from the list: Type, Automated, Owner. Team is
deliberately absent — it is 25f (changing a team clears the folder) — and the
Jira key went with its field (25e²): its route now 404s like any other
unknown field, and that absence is pinned below.

Expected values come from the spec: the field name is an allowlist (an
unknown field is a 404, not a writable column), and the Type and Owner
pickers offer active rows plus the case's own deactivated one.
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


# --- saving the three fields --------------------------------------------------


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

    response = _post_cell(authed_client, case.id, "type_id", str(case.type_id), csrf)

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
    the 404 is the answer, and nothing is written (25e, §1). jira_key was a
    route until 25e² removed the field; it now 404s like any other unknown
    field, and that absence is the point."""
    case = test_cases[0]
    before = _reloaded(db_session, case.id)
    csrf = _csrf_token(authed_client.get(LIST).text)

    for field in ("author_id", "created_at", "owner", "jira_key"):
        assert _get_cell(authed_client, case.id, field).status_code == 404
        assert _post_cell(authed_client, case.id, field, "1", csrf).status_code == 404

    after = _reloaded(db_session, case.id)
    assert after.author_id == before.author_id
    assert after.created_at == before.created_at
    assert after.owner_id == before.owner_id


def test_post_without_csrf_is_403_and_writes_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    before = _reloaded(db_session, case.id).type_id

    response = _post_cell(authed_client, case.id, "type_id", "1", None)

    assert response.status_code == 403
    assert _reloaded(db_session, case.id).type_id == before


def test_case_outside_the_allowlist_rules_applies_before_the_case_lookup(
    authed_client: TestClient, db_session: Session
) -> None:
    """An unknown field is a 404 even for a case that does not exist: the
    route does not exist for that field, full stop."""
    assert _get_cell(authed_client, 999999, "owner").status_code == 404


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
    for field in ("type_id", "is_automated", "owner_id"):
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
    for field in ("type_id", "is_automated", "owner_id"):
        assert f'hx-get="/test-cases/{case.id}/cell/{field}"' in html
    assert 'aria-label="Edit Type for TC-' in html
    # The row menu's button is the only other trigger in the row's last cell;
    # the three editors are <button type="button">, per the §9 hand-cursor rule.
    assert "cursor-pointer" in html


def _editor_form(html: str) -> str:
    """The editor's <form> tag: the element the save request belongs to."""
    match = re.search(r"<form [^>]*hx-post=[^>]*>", html)
    assert match, "no editor form with an hx-post verb"
    return match.group(0)


def test_editor_saves_on_its_own_and_carries_the_original(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """The editor's form carries the save trigger, the controls stay plain
    (they bubble their events to the form), and the editor carries the
    display cell it replaced — what Escape and clicking away restore
    without a request (25e, §3)."""
    case = test_cases[0]
    select_html = _get_cell(authed_client, case.id, "type_id").text
    assert "autofocus" in select_html
    assert 'name="value"' in select_html
    assert "data-cell-original" in select_html
    # The CSRF token rides the editor's own form: a save is a write.
    assert 'name="csrf_token"' in select_html


def test_editor_form_carries_verb_and_trigger_together(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """hx-post and hx-trigger must sit on the SAME element: htmx inherits
    hx-target and hx-swap but not a request verb, so a trigger on the
    control with the verb on the form never fires — the select's change
    was dead wiring when it sat on the control (25e)."""
    case = test_cases[0]
    for field in ("type_id", "is_automated", "owner_id"):
        html = _get_cell(authed_client, case.id, field).text
        form = _editor_form(html)
        assert f'hx-post="/test-cases/{case.id}/cell/{field}"' in form
        # Every editor is a select that commits on change (25e² removed the
        # only text input), so the form's trigger is change.
        assert 'hx-trigger="change"' in form
        # The trigger does not also sit on the control: one owner, one event.
        # The editor fragment has exactly one hx-trigger — the form's.
        assert html.count("hx-trigger=") == 1
