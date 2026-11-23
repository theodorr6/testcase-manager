"""Tests for the tcm client (21c).

Run from client/ with the client's own environment (see the README). They
are NOT collected by the repo root's pytest (testpaths = tests), which is
the point of the separate package: the app's venv does not know about
tcm_client at all.

All HTTP goes through httpx.MockTransport — no real server, no network.
"""

import io
import json
import sys

import httpx
import pytest
from tcm_client import cli
from tcm_client.client import TcmClient

BASE_URL = "https://tcm.example.com"
TOKEN = "tcm_abc123"


class FakeTty:
    """Stands in for an interactive terminal: isatty() is true, and read()
    must never be called — the command has to fail, not wait."""

    def isatty(self) -> bool:
        return True

    def read(self) -> str:
        raise AssertionError("the command blocked on stdin instead of failing")


def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    handler,
    *,
    env: dict[str, str | None] | None = None,
    stdin: object | None = None,
) -> tuple[int, list[httpx.Request]]:
    """cli.main() wired to a MockTransport; returns (exit code, requests)."""
    for name, value in {
        "TCM_BASE_URL": BASE_URL,
        "TCM_TOKEN": TOKEN,
        **(env or {}),
    }.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", stdin)

    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(
        cli,
        "TcmClient",
        lambda base_url, token: TcmClient(
            base_url, token, transport=httpx.MockTransport(recording)
        ),
    )
    return cli.main(argv), seen


def _ok(payload: object) -> httpx.Response:
    return httpx.Response(200, json=payload)


# --- each command builds the right request with the right header --------------


def test_whoami_sends_the_bearer_header_and_prints_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url) == BASE_URL + "/api/me"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        return _ok({"username": "jdoe", "label": "qa-laptop"})

    code, _ = run_cli(monkeypatch, ["whoami"], handler)
    assert code == 0
    assert json.loads(capsys.readouterr().out) == {"username": "jdoe", "label": "qa-laptop"}


def test_teams_lists_the_api_teams(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch,
        ["teams"],
        lambda r: _ok([{"id": 1, "name": "Azimuth"}, {"id": 2, "name": "Discovery"}]),
    )
    assert code == 0
    assert str(seen[0].url) == BASE_URL + "/api/teams"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(capsys.readouterr().out) == [
        {"id": 1, "name": "Azimuth"},
        {"id": 2, "name": "Discovery"},
    ]


def test_types_lists_the_api_types(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["types"], lambda r: _ok([{"id": 1, "name": "Smoke"}])
    )
    assert code == 0
    assert str(seen[0].url) == BASE_URL + "/api/types"
    assert json.loads(capsys.readouterr().out) == [{"id": 1, "name": "Smoke"}]


def test_folders_passes_the_team_as_a_query_param(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["folders", "--team", "Azimuth"], lambda r: _ok([])
    )
    assert code == 0
    assert seen[0].url.path == "/api/folders"
    assert seen[0].url.params["team"] == "Azimuth"
    assert json.loads(capsys.readouterr().out) == []


def test_get_builds_the_case_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["get", "42"], lambda r: _ok({"id": 42, "name": "n"})
    )
    assert code == 0
    assert str(seen[0].url) == BASE_URL + "/api/test-cases/42"
    assert json.loads(capsys.readouterr().out) == {"id": 42, "name": "n"}


def test_create_case_posts_the_json_from_stdin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    payload = {
        "external_id": "test_login.py::test_ok",
        "name": "Login with good credentials",
        "team": "Azimuth",
        "type": "Regression",
        "steps": [{"action": "open the login page", "expected_result": "form shown"}],
    }
    body = {"id": 7, "display_id": "TC-7", "url": BASE_URL + "/test-cases/7", "created": True}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == BASE_URL + "/api/test-cases"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert json.loads(request.content) == payload
        return httpx.Response(201, json=body)

    code, _ = run_cli(monkeypatch, ["create-case"], handler, stdin=io.StringIO(json.dumps(payload)))
    assert code == 0
    assert json.loads(capsys.readouterr().out) == body


def test_create_case_reads_the_file_flag_instead(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
):
    payload = {"name": "n", "team": "Azimuth", "type": "Smoke"}
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    code, seen = run_cli(
        monkeypatch,
        ["create-case", "--file", str(path)],
        lambda r: httpx.Response(201, json={"id": 1, "created": True}),
    )
    assert code == 0
    assert json.loads(seen[0].content) == payload
    assert json.loads(capsys.readouterr().out) == {"id": 1, "created": True}


def test_attach_posts_the_file_as_multipart(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
):
    shot = tmp_path / "screenshot.png"
    shot.write_bytes(b"\x89PNG fake bytes")
    body = {"id": 3, "filename": "screenshot.png", "size_bytes": 14}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == BASE_URL + "/api/test-cases/42/attachments"
        assert request.headers["content-type"].startswith("multipart/form-data")
        assert b'filename="screenshot.png"' in request.content
        assert b"\x89PNG fake bytes" in request.content
        return httpx.Response(201, json=body)

    code, _ = run_cli(
        monkeypatch, ["attach", "--case", "42", "--file", str(shot)], handler
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out) == body


