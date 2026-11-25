"""Tests for attachments, iterations 20a and 20b (spec.md §6, §7; DECISIONS.md
2026-11-20).

Covered here: the table and storage, uploading from the create dialog and the
edit dialog, the download route, deleting one attachment, the detail page
listing, the filename sanitising and the header construction.

Expected values come from the spec: at most 10 attachments per case, each at
most 10 MB; downloads are always application/octet-stream with
Content-Disposition: attachment; a file missing from disk must not break the
detail page.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.attachment import Attachment
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.services import attachments as attachments_service
from app.web.forms import AttachmentUploadForm, field_errors
from tests.conftest import set_settings

NEW = "/test-cases/new"
CREATE = "/test-cases"
HX = {"HX-Request": "true"}
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _valid_data(authed_client: TestClient, db_session: Session) -> dict:
    types = {t.name: t for t in db_session.scalars(select(TestCaseType)).all()}
    team = db_session.scalars(select(Team)).first()
    assert team is not None
    return {
        "csrf_token": _csrf(authed_client.get(NEW, headers=HX).text),
        "name": "Checkout succeeds with a valid card",
        "prerequisites": "",
        "description": "",
        "type_id": str(types["Regression"].id),
        "team_id": str(team.id),
        "jira_key": "",
        "step_action": ["Open the checkout page"],
        "step_expected_result": ["The page loads"],
    }


def _post_case(
    authed_client: TestClient,
    db_session: Session,
    files: list[tuple[str | None, bytes, str]] | None = None,
) -> "TestClient":
    """POST a valid create with (optionally) file parts; return the response."""
    # Multiple parts on one field: httpx takes a list of (field, file) pairs,
    # not a list under one key. A (None, ...) tuple sends an empty filename,
    # which is what a browser sends for an untouched file input.
    multipart = (
        [("files", (name, content, content_type)) for name, content, content_type in files]
        if files is not None
        else None
    )
    response = authed_client.post(
        CREATE,
        data=_valid_data(authed_client, db_session),
        files=multipart,
    )
    return response


# Nothing seeds teams; the create form needs one to be valid. Autouse so
# every route test in this module gets it; the session rolls it back.
@pytest.fixture(autouse=True)
def team(db_session: Session) -> Team:
    t = Team(name="Payments")
    db_session.add(t)
    db_session.commit()
    return t


def _uploads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point UPLOAD_DIR at a fresh directory for this test."""
    directory = tmp_path / "uploads"
    set_settings(monkeypatch, UPLOAD_DIR=str(directory))
    return directory


def _created_case(db_session: Session) -> TestCase:
    cases = list(db_session.scalars(select(TestCase)).all())
    assert len(cases) == 1
    return cases[0]


# --- AttachmentUploadForm: the model, tested directly --------------------------


def test_form_accepts_no_files() -> None:
    # An untouched file input is not an error: zero named parts is valid.
    assert AttachmentUploadForm(files=[]).files == []


def test_form_rejects_eleven_files() -> None:
    with pytest.raises(ValidationError) as exc:
        AttachmentUploadForm(files=[{"filename": f"f{i}.txt", "size": 1} for i in range(11)])
    assert field_errors(exc.value)["files"] == "At most 10 attachments per test case."


def test_form_rejects_an_oversized_file() -> None:
    with pytest.raises(ValidationError) as exc:
        AttachmentUploadForm(
            files=[{"filename": "big.bin", "size": attachments_service.MAX_FILE_BYTES + 1}]
        )
    assert field_errors(exc.value)["files"] == "Each attachment must be 10 MB or smaller."


def test_form_rejects_a_zero_byte_file() -> None:
    with pytest.raises(ValidationError) as exc:
        AttachmentUploadForm(files=[{"filename": "empty.txt", "size": 0}])
    assert field_errors(exc.value)["files"] == "Each attachment must be a non-empty file."


