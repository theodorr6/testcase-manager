"""The JSON API tests (spec.md §7, 21b).

Everything is exercised through TestClient with a bearer token — the same
way a command-line client will talk to this API (21c is written against
these shapes).
"""

import asyncio

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.attachment import Attachment
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services import api_tokens as token_service
from app.services import attachments as attachments_service
from app.services.users import create_user
from app.web.forms import AttachmentUploadForm, field_errors

PASSWORD = "correct-horse-battery-staple"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed(db_session: Session) -> tuple[Team, Folder]:
    """An active team with one folder. Types are the migration's seeds."""
    team = Team(name="Azimuth")
    db_session.add(team)
    db_session.commit()
    folder = Folder(team_id=team.id, name="Login flow")
    db_session.add(folder)
    db_session.commit()
    return team, folder


def _body(**overrides) -> dict[str, object]:
    """A valid POST /api/test-cases body (21b §4's example)."""
    body: dict[str, object] = {
        "external_id": "tests/auth/test_login.py::test_valid_login",
        "name": "Valid login with correct credentials",
        "team": "Azimuth",
        "folder": "Login flow",
        "type": "Sanity",
        "is_automated": True,
        "jira_key": "QA-1234",
        "prerequisites": "A registered active user exists.",
        "description": "Covers the happy path.",
        "steps": [
            {"action": "Open /login", "expected_result": "The login form is visible"},
        ],
    }
    body.update(overrides)
    return body


@pytest.fixture
def api_token(db_session: Session) -> tuple[User, str]:
    user = create_user(db_session, "api_caller", PASSWORD)
    _, token = token_service.mint_token(db_session, user, "laptop")
    return user, token


# --- every route is 401 without a token (21b acceptance) ----------------------


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("get", "/api/me", {}),
        ("get", "/api/teams", {}),
        ("get", "/api/types", {}),
        ("get", "/api/folders?team=Azimuth", {}),
        ("get", "/api/test-cases/1", {}),
        ("post", "/api/test-cases", {"json": _body()}),
        ("post", "/api/test-cases/1/attachments",
         {"files": {"file": ("a.txt", b"x", "text/plain")}}),
    ],
)
def test_every_api_route_401s_without_a_token(
    client, db_session: Session, method: str, path: str, kwargs: dict
) -> None:
    _seed(db_session)
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 401
    # RFC 7235, same as 21a: every 401 carries the retry header.
    assert response.headers["www-authenticate"] == "Bearer"


# --- POST /api/test-cases: create ---------------------------------------------


