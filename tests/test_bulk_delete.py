"""Tests for bulk delete on the test case list (iteration 24, spec.md §7;
DECISIONS.md 2026-11-25).

Expected values come from the spec and the decision record: the confirmation
shows the COUNT and no names, both steps are POST and need a CSRF token, an
id that no longer exists is skipped and the flash counts what actually went,
and the `next` value is validated by the shared helper in
app/web/redirects.py — the one the theme toggle uses too.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.attachment import Attachment
from app.models.team import Team
from app.models.test_case import TestCase, TestStep
from app.models.user import User
from app.services import attachments as attachments_service

LIST = "/test-cases"
BULK_DELETE = "/test-cases/bulk-delete"
CONFIRM = "/test-cases/bulk-delete/confirm"
HX = {"HX-Request": "true"}
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _extra_case(db_session: Session, test_cases: list[TestCase]) -> TestCase:
    """A fourth case, so a delete of three cannot be mistaken for a wipe."""
    source = test_cases[0]
    case = TestCase(
        name="A case that must survive the bulk delete",
        type_id=source.type_id,
        team_id=source.team_id,
        owner_id=source.author_id,
        author_id=source.author_id,
    )
    db_session.add(case)
    db_session.commit()
    db_session.refresh(case)
    return case


def _author(db_session: Session) -> User:
    return db_session.scalars(select(User).where(User.username == "author")).one()


def _attach(db_session: Session, case: TestCase, payload: bytes = b"log line") -> Attachment:
    """An attachment row plus its file on disk, seeded directly."""
    stored_name = attachments_service.store(payload)
    row = Attachment(
        test_case_id=case.id,
        stored_name=stored_name,
        original_filename="run.log",
        size_bytes=len(payload),
        content_type="text/plain",
        uploaded_by_id=_author(db_session).id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _step1_htmx(
    authed_client: TestClient, ids: list[int], next_value: str
) -> tuple[TestClient, str]:
    """Step 1 through HTMX; returns (fragment response, its csrf token)."""
    csrf = _csrf(authed_client.get(LIST).text)
    response = authed_client.post(
        BULK_DELETE,
        headers=HX,
        data={"csrf_token": csrf, "next": next_value, "case_id": ids},
    )
    assert response.status_code == 200, f"confirmation failed: {response.status_code}"
    return response, _csrf(response.text)


def _confirm_htmx(
    authed_client: TestClient, ids: list[int], next_value: str
) -> TestClient:
    """Both steps through HTMX; returns the confirm response (a 204 + HX-Refresh)."""
    _, token = _step1_htmx(authed_client, ids, next_value)
    response = authed_client.post(
        CONFIRM, headers=HX, data={"csrf_token": token, "next": next_value, "case_id": ids}
    )
    assert response.status_code == 204, f"confirm failed: {response.status_code}"
    return response


def _confirm_non_htmx(
    authed_client: TestClient, ids: list[int], next_value: str
) -> TestClient:
    """A hand-built step 2 with no step 1: the URL still accepts a form POST
    (spec.md §4), and the csrf token comes from any page."""
    response = authed_client.post(
        CONFIRM,
        data={
            "csrf_token": _csrf(authed_client.get(LIST).text),
            "next": next_value,
            "case_id": ids,
        },
    )
    assert response.status_code == 303, f"confirm failed: {response.status_code}"
    return response


# --- the list page -------------------------------------------------------------


def test_rows_carry_a_named_checkbox_and_a_named_select_all(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST).text
    for case in test_cases:
        # Which case the row's checkbox selects — a bare checkbox in a table
        # is ambiguous to everyone, not only to screen readers.
        assert (
            f'<input type="checkbox" name="case_id" value="{case.id}" '
            f'aria-label="Select TC-{case.id}">' in html
        )
    # What the header's covers: the rows SHOWN, which under a filter is not
    # the whole table.
    assert 'aria-label="Select all test cases shown"' in html
    # The table lives in its own POST form, and it is NOT inside the filter
    # form: nesting a form is invalid HTML and the browser drops the inner one.
    assert 'id="bulk-delete-form"' in html
    assert 'action="/test-cases/bulk-delete"' in html
    filter_form = html.index('<form method="get" action="/test-cases"')
    bulk_form = html.index('id="bulk-delete-form"')
    table = html.index("TC-1")
    assert filter_form < bulk_form < table
    # The Delete control sits in the selection bar (25d; the action bar's
    # button it replaced was 24's), outside the form it reaches.
    match = re.search(r'<button[^>]*form="bulk-delete-form"[^>]*>', html)
    assert match, "the Delete control must reach the form via the form= attribute"
    # 24b: with JavaScript the same form posts through HTMX into the shared
    # dialog; method+action stay, so without it the flow still works natively.
    assert 'hx-post="/test-cases/bulk-delete"' in html
    assert 'hx-target="#dialog"' in html


def test_delete_control_is_not_offered_when_there_is_nothing_to_select(
    authed_client: TestClient, db_session: Session
) -> None:
    for case in db_session.scalars(select(TestCase)).all():
        db_session.delete(case)
    db_session.commit()
    html = authed_client.get(LIST).text
    assert 'form="bulk-delete-form"' not in html


# --- the two steps -------------------------------------------------------------


def test_confirming_deletes_exactly_the_selected_and_leaves_the_rest(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    survivor = _extra_case(db_session, test_cases)
    ids = [case.id for case in test_cases]

    _confirm_htmx(authed_client, ids, "/test-cases")

    db_session.expire_all()
    for case_id in ids:
        assert db_session.get(TestCase, case_id) is None
        steps = db_session.scalars(select(TestStep).where(TestStep.test_case_id == case_id)).all()
        assert steps == []
    assert db_session.get(TestCase, survivor.id) is not None
    # The flash counts what went, in the plural wording.
    html = authed_client.get(LIST).text
    assert "3 test cases deleted" in html


def test_confirmation_shows_the_count_and_no_names(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # The count-only confirmation is the decision on record
    # (DECISIONS.md 2026-11-25): assert the absence, since that is the
    # decision being held.
    html, _ = _step1_htmx(authed_client, [case.id for case in test_cases], "/test-cases")
    html = html.text
    assert "Delete 3 test cases?" in html
    for case in test_cases:
        assert case.name not in html
    # The selection rides hidden fields, never the URL.
    assert "case_id" in html
    assert "?" not in re.search(r'action="(/test-cases/bulk-delete/confirm[^"]*)"', html).group(1)
    assert "cannot be undone" in html.lower()


def test_confirmation_carries_the_selection_as_hidden_fields(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html, _ = _step1_htmx(
        authed_client, [test_cases[0].id, test_cases[1].id], "/test-cases"
    )
    html = html.text
    assert f'name="case_id" value="{test_cases[0].id}"' in html
    assert f'name="case_id" value="{test_cases[1].id}"' in html
    assert f'name="case_id" value="{test_cases[2].id}"' not in html


def test_attachment_rows_and_files_go_with_the_cases(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    from app.core.config import get_settings

    case = test_cases[0]
    row = _attach(db_session, case)
    file_path = Path(get_settings().UPLOAD_DIR) / row.stored_name
    assert file_path.is_file()

    _confirm_htmx(authed_client, [case.id], "/test-cases")

    db_session.expire_all()
    assert db_session.get(TestCase, case.id) is None
    attachments = db_session.scalars(select(Attachment)).all()
    assert attachments == []
    assert not file_path.exists()


def test_an_id_that_no_longer_exists_is_skipped_not_an_error(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    response = _confirm_htmx(authed_client, [test_cases[0].id, 999999], "/test-cases")
    assert response.status_code == 204

    db_session.expire_all()
    assert db_session.get(TestCase, test_cases[0].id) is None
    for case in test_cases[1:]:
        assert db_session.get(TestCase, case.id) is not None
    # The flash counts only what went: one, in the singular wording.
    html = authed_client.get(LIST).text
    assert "1 test case deleted" in html
    assert "2 test cases deleted" not in html


def test_non_htmx_step1_redirects_to_the_list_and_deletes_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # spec.md §4 (24b follow-up): the web UI requires JavaScript, and a plain
    # browser gets a redirect to the list — the shape /test-cases/new and
    # /edit use — never an unstyled fallback (DECISIONS.md 2026-11-11). A
    # selection in hand changes nothing: the confirmation is a dialog's
    # contents, and a plain browser cannot open the dialog.
    csrf = _csrf(authed_client.get(LIST).text)
    for ids in ([], [case.id for case in test_cases]):
        response = authed_client.post(
            BULK_DELETE, data={"csrf_token": csrf, "next": "/test-cases", "case_id": ids}
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/test-cases"
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is not None


def test_a_hand_built_step2_still_deletes(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # spec.md §4's kept rule: every operation is a URL that accepts a form
    # POST. Step 1 is gone for plain browsers, but step 2 still stands on its
    # own — the csrf token comes from any page.
    response = _confirm_non_htmx(authed_client, [test_cases[0].id], "/test-cases")
    assert response.headers["location"] == "/test-cases"
    db_session.expire_all()
    assert db_session.get(TestCase, test_cases[0].id) is None
    for case in test_cases[1:]:
        assert db_session.get(TestCase, case.id) is not None


def test_confirming_an_empty_selection_deletes_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # A hand-built POST: nothing ever offers it, but it must not 500 and
    # must not delete — it redirects like everything else plain now does.
    response = authed_client.post(
        CONFIRM,
        data={"csrf_token": _csrf(authed_client.get(LIST).text), "next": "/test-cases"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/test-cases"
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is not None


def test_a_broken_case_id_is_ignored_not_an_error(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    csrf = _csrf(authed_client.get(LIST).text)
    response = authed_client.post(
        BULK_DELETE,
        headers=HX,
        data={
            "csrf_token": csrf,
            "next": "/test-cases",
            "case_id": ["not-an-id", test_cases[0].id],
        },
    )
    assert response.status_code == 200
    assert "Delete 1 test case?" in response.text
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is not None


# --- the dialog (iteration 24b) --------------------------------------------------


def test_step1_returns_a_dialog_fragment_for_htmx(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    response = authed_client.post(
        BULK_DELETE,
        headers=HX,
        data={
            "csrf_token": _csrf(authed_client.get(LIST).text),
            "next": "/test-cases",
            "case_id": [case.id for case in test_cases],
        },
    )
    assert response.status_code == 200
    html = response.text
    # The dialog's contents, not a page: no doctype, no nav, no base chrome.
    assert "<html" not in html
    assert "<nav" not in html
    # The count-only confirmation is intact (DECISIONS.md 2026-11-25).
    assert "Delete 3 test cases?" in html
    for case in test_cases:
        assert case.name not in html
    # The selection still rides hidden fields in the confirm form.
    for case in test_cases:
        assert f'name="case_id" value="{case.id}"' in html
    _csrf(html)  # the confirm form must carry the token
    # 25a: the × travels with the fragment and closes through
    # requestClose(), never close() — the guard must not be skippable.
    assert 'aria-label="Close"' in html
    assert ".close()" not in html


def test_step2_answers_refresh_with_flash(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    csrf = _csrf(authed_client.get(LIST).text)
    authed_client.post(
        BULK_DELETE,
        headers=HX,
        data={"csrf_token": csrf, "next": "/test-cases", "case_id": [c.id for c in test_cases]},
    )
    response = authed_client.post(
        CONFIRM,
        headers=HX,
        data={"csrf_token": csrf, "next": "/test-cases", "case_id": [c.id for c in test_cases]},
    )
    assert response.status_code == 204
    assert response.headers["HX-Refresh"] == "true"
    assert response.text == ""
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is None
    # The flash reports what went, on the list the reload brings back.
    html = authed_client.get(LIST).text
    assert "data-toast" in html
    assert "3 test cases deleted" in html


def test_empty_selection_through_htmx_returns_a_message_fragment(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The bug 16 hit with the folder redirect: a full page swapped into the
    # dialog. The message rides the fragment instead (24b, section 3) — the
    # 204-no-swap alternative leaves a dead click with no explanation.
    response = authed_client.post(
        BULK_DELETE,
        headers=HX,
        data={"csrf_token": _csrf(authed_client.get(LIST).text), "next": "/test-cases"},
    )
    assert response.status_code == 200
    assert "<html" not in response.text
    assert "Select at least one test case" in response.text
    assert "Delete 0" not in response.text
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is not None


def test_confirmation_fragment_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The page=False rule (iteration 22, section 1) on the new fragment call
    # site: a fragment fetched between the write and the reload must not pop
    # the flash the user is about to see.
    csrf = _csrf(authed_client.get(LIST).text)
    response = authed_client.post(
        CONFIRM, headers=HX, data={"csrf_token": csrf, "case_id": [test_cases[0].id]}
    )
    assert response.status_code == 204
    fragment = authed_client.post(
        BULK_DELETE, headers=HX, data={"csrf_token": csrf, "case_id": [test_cases[1].id]}
    )
    assert fragment.status_code == 200
    assert "data-toast" not in fragment.text
    html = authed_client.get(LIST).text
    assert "data-toast" in html
    assert "1 test case deleted" in html


# --- auth ------------------------------------------------------------------------


def test_either_step_without_csrf_returns_403_and_deletes_nothing(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    for path in (BULK_DELETE, CONFIRM):
        response = authed_client.post(path, data={"case_id": [case.id for case in test_cases]})
        assert response.status_code == 403, f"{path} must reject a missing token"
    db_session.expire_all()
    for case in test_cases:
        assert db_session.get(TestCase, case.id) is not None


def test_bulk_delete_requires_login(client: TestClient, test_cases: list[TestCase]) -> None:
    for path in (BULK_DELETE, CONFIRM):
        response = client.post(path, data={"case_id": [test_cases[0].id]})
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


# --- the next guard (shared with the theme toggle) --------------------------------


@pytest.mark.parametrize(
    "next_value",
    ["//evil.example", "/\\evil.example", "/test-cases\r\nX-Injected: 1"],
)
def test_unsafe_next_falls_back_to_the_list(
    authed_client: TestClient, test_cases: list[TestCase], next_value: str
) -> None:
    # The guard now bites on the non-HTMX confirm (the 303's target): the
    # HTMX answer is HX-Refresh, which reloads the page and ignores next.
    response = _confirm_non_htmx(authed_client, [test_cases[0].id], next_value)
    assert response.headers["location"] == "/test-cases"


def test_a_real_filtered_path_is_honoured(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    team = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    next_value = f"/test-cases?team_id={team.id}"

    # The step-1 fragment carries the filtered path into the hidden field
    # (the dialog's Cancel is a close, so the return target matters to the
    # non-HTMX confirm only).
    fragment, token = _step1_htmx(authed_client, [test_cases[0].id], next_value)
    assert f'name="next" value="{next_value}"' in fragment.text
    # And the post-delete redirect honours it.
    response = authed_client.post(
        CONFIRM,
        data={"csrf_token": token, "next": next_value, "case_id": [test_cases[0].id]},
    )
    assert response.status_code == 303
    assert response.headers["location"] == next_value