def test_form_caps_the_filename_at_255_and_strips_bidirectional_overrides() -> None:
    long_name = "a" * 300
    tricky = "invoice\u202egnp.exe"
    form = AttachmentUploadForm(
        files=[{"filename": long_name, "size": 1}, {"filename": tricky, "size": 1}]
    )
    assert form.files[0].filename == "a" * 255
    # U+202E (right-to-left override) is gone; the visible name stays intact.
    assert form.files[1].filename == "invoicegnp.exe"


def test_form_rejects_control_characters_in_the_filename() -> None:
    form = AttachmentUploadForm(files=[{"filename": "a\nb\rc.txt", "size": 1}])
    assert form.files[0].filename == "abc.txt"


# --- creating a case with files --------------------------------------------------


def test_create_with_two_files_stores_two_rows_and_two_files(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[
            ("log.txt", b"x" * 100, "text/plain"),
            ("shot.png", b"y" * 50, "image/png"),
        ],
    )
    assert response.status_code == 204
    assert response.headers["HX-Refresh"] == "true"
    assert "HX-Redirect" not in response.headers

    rows = list(db_session.scalars(select(Attachment)).all())
    assert [row.original_filename for row in rows] == ["log.txt", "shot.png"]
    by_name = {row.original_filename: row for row in rows}
    assert by_name["log.txt"].size_bytes == 100
    assert by_name["log.txt"].content_type == "text/plain"
    assert by_name["shot.png"].content_type == "image/png"
    assert all(row.test_case_id == _created_case(db_session).id for row in rows)
    assert all(row.uploaded_by_id for row in rows)

    on_disk = sorted(path.name for path in uploads.iterdir())
    assert on_disk == sorted(row.stored_name for row in rows)
    for row in rows:
        # The stored name is generated, differs from the submitted one, and
        # carries no extension (spec.md §6).
        assert row.stored_name != row.original_filename
        assert "." not in row.stored_name
        assert (uploads / row.stored_name).read_bytes() == {
            "log.txt": b"x" * 100,
            "shot.png": b"y" * 50,
        }[row.original_filename]


def test_eleven_files_rejected_and_nothing_written(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[(f"f{i}.txt", b"data", "text/plain") for i in range(11)],
    )
    assert response.status_code == 400
    assert "At most 10 attachments per test case." in response.text
    assert list(db_session.scalars(select(Attachment)).all()) == []
    assert not uploads.exists() or not list(uploads.iterdir())
    # The case is not created either: the files failed before the write.
    assert list(db_session.scalars(select(TestCase)).all()) == []


def test_eleven_mb_file_rejected_and_nothing_written(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[
            ("big.bin", b"a" * (attachments_service.MAX_FILE_BYTES + 1), "application/octet-stream")
        ],
    )
    assert response.status_code == 400
    assert "Each attachment must be 10 MB or smaller." in response.text
    assert list(db_session.scalars(select(Attachment)).all()) == []
    assert not uploads.exists() or not list(uploads.iterdir())
    assert list(db_session.scalars(select(TestCase)).all()) == []


def test_zero_byte_file_rejected_and_nothing_stored(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client, db_session, files=[("empty.txt", b"", "text/plain")]
    )
    assert response.status_code == 400
    assert "Each attachment must be a non-empty file." in response.text
    assert not uploads.exists() or not list(uploads.iterdir())
    assert list(db_session.scalars(select(TestCase)).all()) == []


