"""Tests for the CSV export (iteration 7, section 4).

The export honours the same query parameters as the list page, so what
downloads is what is on screen. The body is utf-8-sig: the BOM is what
makes Excel on Windows open the file correctly.
"""

import csv
import io

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.test_case import TestCase, TestStep

EXPORT = "/test-cases/export.csv"

COLUMNS = [
    "ID",
    "Name",
    "Type",
    "Team",
    "Automated",
    "Owner",
    "Jira Key",
    "Prerequisites",
    "Description",
    "Steps",
]


def _rows(authed_client: TestClient, params: dict[str, str] | None = None) -> list[list[str]]:
    resp = authed_client.get(EXPORT, params=params or {})
    assert resp.status_code == 200
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))


# --- access ------------------------------------------------------------------


def test_export_requires_login(client: TestClient) -> None:
    response = client.get(EXPORT)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


# --- response shape -------------------------------------------------------------


def test_export_is_csv_with_attachment_filename(authed_client: TestClient) -> None:
    response = authed_client.get(EXPORT)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith('attachment; filename="test-cases-')
    assert response.headers["content-disposition"].endswith('.csv"')


def test_header_row_matches_the_column_list(authed_client: TestClient) -> None:
    assert _rows(authed_client)[0] == COLUMNS


def test_body_starts_with_the_utf8_bom(authed_client: TestClient) -> None:
    assert authed_client.get(EXPORT).content.startswith(b"\xef\xbb\xbf")


# --- content --------------------------------------------------------------------


def test_one_row_per_case_with_display_id_and_automated(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    rows = _rows(authed_client)
    assert len(rows) == 1 + len(test_cases)
    by_id = {row[0]: row for row in rows[1:]}
    for case in test_cases:
        db_session.refresh(case)
        row = by_id[f"TC-{case.id}"]
        assert row[1] == case.name
        assert row[2] == case.type.name
        assert row[3] == case.team.name
        assert row[4] == ("Yes" if case.is_automated else "No")
        # Owner between Automated and Jira Key: the on-screen order (25c, §3).
        assert row[5] == case.owner.username
        assert row[6] == (case.jira_key or "")


def test_steps_flatten_into_one_cell(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    case = next(c for c in test_cases if c.is_automated)
    db_session.add_all(
        [
            TestStep(
                test_case_id=case.id,
                position=1,
                action="Open the checkout page",
                expected_result="It loads",
            ),
            TestStep(
                test_case_id=case.id,
                position=2,
                action="Pay with a valid card",
                expected_result=None,
            ),
        ]
    )
    db_session.commit()
    row = next(row for row in _rows(authed_client)[1:] if row[0] == f"TC-{case.id}")
    assert row[9] == "1. Open the checkout page → It loads\n2. Pay with a valid card"


def test_filters_apply_to_the_export(authed_client: TestClient, test_cases: list[TestCase]) -> None:
    automated = [c for c in test_cases if c.is_automated]
    rows = _rows(authed_client, {"automated": "true"})
    assert len(rows) == 1 + len(automated)
    assert {row[0] for row in rows[1:]} == {f"TC-{c.id}" for c in automated}


def test_name_with_comma_quote_and_newline_round_trips(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    # The test that proves the export quotes rather than string-joins.
    name = 'Weird, "quoted"\nsecond line'
    author = test_cases[0]
    db_session.add(
        TestCase(
            name=name,
            type_id=author.type_id,
            team_id=author.team_id,
            owner_id=author.author_id,
            author_id=author.author_id,
        )
    )
    db_session.commit()
    row = next(row for row in _rows(authed_client)[1:] if row[1] == name)
    assert row[1] == name


def test_action_with_newline_round_trips_the_export(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    # Iteration 17 regression: step_action is a textarea, so a step can carry
    # a newline. csv.writer must quote it and csv.reader must hand it back.
    case = test_cases[1]
    action = "Open Settings → Privacy\ntap Clear data"
    db_session.add(
        TestStep(test_case_id=case.id, position=1, action=action, expected_result="It closes")
    )
    db_session.commit()
    row = next(row for row in _rows(authed_client)[1:] if row[0] == f"TC-{case.id}")
    assert f"1. {action} → It closes" in row[9]


def test_no_matches_is_header_row_only(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    response = authed_client.get(EXPORT, params={"q": "no-such-words"})
    assert response.status_code == 200
    assert _rows(authed_client, {"q": "no-such-words"}) == [COLUMNS]