def test_create_returns_201_created_true_and_the_case_exists(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    team, folder = _seed(db_session)
    user, token = api_token

    response = client.post("/api/test-cases", json=_body(), headers=bearer(token))

    assert response.status_code == 201
    data = response.json()
    assert data["created"] is True
    case = db_session.scalar(select(TestCase))
    assert case is not None
    assert case.id == data["id"]
    assert data["display_id"] == f"TC-{case.id}"
    # The URL is built from the request's base URL, not a hardcoded host
    # (21b §4): TestClient's is http://testserver/.
    assert data["url"] == f"http://testserver/test-cases/{case.id}"
    assert case.team_id == team.id
    assert case.folder_id == folder.id
    assert case.type.name == "Sanity"
    assert case.external_id == "tests/auth/test_login.py::test_valid_login"
    # created_by is the token's user (21b acceptance), and the steps are in
    # submitted order.
    assert case.author_id == user.id
    assert [(step.position, step.action) for step in case.steps] == [
        (1, "Open /login")
    ]


def test_create_without_external_id_creates_a_new_case_each_time(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token
    body = _body()
    del body["external_id"]

    first = client.post("/api/test-cases", json=body, headers=bearer(token))
    second = client.post("/api/test-cases", json=body, headers=bearer(token))

    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["created"] is True and second.json()["created"] is True
    assert first.json()["id"] != second.json()["id"]
    assert db_session.scalar(select(func.count()).select_from(TestCase)) == 2


def test_create_is_case_insensitive_on_names(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    # Team, type and folder names are unique case-insensitively (8a/11a), so
    # a caller that got the casing wrong still resolves to the one row.
    team, _ = _seed(db_session)
    _, token = api_token

    response = client.post(
        "/api/test-cases",
        json=_body(team="azimuth", type="sanity", folder="login flow"),
        headers=bearer(token),
    )

    assert response.status_code == 201
    case = db_session.scalar(select(TestCase))
    assert case is not None
    assert case.team_id == team.id


# --- POST /api/test-cases: the upsert ------------------------------------------


def test_same_external_id_updates_in_place(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token
    first = client.post("/api/test-cases", json=_body(), headers=bearer(token))
    assert first.status_code == 201

    second = client.post(
        "/api/test-cases",
        json=_body(name="Renamed case", steps=[{"action": "A new step"}]),
        headers=bearer(token),
    )

    assert second.status_code == 200
    data = second.json()
    assert data["created"] is False
    assert data["id"] == first.json()["id"]
    # The case count does not change (21b acceptance).
    assert db_session.scalar(select(func.count()).select_from(TestCase)) == 1
    case = db_session.get(TestCase, data["id"])
    assert case is not None
    assert case.name == "Renamed case"
    assert case.external_id == "tests/auth/test_login.py::test_valid_login"
    assert [step.action for step in case.steps] == ["A new step"]


def test_update_with_fewer_steps_leaves_exactly_those_steps(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token
    body = _body(
        steps=[
            {"action": "One", "expected_result": "a"},
            {"action": "Two", "expected_result": "b"},
            {"action": "Three", "expected_result": "c"},
        ]
    )
    case_id = client.post("/api/test-cases", json=body, headers=bearer(token)).json()["id"]

    response = client.post(
        "/api/test-cases",
        json=_body(steps=[{"action": "Only"}]),
        headers=bearer(token),
    )

    assert response.status_code == 200
    case = db_session.get(TestCase, case_id)
    assert case is not None
    # Replaced wholesale, positions 1..n (21b acceptance).
    assert [(step.position, step.action) for step in case.steps] == [(1, "Only")]


# --- POST /api/test-cases: the resolution rules --------------------------------


def _taxonomy_counts(db_session: Session) -> tuple[int, int, int]:
    return (
        db_session.scalar(select(func.count()).select_from(Team)),
        db_session.scalar(select(func.count()).select_from(TestCaseType)),
        db_session.scalar(select(func.count()).select_from(Folder)),
    )


def test_unknown_team_400s_listing_the_active_teams(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    team, _ = _seed(db_session)
    other = Team(name="Elsewhere")
    db_session.add(other)
    db_session.commit()
    _, token = api_token

    response = client.post("/api/test-cases", json=_body(team="Nowhere"), headers=bearer(token))

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "Nowhere" in detail
    # The message names the valid options (21b acceptance).
    assert team.name in detail and other.name in detail
    # An inactive team is not an option: the same rule the forms use.
    other.is_active = False
    db_session.commit()
    response = client.post("/api/test-cases", json=_body(team="Nowhere"), headers=bearer(token))
    assert response.status_code == 400
    assert other.name not in response.json()["detail"]


def test_unknown_type_400s_listing_the_type_names(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token

    response = client.post("/api/test-cases", json=_body(type="Exploratory"), headers=bearer(token))

    assert response.status_code == 400
    detail = response.json()["detail"]
    # The three seeded types, in insertion order (spec.md §6).
    assert "Sanity" in detail and "Smoke" in detail and "Regression" in detail
    assert "Exploratory" in detail


def test_folder_from_another_team_400s_listing_that_teams_folders(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)  # "Login flow" exists in Azimuth only
    other = Team(name="Elsewhere")
    db_session.add(other)
    db_session.commit()
    other_folder = Folder(team_id=other.id, name="Payments flow")
    db_session.add(other_folder)
    db_session.commit()
    _, token = api_token

    response = client.post(
        "/api/test-cases",
        json=_body(team="Elsewhere", folder="Login flow"),
        headers=bearer(token),
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "Login flow" in detail and "Elsewhere" in detail
    # The valid options are THAT team's folders, not the caller's.
    assert "Payments flow" in detail
    assert db_session.scalar(select(func.count()).select_from(TestCase)) == 0


def test_failed_create_creates_no_team_type_or_folder_or_case(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    before = _taxonomy_counts(db_session)
    _, token = api_token

    for body in (_body(team="Ghost"), _body(type="Ghost"), _body(folder="Ghost")):
        response = client.post("/api/test-cases", json=body, headers=bearer(token))
        assert response.status_code == 400

    # A typo must not grow the taxonomy (21b acceptance): nothing new exists.
    assert _taxonomy_counts(db_session) == before
    assert db_session.scalar(select(func.count()).select_from(TestCase)) == 0


# --- GET /api/test-cases/{id} ---------------------------------------------------


def test_get_case_returns_names_not_ids(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token
    case_id = client.post("/api/test-cases", json=_body(), headers=bearer(token)).json()["id"]

    data = client.get(f"/api/test-cases/{case_id}", headers=bearer(token)).json()

    assert data["id"] == case_id
    assert data["display_id"] == f"TC-{case_id}"
    # Names, not ids (21b acceptance): the client verifies against what it sent.
    assert data["type"] == "Sanity"
    assert data["team"] == "Azimuth"
    assert data["folder"] == "Login flow"
    assert data["external_id"] == "tests/auth/test_login.py::test_valid_login"
    assert data["is_automated"] is True
    assert data["jira_key"] == "QA-1234"
    assert data["steps"] == [
        {"position": 1, "action": "Open /login", "expected_result": "The login form is visible"}
    ]


def test_get_case_without_a_folder_reports_null(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token
    body = _body()
    del body["folder"]
    case_id = client.post("/api/test-cases", json=body, headers=bearer(token)).json()["id"]

    data = client.get(f"/api/test-cases/{case_id}", headers=bearer(token)).json()

    assert data["folder"] is None


def test_get_unknown_case_404s_as_json(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    # 21a's JSON handler, finally with a route to fire on (21b acceptance).
    _, token = api_token

    response = client.get("/api/test-cases/9999", headers=bearer(token))

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert "detail" in response.json()


# --- the discovery endpoints -----------------------------------------------------


def test_me_returns_the_token_user_and_label(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    user, token = api_token

    data = client.get("/api/me", headers=bearer(token)).json()

    assert data == {"username": user.username, "label": "laptop"}


def test_teams_lists_active_only(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    team, _ = _seed(db_session)
    inactive = Team(name="Dormant", is_active=False)
    db_session.add(inactive)
    db_session.commit()
    _, token = api_token

    data = client.get("/api/teams", headers=bearer(token)).json()

    assert {item["name"] for item in data} == {team.name}
    assert all("id" in item for item in data)


def test_types_lists_active_only_in_insertion_order(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    smoke = db_session.scalar(select(TestCaseType).where(TestCaseType.name == "Smoke"))
    smoke.is_active = False  # type: ignore[union-attr]
    db_session.commit()
    _, token = api_token

    data = client.get("/api/types", headers=bearer(token)).json()

    # Insertion order, the inactive one gone (21b §3: the same rule the forms use).
    assert [item["name"] for item in data] == ["Sanity", "Regression"]


def test_folders_unknown_team_404s_naming_the_problem(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token

    response = client.get("/api/folders?team=Nowhere", headers=bearer(token))

    assert response.status_code == 404
    assert "Nowhere" in response.json()["detail"]
    assert response.headers["content-type"].startswith("application/json")


def test_folders_requires_the_team_parameter(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _seed(db_session)
    _, token = api_token

    response = client.get("/api/folders", headers=bearer(token))

    assert response.status_code == 400


def test_folders_lists_the_teams_folders(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    team, _ = _seed(db_session)
    extra = Folder(team_id=team.id, name="Checkout")
    db_session.add(extra)
    db_session.commit()
    _, token = api_token

    data = client.get("/api/folders?team=Azimuth", headers=bearer(token)).json()

    assert {item["name"] for item in data} == {"Login flow", "Checkout"}


# --- POST /api/test-cases/{id}/attachments ----------------------------------------


def _make_case(client, db_session: Session, token: str) -> TestCase:
    _seed(db_session)
    case_id = client.post("/api/test-cases", json=_body(), headers=bearer(token)).json()["id"]
    case = db_session.get(TestCase, case_id)
    assert case is not None
    return case


def test_attachment_attaches(client, db_session: Session, api_token: tuple[User, str]) -> None:
    _, token = api_token
    case = _make_case(client, db_session, token)

    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        headers=bearer(token),
    )

    assert response.status_code == 201
    data = response.json()
    attachment = db_session.scalar(select(Attachment))
    assert attachment is not None
    assert attachment.id == data["id"]
    assert data["filename"] == "notes.txt"
    assert data["size_bytes"] == 5
    assert attachment.original_filename == "notes.txt"
    # The file is on disk under UPLOAD_DIR, as on the web path.
    assert attachments_service.resolve(attachment.stored_name).is_file()
    # And the read-back endpoint shows it (21b §5).
    read_back = client.get(f"/api/test-cases/{case.id}", headers=bearer(token)).json()
    assert read_back["attachments"] == [
        {"id": attachment.id, "filename": "notes.txt", "size_bytes": 5}
    ]


def test_eleventh_attachment_is_rejected(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _, token = api_token
    case = _make_case(client, db_session, token)
    # Ten attachments already there: the cap counts what is already there
    # (21b §6). Rows only — no files on disk needed for the count.
    for i in range(attachments_service.MAX_FILES_PER_CASE):
        db_session.add(
            Attachment(
                test_case_id=case.id,
                stored_name=f"existing-{i}",
                original_filename=f"existing-{i}.txt",
                size_bytes=1,
                content_type="text/plain",
                uploaded_by_id=case.author_id,
            )
        )
    db_session.commit()

    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": ("eleventh.txt", b"x", "text/plain")},
        headers=bearer(token),
    )

    assert response.status_code == 400
    detail = response.json()["detail"]
    # The web path's wording: both numbers.
    assert f"already has {attachments_service.MAX_FILES_PER_CASE} files" in detail
    assert db_session.scalar(select(func.count()).select_from(Attachment)) == (
        attachments_service.MAX_FILES_PER_CASE
    )


def test_over_size_attachment_is_rejected_and_writes_nothing(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _, token = api_token
    case = _make_case(client, db_session, token)
    upload_dir = attachments_service.resolve("x").parent
    before = set(upload_dir.iterdir()) if upload_dir.exists() else set()
    blob = b"a" * (attachments_service.MAX_FILE_BYTES + 1)

    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": ("huge.bin", blob, "application/octet-stream")},
        headers=bearer(token),
    )

    assert response.status_code == 400
    assert db_session.scalar(select(func.count()).select_from(Attachment)) == 0
    after = set(upload_dir.iterdir()) if upload_dir.exists() else set()
    assert before == after


def test_zero_byte_attachment_is_rejected(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _, token = api_token
    case = _make_case(client, db_session, token)

    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": ("empty.txt", b"", "text/plain")},
        headers=bearer(token),
    )

    assert response.status_code == 400
    assert "non-empty" in response.json()["detail"]


def test_api_attachment_caps_match_the_web_path(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    # The web form model and the API route must state the same caps and the
    # same messages — derive the expected message from the web model itself
    # so the two cannot drift (21b §6).
    _, token = api_token
    case = _make_case(client, db_session, token)
    try:
        AttachmentUploadForm(
            files=[{"filename": "a.txt", "size": attachments_service.MAX_FILE_BYTES + 1}]
        )
        raise AssertionError("the web form should have rejected the file")
    except ValidationError as exc:
        web_message = field_errors(exc)["files"]

    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": ("huge.bin", b"a" * (attachments_service.MAX_FILE_BYTES + 1), "text/plain")},
        headers=bearer(token),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == web_message


def test_api_attachment_filename_is_sanitised(
    client, db_session: Session, api_token: tuple[User, str]
) -> None:
    _, token = api_token
    case = _make_case(client, db_session, token)

    # A bidi override: the one filename problem output encoding does not solve
    # (20a, section 2), stripped by the same hygiene the web path applies.
    raw_name = "screenshot\u202epng.png"
    response = client.post(
        f"/api/test-cases/{case.id}/attachments",
        files={"file": (raw_name, b"data", "image/png")},
        headers=bearer(token),
    )

    assert response.status_code == 201
    attachment = db_session.scalar(select(Attachment))
    assert attachment is not None
    assert attachment.original_filename == "screenshotpng.png"


# --- the upload-size middleware covers the API route (21b §6) ----------------------


@pytest.mark.parametrize(
    "path", ["/test-cases", "/test-cases/1/attachments", "/api/test-cases/1/attachments"]
)
def test_middleware_413s_before_the_body_is_read(path: str) -> None:
    from app.main import UploadSizeMiddleware

    state = {"inner_called": False, "body_received": False}

    async def inner(scope, receive, send) -> None:
        state["inner_called"] = True
        from starlette.responses import Response

        await Response(status_code=200)(scope, receive, send)

    middleware = UploadSizeMiddleware(inner)

    async def run() -> tuple[int, dict]:
        scope = {
            "type": "http",
            "method": "POST",
            "path": path,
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
        headers = {k: v for k, v in sent[0]["headers"]}
        return sent[0]["status"], headers

    status, headers = asyncio.run(run())
    assert status == 413
    assert not state["inner_called"]
    assert not state["body_received"]
    if path.startswith("/api/"):
        # spec.md §8: an /api/* failure answers JSON, not the text/plain
        # the web paths get.
        assert headers[b"content-type"].startswith(b"application/json")


def test_middleware_still_ignores_other_routes() -> None:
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

    for path in ("/login", "/admin/users", "/folders", "/api/test-cases/1/attachments/9/delete"):
        state["inner_called"] = False
        asyncio.run(run(path))
        assert state["inner_called"]