def test_empty_filename_parts_are_skipped_and_create_no_rows(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    # (None, ...) is what a browser sends for an untouched file input: the
    # part arrives with an empty filename.
    response = _post_case(
        authed_client,
        db_session,
        files=[(None, b"data", "text/plain"), ("a.txt", b"hello", "text/plain")],
    )
    assert response.status_code == 204
    rows = list(db_session.scalars(select(Attachment)).all())
    assert [row.original_filename for row in rows] == ["a.txt"]
    assert [path.name for path in uploads.iterdir()] == [rows[0].stored_name]


def test_long_and_tricky_filenames_are_stored_sanitised(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    long_name = "a" * 300
    response = _post_case(
        authed_client,
        db_session,
        files=[(long_name, b"1", "text/plain"), ("invoice\u202egnp.exe", b"2", "text/plain")],
    )
    assert response.status_code == 204
    rows = {row.original_filename: row for row in db_session.scalars(select(Attachment)).all()}
    assert set(rows) == {"a" * 255, "invoicegnp.exe"}
    # Nothing outside UPLOAD_DIR was written, and only the hex names exist.
    for name in rows:
        assert (uploads / rows[name].stored_name).is_file()
    assert len(list(uploads.iterdir())) == 2


def test_error_rerender_says_to_reselect_the_files(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[(f"f{i}.txt", b"data", "text/plain") for i in range(11)],
    )
    assert response.status_code == 400
    assert "Please re-select your files" in response.text


def test_form_partial_carries_the_dropzone(authed_client: TestClient) -> None:
    html = authed_client.get(NEW, headers=HX).text
    assert 'enctype="multipart/form-data"' in html
    assert 'type="file"' in html
    assert "multiple" in html
    assert "opacity-0" in html
    assert "data-chosen-files" in html


# --- the Content-Length ceiling: middleware --------------------------------------


def test_request_over_the_ceiling_gets_413(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    # One file over the ceiling: the multipart body is bigger than the
    # ceiling, so the middleware must answer 413 before anything is read.
    blob = b"a" * attachments_service.UPLOAD_BODY_CEILING
    response = _post_case(
        authed_client, db_session, files=[("huge.bin", blob, "application/octet-stream")]
    )
    assert response.status_code == 413
    assert list(db_session.scalars(select(TestCase)).all()) == []
    assert not uploads.exists() or not list(uploads.iterdir())


def test_middleware_413s_before_the_body_is_read() -> None:
    import asyncio

    from app.main import UploadSizeMiddleware

    state = {"inner_called": False, "body_received": False}

    async def inner(scope, receive, send) -> None:
        state["inner_called"] = True
        from starlette.responses import Response

        await Response(status_code=200)(scope, receive, send)

    middleware = UploadSizeMiddleware(inner)

    async def run() -> tuple[int, bytes]:
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/test-cases",
            "headers": [(b"content-length", b"9999999999")],
        }

        async def receive() -> dict:
            state["body_received"] = True
            return {"type": "http.request", "body": b"", "more_body": False}

        sent: list[dict] = []

        async def send(message: dict) -> None:
            sent.append(message)

        await middleware(scope, receive, send)
        assert sent[0]["type"] == "http.response.start"
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return sent[0]["status"], body

    status, body = asyncio.run(run())
    assert status == 413
    # The body is never parsed — receive is not even consumed: that is the
    # point of doing this in middleware (20a, section 4).
    assert not state["inner_called"]
    assert not state["body_received"]


def test_middleware_ignores_other_routes() -> None:
    import asyncio

    from app.main import UploadSizeMiddleware

    state = {"inner_called": False}

    async def inner(scope, receive, send) -> None:
        state["inner_called"] = True
        from starlette.responses import Response

        await Response(status_code=200)(scope, receive, send)

    middleware = UploadSizeMiddleware(inner)

    async def run(path: str) -> None:
        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": [(b"content-length", b"9999999999")],
        }

        async def receive() -> dict:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict) -> None:
            pass

        await middleware(scope, receive, send)

    for path in ("/login", "/admin/users", "/folders"):
        state["inner_called"] = False
        asyncio.run(run(path))
        assert state["inner_called"]


# --- the download route ----------------------------------------------------------


def _case_with_file(
    authed_client: TestClient,
    db_session: Session,
    filename: str = "log.txt",
    content: bytes = b"some log",
    content_type: str = "text/plain",
) -> tuple[TestCase, Attachment]:
    response = _post_case(
        authed_client, db_session, files=[(filename, content, content_type)]
    )
    assert response.status_code == 204
    case = _created_case(db_session)
    row = db_session.scalars(select(Attachment).where(Attachment.test_case_id == case.id)).one()
    return case, row


