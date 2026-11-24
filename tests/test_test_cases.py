"""Tests for the test case list view (iteration 4, spec.md §6 and §7).

Expected values come from the spec: TC-{id} display IDs, the Jira key linked
through JIRA_BASE_URL or rendered as plain text when it is empty, login
required, badges for the automated flag.
"""

import pytest
from fastapi.testclient import TestClient

from app.models.test_case import TestCase
from tests.conftest import TEST_USERNAME, set_settings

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


# --- Jira cell -------------------------------------------------------------------


JIRA_LINK = 'class="text-indigo-600 hover:underline dark:text-indigo-400"'


def test_jira_key_links_to_base_url(
    authed_client: TestClient, test_cases: list[TestCase], monkeypatch: pytest.MonkeyPatch
) -> None:
    # No trailing slash on purpose: the setting is typed by a human and arrives
    # both ways, so the join must handle it (spec.md §6).
    set_settings(monkeypatch, JIRA_BASE_URL="https://jira.example.com")
    html = authed_client.get(LIST).text
    # Assert the anchor with its class: the link is invisible without it
    # (Tailwind preflight strips anchor styling), and a classless anchor would
    # keep these green.
    assert f'<a href="https://jira.example.com/QA-1001" {JIRA_LINK}>QA-1001</a>' in html
    assert f'<a href="https://jira.example.com/QA-2002" {JIRA_LINK}>QA-2002</a>' in html


def test_jira_key_is_plain_text_when_base_url_empty(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST).text
    assert "QA-1001" in html
    assert "QA-2002" in html
    # The keys are plain text, not links: no anchor may carry either key.
    # Scoped to the Jira cell, not to the page's total anchor count
    # (iteration 7, carry-over b) — that count broke twice already.
    assert ">QA-1001</a>" not in html
    assert ">QA-2002</a>" not in html


def test_case_without_jira_key_renders_no_link(
    authed_client: TestClient, test_cases: list[TestCase], monkeypatch: pytest.MonkeyPatch
) -> None:
    set_settings(monkeypatch, JIRA_BASE_URL="https://jira.example.com")
    html = authed_client.get(LIST).text
    # Exactly the two keyed cases get a Jira href; the keyless case adds none
    # (scoped to the Jira cell, iteration 7, carry-over b).
    assert html.count('href="https://jira.example.com/') == 2
    assert "QA-" not in html.replace("QA-1001", "").replace("QA-2002", "")


# --- signed-in header ---------------------------------------------------------------


def test_list_shows_user_name_and_logout_form(authed_client: TestClient) -> None:
    html = authed_client.get(LIST).text
    # The header shows the username (there is no full name, spec.md §6).
    assert TEST_USERNAME in html
    assert 'action="/logout"' in html
    assert 'name="csrf_token"' in html
