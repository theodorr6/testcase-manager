"""Tests for list filtering and search (iteration 7, spec.md §7).

`q` matches name and description case-insensitively; `type_id`, `team_id`
and `automated` narrow the list. Broken values in the query string degrade
to absent (an unfiltered list), never to an error page.
"""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType

LIST = "/test-cases"


def _shown(authed_client: TestClient, params: dict[str, str] | None = None) -> list[str]:
    """The case names on the list page, matched from the rows rather than the
    page as a whole (a name may legitimately appear in the filter bar too)."""
    response = authed_client.get(LIST, params=params or {})
    assert response.status_code == 200
    return re.findall(
        r'<a href="/test-cases/\d+" class="text-indigo-600 hover:underline">(.*?)</a>',
        response.text,
    )


def _empty_state_message(html: str) -> str:
    """The <p> inside the list page's empty-state block."""
    match = re.search(r"py-10 text-center[^>]*>\s*<p>(.*?)</p>", html, re.S)
    assert match, "no empty state on the page"
    return match.group(1)


# --- no filter ----------------------------------------------------------------


def test_no_filters_returns_every_case(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # Newest first: the fixture's creation order reversed.
    assert _shown(authed_client) == [case.name for case in reversed(test_cases)]


# --- q: search -----------------------------------------------------------------


def test_q_matches_name_case_insensitively(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # The stored name starts with a capital; the search term does not.
    assert _shown(authed_client, {"q": "checkout"}) == ["Checkout succeeds with a valid card"]


def test_q_matches_description(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    author = db_session.scalars(select(TestCase).limit(1)).first()
    assert author is not None
    payments = db_session.scalars(select(Team)).first()
    sanity = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Sanity")).one()
    db_session.add(
        TestCase(
            name="A name that will not be searched",
            description="Verifies the cart survives a slow payments gateway",
            type_id=sanity.id,
            team_id=payments.id,
            author_id=author.author_id,
        )
    )
    db_session.commit()
    assert _shown(authed_client, {"q": "gateway"}) == ["A name that will not be searched"]


def test_blank_q_is_the_same_as_no_q(authed_client: TestClient, test_cases: list[TestCase]) -> None:
    assert _shown(authed_client, {"q": "   "}) == [case.name for case in reversed(test_cases)]


def test_q_matching_nothing_shows_no_matches_state(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    html = authed_client.get(LIST, params={"q": "no-such-words"}).text
    assert "Test cases (0)" in html
    assert _empty_state_message(html) != "No test cases yet."
    # The no-matches state points at clearing the filter.
    assert "Clear filter" in html


def test_no_matches_state_differs_from_no_cases_state(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    no_matches = _empty_state_message(authed_client.get(LIST, params={"q": "no-such-words"}).text)
    for case in test_cases:
        db_session.delete(case)
    db_session.commit()
    none_yet = _empty_state_message(authed_client.get(LIST).text)
    # The two situations are different; the page must not say the same thing.
    assert no_matches != none_yet


def test_literal_percent_in_q_matches_only_that_case(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    # '%' is a LIKE wildcard: unescaped, this search would match every name.
    author = db_session.scalars(select(TestCase).limit(1)).first()
    assert author is not None
    payments = db_session.scalars(select(Team)).first()
    smoke = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Smoke")).one()
    db_session.add(
        TestCase(
            name="Load test: 100% of requests succeed",
            type_id=smoke.id,
            team_id=payments.id,
            author_id=author.author_id,
        )
    )
    db_session.commit()
    assert _shown(authed_client, {"q": "100%"}) == ["Load test: 100% of requests succeed"]


# --- type and team ---------------------------------------------------------------


def test_type_filter_returns_only_that_type(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    smoke = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Smoke")).one()
    assert _shown(authed_client, {"type_id": str(smoke.id)}) == ["Login rejects a wrong password"]


def test_team_filter_returns_only_that_team(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    identity = db_session.scalars(select(Team).where(Team.name == "Identity")).one()
    assert _shown(authed_client, {"team_id": str(identity.id)}) == [
        "Login rejects a wrong password"
    ]


# --- automated --------------------------------------------------------------------


def test_automated_true_returns_only_automated_cases(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    assert _shown(authed_client, {"automated": "true"}) == ["Checkout succeeds with a valid card"]


def test_automated_false_returns_only_manual_cases(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    assert _shown(authed_client, {"automated": "false"}) == [
        "No-results state appears for an empty search",
        "Login rejects a wrong password",
    ]


# --- combined and broken values ------------------------------------------------------


def test_two_filters_narrow_further_than_either_alone(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    both = _shown(authed_client, {"team_id": str(payments.id), "automated": "false"})
    by_team = _shown(authed_client, {"team_id": str(payments.id)})
    by_automated = _shown(authed_client, {"automated": "false"})
    assert both == ["No-results state appears for an empty search"]
    assert both and len(both) < len(by_team) and len(both) < len(by_automated)


def test_filter_controls_come_back_selected(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    smoke = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Smoke")).one()
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    html = authed_client.get(LIST, params={"q": "checkout", "type_id": str(smoke.id)}).text
    # The string-coercion path: the query value is a str, the option value an
    # int; only a coerced comparison can carry the selected state.
    assert re.search(r'<input type="text" name="q"[^>]*value="checkout"', html)
    assert f'<option value="{smoke.id}" selected>Smoke</option>' in html
    # team_id was not chosen, so the blank "Any" option is what is selected.
    team_select = re.search(r'<select name="team_id".*?</select>', html, re.S).group(0)
    assert '<option value="" selected>Any</option>' in team_select
    assert f'value="{payments.id}" selected' not in team_select


def test_invalid_type_id_is_200_unfiltered(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    response = authed_client.get(LIST, params={"type_id": "banana"})
    assert response.status_code == 200
    assert _shown(authed_client, {"type_id": "banana"}) == [
        case.name for case in reversed(test_cases)
    ]


def test_invalid_automated_value_is_200_unfiltered(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    response = authed_client.get(LIST, params={"automated": "sometimes"})
    assert response.status_code == 200
    assert _shown(authed_client, {"automated": "sometimes"}) == [
        case.name for case in reversed(test_cases)
    ]


def test_list_requires_login(client: TestClient) -> None:
    response = client.get(LIST, params={"q": "anything"})
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