def test_download_is_always_a_forced_download_of_octet_stream(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "page.html", b"<html><body>hi</body></html>", "text/html"
    )
    response = authed_client.get(f"/test-cases/{case.id}/attachments/{row.id}")
    assert response.status_code == 200
    assert response.content == b"<html><body>hi</body></html>"
    # The file claimed text/html and got octet-stream (20a, section 5).
    assert response.headers["content-type"] == "application/octet-stream"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert "page.html" in disposition
    assert "filename*=UTF-8''" in disposition


def test_download_404s_for_an_attachment_of_another_case(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case_a, row = _case_with_file(authed_client, db_session)
    response_b = _post_case(authed_client, db_session)
    assert response_b.status_code == 204
    case_b = next(c for c in db_session.scalars(select(TestCase)).all() if c.id != case_a.id)
    response = authed_client.get(f"/test-cases/{case_b.id}/attachments/{row.id}")
    assert response.status_code == 404


def test_download_requires_login(
    client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No session at all: the gate answers before anything is read.
    response = client.get("/test-cases/1/attachments/1")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_missing_file_on_disk_is_a_404_but_not_a_crash(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session)
    (uploads / row.stored_name).unlink()
    response = authed_client.get(f"/test-cases/{case.id}/attachments/{row.id}")
    assert response.status_code == 404


def _row_id(stored_name: str, db_session: Session) -> int:
    rows = db_session.scalars(select(Attachment).where(Attachment.stored_name == stored_name)).all()
    return rows[0].id


def test_a_malicious_filename_cannot_break_the_content_disposition_header(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The header-injection case (20a, section 5).

    The row is seeded directly with quote, newline and carriage return in
    the filename, bypassing the upload-time sanitising, to prove the
    download route itself builds the header by encoding, not interpolation.
    """
    _uploads(tmp_path, monkeypatch)
    response = _post_case(authed_client, db_session)
    assert response.status_code == 204
    case = _created_case(db_session)
    stored_name = attachments_service.store(b"payload")
    evil = 'a".txt\r\nX-Injected: 1'
    db_session.add(
        Attachment(
            test_case_id=case.id,
            stored_name=stored_name,
            original_filename=evil,
            size_bytes=len(b"payload"),
            content_type="text/plain",
            uploaded_by_id=case.author_id,
        )
    )
    db_session.commit()

    row_id = _row_id(stored_name, db_session)
    response = authed_client.get(f"/test-cases/{case.id}/attachments/{row_id}")
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    # The encoded form percent-encodes the quote and the line breaks.
    assert "%22" in disposition
    assert "%0D%0A" in disposition
    assert "\r" not in disposition
    assert "\n" not in disposition
    # No extra header appeared: walk the raw headers, not the parsed view.
    raw_names = [name.lower() for name, _ in response.headers.raw]
    assert b"x-injected" not in raw_names
    assert raw_names.count(b"content-disposition") == 1

    # The detail page displays the quote as an entity, not as live markup.
    detail = authed_client.get(f"/test-cases/{case.id}").text
    assert 'a&#34;.txt' in detail


def test_path_traversal_and_script_filenames_round_trip(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[
            ("../../evil.txt", b"one", "text/plain"),
            ("<script>alert(1)</script>-quoted.txt", b"two", "text/plain"),
        ],
    )
    assert response.status_code == 204
    case = _created_case(db_session)
    rows = list(
        db_session.scalars(select(Attachment).where(Attachment.test_case_id == case.id)).all()
    )
    assert [row.original_filename for row in rows] == [
        "../../evil.txt",
        "<script>alert(1)</script>-quoted.txt",
    ]
    # The disk holds only the generated hex names, inside UPLOAD_DIR.
    on_disk = {path.name for path in uploads.iterdir()}
    assert on_disk == {row.stored_name for row in rows}
    assert not (tmp_path / "evil.txt").exists()

    # The detail page displays the names, escaped: no live script, no link
    # pointing outside the attachments route.
    detail = authed_client.get(f"/test-cases/{case.id}").text
    assert "<script>alert(1)</script>" not in detail
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail
    assert "evil.txt" in detail
    for row in rows:
        assert f"/test-cases/{case.id}/attachments/{row.id}" in detail
    # Both downloads still work: the names never touched the path.
    for row in rows:
        download = authed_client.get(f"/test-cases/{case.id}/attachments/{row.id}")
        assert download.status_code == 200
        assert download.headers["content-disposition"].startswith("attachment")


# --- deleting a case also deletes its files --------------------------------------


def test_deleting_a_case_removes_its_rows_and_its_files(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session)
    assert (uploads / row.stored_name).is_file()
    token = _csrf(authed_client.get(f"/test-cases/{case.id}/delete", headers=HX).text)
    response = authed_client.post(
        f"/test-cases/{case.id}/delete", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert list(db_session.scalars(select(Attachment)).all()) == []
    assert not list(uploads.iterdir())
    assert db_session.get(TestCase, case.id) is None


def test_deleting_a_case_whose_file_is_missing_from_disk_still_succeeds(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session)
    (uploads / row.stored_name).unlink()
    token = _csrf(authed_client.get(f"/test-cases/{case.id}/delete", headers=HX).text)
    response = authed_client.post(
        f"/test-cases/{case.id}/delete", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert db_session.get(TestCase, case.id) is None
    assert list(db_session.scalars(select(Attachment)).all()) == []


# --- uploading from the edit dialog ----------------------------------------------


def _post_update(
    authed_client: TestClient,
    db_session: Session,
    case: TestCase,
    files: list[tuple[str | None, bytes, str]] | None = None,
) -> "TestClient":
    """POST a valid update with (optionally) file parts; return the response."""
    multipart = (
        [("files", (name, content, content_type)) for name, content, content_type in files]
        if files is not None
        else None
    )
    return authed_client.post(
        f"/test-cases/{case.id}", data=_valid_data(authed_client, db_session), files=multipart
    )


def _case_with_n_files(
    authed_client: TestClient, db_session: Session, count: int
) -> TestCase:
    """A case with `count` stored attachments (direct rows; no upload POST)."""
    _post_case(authed_client, db_session)
    case = _created_case(db_session)
    for i in range(count):
        stored_name = attachments_service.store(b"old")
        db_session.add(
            Attachment(
                test_case_id=case.id,
                stored_name=stored_name,
                original_filename=f"existing{i}.txt",
                size_bytes=3,
                content_type="text/plain",
                uploaded_by_id=case.author_id,
            )
        )
    db_session.commit()
    return case


def test_update_with_two_files_adds_them_and_keeps_the_existing(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, existing = _case_with_file(authed_client, db_session, "old.txt", b"old")
    response = _post_update(
        authed_client,
        db_session,
        case,
        files=[("a.txt", b"111", "text/plain"), ("b.txt", b"222", "text/plain")],
    )
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"
    rows = list(
        db_session.scalars(select(Attachment).where(Attachment.test_case_id == case.id)).all()
    )
    assert [row.original_filename for row in rows] == ["old.txt", "a.txt", "b.txt"]
    # Adding never replaces: the old row and its file are both intact.
    assert existing.id in {row.id for row in rows}
    assert (uploads / existing.stored_name).read_bytes() == b"old"
    assert {path.name for path in uploads.iterdir()} == {row.stored_name for row in rows}


def test_case_at_the_count_cap_rejects_more_and_writes_nothing(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case = _case_with_n_files(authed_client, db_session, 9)
    before = sorted(path.name for path in uploads.iterdir())
    assert len(before) == 9
    response = _post_update(
        authed_client,
        db_session,
        case,
        files=[("one.txt", b"x", "text/plain"), ("two.txt", b"y", "text/plain")],
    )
    assert response.status_code == 400
    # The message names BOTH numbers: an empty-looking drop zone with "too
    # many files" would be baffling (20b, section 1).
    assert "already has 9 files" in response.text
    assert "can add 1 more" in response.text
    # The nine are kept, and the directory is byte-for-byte unchanged — no
    # new file was written before the count was checked.
    rows = list(
        db_session.scalars(select(Attachment).where(Attachment.test_case_id == case.id)).all()
    )
    assert len(rows) == 9
    after = sorted(path.name for path in uploads.iterdir())
    assert after == before
    # A 400 loses the chosen files exactly as it does on create.
    assert "Please re-select your files" in response.text


def test_edit_fragment_lists_the_existing_attachments_without_delete(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    html = authed_client.get(f"/test-cases/{case.id}/edit", headers=HX).text
    # Name and size, above the drop zone, so "you can add N more" is
    # readable against what is already there (20b, section 2).
    assert "report.har" in html
    assert "2.0 KB" in html
    assert "report.har" in html.split('name="files"')[0]
    # Read-only: the edit dialog offers no delete control.
    assert f"/attachments/{row.id}/delete" not in html


def test_create_fragment_has_no_existing_attachments_list(authed_client: TestClient) -> None:
    html = authed_client.get(NEW, headers=HX).text
    assert "Existing files" not in html


# --- deleting one attachment -------------------------------------------------------


def test_detail_offers_a_delete_per_row(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert f"/test-cases/{case.id}/attachments/{row.id}/delete" in html


def test_confirm_fragment_shows_the_filename_and_the_warning(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 24b: the confirmation is the dialog's contents — a fragment, and a
    # plain GET to the URL follows the case-delete precedent and redirects.
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    response = authed_client.get(
        f"/test-cases/{case.id}/attachments/{row.id}/delete", headers=HX
    )
    assert response.status_code == 200
    assert "<html" not in response.text
    assert "<nav" not in response.text
    assert "report.har" in response.text
    assert "cannot be undone" in response.text.lower()
    _csrf(response.text)  # the delete form must carry a token
    # An attachment that is not the case's is a 404, the download's rule.
    response_b = _post_case(authed_client, db_session)
    assert response_b.status_code == 204
    other = next(c for c in db_session.scalars(select(TestCase)).all() if c.id != case.id)
    foreign = authed_client.get(f"/test-cases/{other.id}/attachments/{row.id}/delete")
    assert foreign.status_code == 404


def test_plain_get_of_the_confirmation_redirects_to_the_detail(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session)
    response = authed_client.get(f"/test-cases/{case.id}/attachments/{row.id}/delete")
    assert response.status_code == 303
    assert response.headers["location"] == f"/test-cases/{case.id}"


def test_delete_removes_the_row_and_the_file_and_backs_to_the_detail(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    token = _csrf(
        authed_client.get(
            f"/test-cases/{case.id}/attachments/{row.id}/delete", headers=HX
        ).text
    )
    response = authed_client.post(
        f"/test-cases/{case.id}/attachments/{row.id}/delete", data={"csrf_token": token}
    )
    # Non-HTMX: the 303 back to the detail is unchanged (24b).
    assert response.status_code == 303
    assert response.headers["location"] == f"/test-cases/{case.id}"
    assert list(db_session.scalars(select(Attachment))) == []
    assert not list(uploads.iterdir())


def test_confirming_through_htmx_answers_refresh_with_flash(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session)
    assert (uploads / row.stored_name).is_file()
    token = _csrf(
        authed_client.get(
            f"/test-cases/{case.id}/attachments/{row.id}/delete", headers=HX
        ).text
    )
    response = authed_client.post(
        f"/test-cases/{case.id}/attachments/{row.id}/delete",
        headers=HX,
        data={"csrf_token": token},
    )
    assert response.status_code == 204
    assert response.headers["HX-Refresh"] == "true"
    assert response.text == ""
    assert db_session.get(Attachment, row.id) is None
    assert not list(uploads.iterdir())
    # The flash reports the delete on the detail the reload brings back.
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert "data-toast" in html
    assert "File deleted" in html


def test_confirmation_fragment_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The page=False rule (iteration 22, section 1) on the new fragment call
    # site: a confirmation fetched between a write and the reload must not
    # pop the flash.
    _uploads(tmp_path, monkeypatch)
    response = _post_case(
        authed_client,
        db_session,
        files=[("a.log", b"a", "text/plain"), ("b.log", b"b", "text/plain")],
    )
    assert response.status_code == 204
    case = _created_case(db_session)
    rows = list(
        db_session.scalars(select(Attachment).where(Attachment.test_case_id == case.id)).all()
    )
    first, second = sorted(rows, key=lambda row: row.original_filename)
    response = authed_client.post(
        f"/test-cases/{case.id}/attachments/{first.id}/delete",
        headers=HX,
        data={"csrf_token": _csrf(authed_client.get(f"/test-cases/{case.id}").text)},
    )
    assert response.status_code == 204
    fragment = authed_client.get(
        f"/test-cases/{case.id}/attachments/{second.id}/delete", headers=HX
    )
    assert fragment.status_code == 200
    assert "data-toast" not in fragment.text
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert "data-toast" in html
    assert "File deleted" in html


def test_deleting_an_attachment_whose_file_is_missing_from_disk_still_removes_the_row(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session, "gone.log", b"data", "text/plain")
    (uploads / row.stored_name).unlink()
    token = _csrf(
        authed_client.get(
            f"/test-cases/{case.id}/attachments/{row.id}/delete", headers=HX
        ).text
    )
    response = authed_client.post(
        f"/test-cases/{case.id}/attachments/{row.id}/delete", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert db_session.get(Attachment, row.id) is None


def test_delete_without_csrf_is_a_403_and_the_attachment_survives(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    response = authed_client.post(f"/test-cases/{case.id}/attachments/{row.id}/delete")
    assert response.status_code == 403
    assert db_session.get(Attachment, row.id) is not None
    assert (uploads / row.stored_name).is_file()


def test_deleting_an_attachment_of_another_case_is_a_404_and_it_survives(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case_a, row_a = _case_with_file(authed_client, db_session, "case-a.log", b"a")
    response_b = _post_case(authed_client, db_session)
    assert response_b.status_code == 204
    case_b = next(c for c in db_session.scalars(select(TestCase)).all() if c.id != case_a.id)
    token = _csrf(authed_client.get(f"/test-cases/{case_b.id}/delete", headers=HX).text)
    response = authed_client.post(
        f"/test-cases/{case_b.id}/attachments/{row_a.id}/delete", data={"csrf_token": token}
    )
    assert response.status_code == 404
    assert db_session.get(Attachment, row_a.id) is not None
    assert (uploads / row_a.stored_name).is_file()


# --- the detail page --------------------------------------------------------------


def test_detail_lists_the_attachments_with_size_uploader_and_link(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(
        authed_client, db_session, "report.har", b"x" * 2048, "application/json"
    )
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert "Files" in html
    assert "report.har" in html
    assert f"/test-cases/{case.id}/attachments/{row.id}" in html
    assert "2.0 KB" in html
    assert "qa_lead" in html  # the uploader, from the authed_client fixture
    assert "No files attached." not in html


def test_detail_empty_state_matches_the_steps_block(
    authed_client: TestClient, db_session: Session
) -> None:
    _post_case(authed_client, db_session)
    case = _created_case(db_session)
    html = authed_client.get(f"/test-cases/{case.id}").text
    assert "No files attached." in html


def test_detail_renders_a_row_whose_file_is_missing_from_disk(
    authed_client: TestClient, db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uploads = _uploads(tmp_path, monkeypatch)
    case, row = _case_with_file(authed_client, db_session, "gone.log", b"data", "text/plain")
    (uploads / row.stored_name).unlink()
    response = authed_client.get(f"/test-cases/{case.id}")
    assert response.status_code == 200
    # The row still renders — a broken page is worse than a dead link.
    assert "gone.log" in response.text
    assert f"/test-cases/{case.id}/attachments/{row.id}" in response.text