# --- errors: stdout stays parseable, stderr carries the message ---------------


def test_401_gets_its_own_wording_and_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, _ = run_cli(
        monkeypatch,
        ["whoami"],
        lambda r: httpx.Response(401, json={"detail": "Invalid API token."}),
    )
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "token rejected: check TCM_TOKEN, or whether it has been revoked" in captured.err


def test_400_shows_the_api_detail_not_a_status_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    detail = "Unknown team 'Nope'. Active teams: Azimuth, Discovery."
    code, _ = run_cli(
        monkeypatch,
        ["create-case"],
        lambda r: httpx.Response(400, json={"detail": detail}),
        stdin=io.StringIO("{}"),
    )
    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert detail in captured.err


def test_422_detail_list_is_flattened_not_dropped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, _ = run_cli(
        monkeypatch,
        ["create-case"],
        lambda r: httpx.Response(
            422,
            json={"detail": [
                {"loc": ["body", "team"], "msg": "field required", "type": "missing"}
            ]},
        ),
        stdin=io.StringIO("{}"),
    )
    assert code == 1
    assert "field required" in capsys.readouterr().err


def test_connection_error_names_the_base_url_it_tried(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    code, _ = run_cli(monkeypatch, ["whoami"], handler)
    assert code == 1
    captured = capsys.readouterr()
    assert BASE_URL in captured.err
    assert captured.out == ""


def test_missing_base_url_exits_2_and_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(monkeypatch, ["whoami"], lambda r: _ok({}), env={"TCM_BASE_URL": None})
    assert code == 2
    assert "TCM_BASE_URL" in capsys.readouterr().err
    assert seen == []


def test_missing_token_exits_2_and_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, _ = run_cli(monkeypatch, ["whoami"], lambda r: _ok({}), env={"TCM_TOKEN": None})
    assert code == 2
    assert "TCM_TOKEN" in capsys.readouterr().err


def test_flags_override_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    override = "https://elsewhere.example.com"
    code, seen = run_cli(
        monkeypatch,
        ["--base-url", override, "whoami"],
        lambda r: _ok({}),
    )
    assert code == 0
    assert str(seen[0].url).startswith(override)


def test_tty_stdin_without_file_fails_2_without_blocking(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(monkeypatch, ["create-case"], lambda r: _ok({}), stdin=FakeTty())
    assert code == 2
    assert seen == []
    err = capsys.readouterr().err
    assert "EOF" in err and "--file" in err


def test_malformed_json_on_stdin_is_a_clear_error_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["create-case"], lambda r: _ok({}), stdin=io.StringIO("{nope")
    )
    assert code == 2
    assert seen == []
    err = capsys.readouterr().err
    assert "not valid JSON" in err
    assert "Traceback" not in err


def test_json_that_is_not_an_object_is_rejected_before_the_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["create-case"], lambda r: _ok({}), stdin=io.StringIO("[1, 2]")
    )
    assert code == 2
    assert seen == []
    assert "JSON object" in capsys.readouterr().err


def test_attach_with_a_missing_file_exits_2_without_a_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    code, seen = run_cli(
        monkeypatch, ["attach", "--case", "42", "--file", "nope.png"], lambda r: _ok({})
    )
    assert code == 2
    assert seen == []
    assert "not an existing file" in capsys.readouterr().err


def test_argparse_misuse_still_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    with pytest.raises(SystemExit) as excinfo:
        run_cli(monkeypatch, ["folders"], lambda r: _ok({}))
    assert excinfo.value.code == 2


# --- configuration: TLS, timeout -----------------------------------------------


def test_ca_bundle_env_is_used_for_verification(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    bundle = tmp_path / "internal-ca.pem"
    bundle.write_text("pem", encoding="utf-8")
    monkeypatch.setenv("TCM_CA_BUNDLE", str(bundle))
    client = TcmClient(BASE_URL, TOKEN, transport=httpx.MockTransport(lambda r: _ok({})))
    assert client.verify == str(bundle)


def test_verification_is_on_when_no_bundle_is_set(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("TCM_CA_BUNDLE", raising=False)
    client = TcmClient(BASE_URL, TOKEN, transport=httpx.MockTransport(lambda r: _ok({})))
    assert client.verify is True


def test_the_timeout_is_set_explicitly(
    monkeypatch: pytest.MonkeyPatch,
):
    client = TcmClient(BASE_URL, TOKEN, transport=httpx.MockTransport(lambda r: _ok({})))
    # _http is the one line of white space a test needs: httpx keeps the
    # configured timeout on the client, so this asserts the contract, not
    # the implementation.
    assert client._http.timeout == httpx.Timeout(30.0)
