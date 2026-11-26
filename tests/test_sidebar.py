"""Tests for the folder sidebar on the test case list (iteration 11b).

The selection lives in the query string: ?team_id=, ?folder_id=, and
?folder_id=none for a team's unfiled cases. Broken values degrade to
unfiltered, as iteration 7 established. Counts come from one grouped
query, so the page's statement count must not grow with the number of
folders.
"""

import csv
import html as html_escape
import io
import re

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User

LIST = "/test-cases"


def _shown(authed_client: TestClient, params: dict[str, str] | None = None) -> list[str]:
    """The case names on the list page, from the table's name anchors only
    (a name may legitimately appear in the sidebar or the filter bar too)."""
    response = authed_client.get(LIST, params=params or {})
    assert response.status_code == 200
    return re.findall(
        r'<a href="/test-cases/\d+" class="text-indigo-600 hover:underline '
        r'dark:text-indigo-400">(.*?)</a>',
        response.text,
    )


def _aside(html: str) -> str:
    match = re.search(r"<aside.*?</aside>", html, re.S)
    assert match, "no sidebar on the page"
    return match.group(0)


def _aside_rows(aside_html: str) -> list[tuple[str, str]]:
    """The sidebar's (label, count) pairs, in order."""
    # 25a: the label sits in a flex wrapper beside the folder rows' icon,
    # so the count span follows a closing </span> of the wrapper too.
    return re.findall(
        r"<span>([^<]+)</span>\s*</span>\s*<span class=\"text-xs[^\"]*\">(\d+)</span>",
        aside_html,
    )


def _empty_state_message(html: str) -> str:
    """The <p> inside the list page's empty-state block."""
    match = re.search(r"py-10 text-center[^>]*>\s*<p>(.*?)</p>", html, re.S)
    assert match, "no empty state on the page"
    return match.group(1)


def _team(db_session: Session, name: str, active: bool = True) -> Team:
    team = Team(name=name, is_active=active)
    db_session.add(team)
    db_session.commit()
    return team


def _folder(db_session: Session, team: Team, name: str) -> Folder:
    folder = Folder(team_id=team.id, name=name)
    db_session.add(folder)
    db_session.commit()
    return folder


def _case(db_session: Session, team: Team, name: str, folder: Folder | None = None) -> TestCase:
    author = db_session.scalars(select(User)).first()
    assert author is not None
    smoke = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Smoke")).one()
    case = TestCase(
        name=name,
        type_id=smoke.id,
        team_id=team.id,
        folder_id=folder.id if folder else None,
        owner_id=author.id,
        author_id=author.id,
    )
    db_session.add(case)
    db_session.commit()
    return case


def _export_rows(authed_client: TestClient, params: dict[str, str]) -> list[list[str]]:
    response = authed_client.get("/test-cases/export.csv", params=params)
    assert response.status_code == 200
    # utf-8-sig: strip the BOM Excel exists for before parsing.
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


# --- access ---------------------------------------------------------------------


def test_list_requires_login(client: TestClient) -> None:
    response = client.get(LIST)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


# --- what the sidebar shows -------------------------------------------------------


def test_sidebar_lists_every_active_team_including_empty_ones(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    # A freshly created team must not look broken until someone files
    # something in it: it appears with a zero count.
    _team(db_session, "Greenfield")
    rows = _aside_rows(_aside(authed_client.get(LIST).text))
    assert ("Payments", "2") in rows
    assert ("Identity", "1") in rows
    assert ("Greenfield", "0") in rows
    assert rows[0] == ("All test cases", "3")


def test_counts_team_folder_unfiled(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    tally = _team(db_session, "Tally")
    alpha = _folder(db_session, tally, "Alpha")
    _case(db_session, tally, "T1", alpha)
    _case(db_session, tally, "T2", alpha)
    _case(db_session, tally, "T3")  # unfiled in Tally
    rows = _aside_rows(_aside(authed_client.get(LIST).text))
    assert ("Tally", "3") in rows
    assert ("Alpha", "2") in rows
    # Tally's own Unfiled row, directly under its folder, in order: the
    # other teams have their own Unfiled rows, so index by position, not
    # by (label, count) alone.
    tally_index = rows.index(("Tally", "3"))
    alpha_index = rows.index(("Alpha", "2"))
    assert tally_index < alpha_index
    assert rows[alpha_index + 1] == ("Unfiled", "1")


def test_unfiled_absent_when_all_cases_are_filed(authed_client: TestClient, db_session: Session):
    solo = _team(db_session, "Solo")
    only = _folder(db_session, solo, "Only")
    _case(db_session, solo, "S1", only)
    _case(db_session, solo, "S2", only)
    aside = _aside(authed_client.get(LIST).text)
    assert ("Only", "2") in _aside_rows(aside)
    assert "Unfiled" not in aside


def test_inactive_team_with_cases_appears_and_empty_one_does_not(
    authed_client: TestClient, db_session: Session
) -> None:
    stalled = _team(db_session, "Stalled", active=False)
    _case(db_session, stalled, "Lives on in an inactive team")
    _team(db_session, "Ghost", active=False)
    aside = _aside(authed_client.get(LIST).text)
    # The inactive team holding cases stays reachable, marked as inactive.
    assert ("Stalled (inactive)", "1") in _aside_rows(aside)
    assert "Ghost" not in aside


def test_sidebar_items_are_separated_by_spacing(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    # A hovered row's background must not run into the selected row's:
    # the items are separated by spacing (a gap reads as separation), not
    # padding (a taller highlight). Each item keeps the small radius.
    _team(db_session, "Greenfield")
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    _folder(db_session, payments, "A folder")
    aside = _aside(authed_client.get(LIST).text)
    assert "space-y-0.5" in aside
    anchors = re.findall(r"<a [^>]*>", aside)
    assert anchors, "no sidebar links rendered"
    for anchor in anchors:
        assert "rounded-md" in anchor
        assert "rounded-lg" not in anchor


def test_sidebar_and_content_are_the_grid_s_only_children(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # Unwrapped, CSS Grid would deal the form and the table alternately across
    # the two columns: the content block must be one div, directly after the
    # aside, so the grid has exactly two children.
    html = authed_client.get(LIST).text
    assert re.search(r"</aside>\s*<div>", html)


def test_filtered_count_is_singular_at_one(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    _case(db_session, payments, "Card flow case", card_flow)
    html = authed_client.get(
        LIST, params={"team_id": str(payments.id), "folder_id": str(card_flow.id)}
    ).text
    assert "1 filtered test case" in html
    assert "1 filtered test cases" not in html


# --- the selection in the URL ------------------------------------------------------


def test_team_folder_and_unfiled_narrow_the_list(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    filed = _case(db_session, payments, "Card flow case", card_flow)
    unfiled_name = "No-results state appears for an empty search"

    by_team = _shown(authed_client, {"team_id": str(payments.id)})
    assert sorted(by_team) == sorted(
        [case.name for case in test_cases if case.team_id == payments.id] + [filed.name]
    )

    by_folder = _shown(authed_client, {"team_id": str(payments.id), "folder_id": str(card_flow.id)})
    assert by_folder == [filed.name]

    by_unfiled = _shown(authed_client, {"team_id": str(payments.id), "folder_id": "none"})
    assert unfiled_name in by_unfiled
    assert filed.name not in by_unfiled


def test_folder_id_alone_works_without_team_id(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    filed = _case(db_session, payments, "Card flow case", card_flow)
    assert _shown(authed_client, {"folder_id": str(card_flow.id)}) == [filed.name]


def test_broken_selection_values_are_200_unfiltered(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    # A bookmarked link to a deleted folder shows the full list, not a 422
    # or a 404 (11b, section 3).
    response = authed_client.get(LIST, params={"team_id": "banana", "folder_id": "999999"})
    assert response.status_code == 200
    assert _shown(authed_client, {"team_id": "banana", "folder_id": "999999"}) == [
        case.name for case in reversed(test_cases)
    ]


def test_current_selection_is_marked_in_the_sidebar(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    identity = db_session.scalars(select(Team).where(Team.name == "Identity")).one()

    # Jinja auto-escaping: the & in a query-string href renders as &amp;.
    def _link(page: str, href: str) -> str:
        match = re.search(rf'<a href="{re.escape(html_escape.escape(href))}"[^>]*>', page)
        assert match, f"no sidebar link {href}"
        return match.group(0)

    html = authed_client.get(LIST, params={"team_id": str(payments.id)}).text
    assert "bg-indigo-50" in _link(html, f"/test-cases?team_id={payments.id}")
    assert "bg-indigo-50" not in _link(html, f"/test-cases?team_id={identity.id}")

    card_flow = _folder(db_session, payments, "Card flow")
    html = authed_client.get(
        LIST, params={"team_id": str(payments.id), "folder_id": str(card_flow.id)}
    ).text
    folder_href = f"/test-cases?team_id={payments.id}&folder_id={card_flow.id}"
    assert "bg-indigo-50" in _link(html, folder_href)
    # The folder, not its team, is the selection now.
    assert "bg-indigo-50" not in _link(html, f"/test-cases?team_id={payments.id}")


# --- the filter bar keeps the selection --------------------------------------------


def test_search_preserves_the_folder_selection(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    filed = _case(db_session, payments, "Card flow case", card_flow)

    # The filter form's hidden inputs carry the selection through.
    html = authed_client.get(
        LIST, params={"team_id": str(payments.id), "folder_id": str(card_flow.id)}
    ).text
    assert f'<input type="hidden" name="team_id" value="{payments.id}">' in html
    assert f'<input type="hidden" name="folder_id" value="{card_flow.id}">' in html

    # A search submitted within the folder stays scoped to it.
    assert _shown(
        authed_client,
        {"q": "card", "team_id": str(payments.id), "folder_id": str(card_flow.id)},
    ) == [filed.name]
    html = authed_client.get(
        LIST, params={"q": "card", "team_id": str(payments.id), "folder_id": str(card_flow.id)}
    ).text
    assert f'<input type="hidden" name="folder_id" value="{card_flow.id}">' in html

    # The no-match state offers to clear the filter WITHOUT losing the
    # selection: forty cases in the folder and a typo must not read as a
    # broken tool (11b, section 7).
    html = authed_client.get(
        LIST,
        params={
            "q": "no-such-words",
            "team_id": str(payments.id),
            "folder_id": str(card_flow.id),
        },
    ).text
    assert "No test cases match the current filter." in html
    clear_href = html_escape.escape(f"/test-cases?team_id={payments.id}&folder_id={card_flow.id}")
    assert f'href="{clear_href}"' in html


# --- CSV export ------------------------------------------------------------------


def test_csv_with_folder_selected_exports_only_that_folder(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    filed = _case(db_session, payments, "Card flow case", card_flow)
    rows = _export_rows(
        authed_client, {"team_id": str(payments.id), "folder_id": str(card_flow.id)}
    )
    # Header row plus exactly the folder's cases: what downloads is what is
    # on screen.
    assert [row[1] for row in rows[1:]] == [filed.name]


def test_csv_with_unfiled_selected_exports_only_unfiled(
    authed_client: TestClient, test_cases: list[TestCase], db_session: Session
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    card_flow = _folder(db_session, payments, "Card flow")
    filed = _case(db_session, payments, "Card flow case", card_flow)
    rows = _export_rows(authed_client, {"team_id": str(payments.id), "folder_id": "none"})
    # The fixture's two Payments cases are unfiled; the new one is not.
    expected = sorted(case.name for case in test_cases if case.team_id == payments.id)
    assert sorted(row[1] for row in rows[1:]) == expected
    assert filed.name not in expected


# --- empty states -----------------------------------------------------------------


def test_four_empty_states_are_four_different_messages(
    authed_client: TestClient, db_session: Session
) -> None:
    # Before any data exists: the "no cases at all" state.
    no_cases_yet = _empty_state_message(authed_client.get(LIST).text)
    empty_team = _team(db_session, "Fresh")
    empty_folder = _folder(db_session, empty_team, "Unstarted")
    busy = _team(db_session, "Busy")
    busy_folder = _folder(db_session, busy, "Stocked")
    _case(db_session, busy, "B1", busy_folder)
    team_empty = _empty_state_message(
        authed_client.get(LIST, params={"team_id": str(empty_team.id)}).text
    )
    folder_empty = _empty_state_message(
        authed_client.get(
            LIST, params={"team_id": str(empty_team.id), "folder_id": str(empty_folder.id)}
        ).text
    )
    no_match = _empty_state_message(
        authed_client.get(
            LIST,
            params={"team_id": str(busy.id), "folder_id": str(busy_folder.id), "q": "zzz"},
        ).text
    )
    # Inequality, not hardcoded strings: the four situations must not read
    # the same, whichever wording the templates choose.
    assert len({no_cases_yet, team_empty, folder_empty, no_match}) == 4
    assert no_cases_yet == "No test cases yet."


# --- query budget -------------------------------------------------------------------


def test_query_count_flat_across_folder_and_case_counts(
    authed_client: TestClient, db_session: Session, db_engine: Engine
) -> None:
    scale = _team(db_session, "Scale")
    _folder(db_session, scale, "F1")
    _case(db_session, scale, "C1")
    statements: list[str] = []

    def record(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    def page_statement_count() -> int:
        statements.clear()
        event.listen(db_engine, "before_cursor_execute", record)
        try:
            authed_client.get(LIST)
        finally:
            event.remove(db_engine, "before_cursor_execute", record)
        return len(statements)

    with_one_folder = page_statement_count()
    # Nine more folders on the same team and nine more cases on top of the
    # first: the sidebar must not take a query per folder, the list's
    # per-row relationships (type, team, owner, author) must stay eager �
    # a per-row query would grow the count with the ROW count, not just
    # the folder count (25c, section 3) � and the page must not take a
    # different number of queries at all.
    for number in range(2, 11):
        db_session.add(Folder(team_id=scale.id, name=f"F{number}"))
        _case(db_session, scale, f"C{number}")
    db_session.commit()
    assert page_statement_count() == with_one_folder


# --- per-row menu (iteration 15) ---------------------------------------------------


def _popover(aside_html: str, menu_id: str) -> str:
    """The popover element for one menu id (its items are <a> and <button>,
    neither of which nests a div, so the first closing div ends it)."""
    match = re.search(rf'id="{menu_id}" popover[^>]*>.*?</div>', aside_html, re.S)
    assert match, f"no popover with id {menu_id}"
    return match.group(0)


def test_folder_menu_buttons_open_the_dialogs(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    login_flow = _folder(db_session, payments, "Login flow")
    _case(db_session, payments, "A filed case", login_flow)
    aside = _aside(authed_client.get(LIST).text)
    popover = _popover(aside, f"folder-menu-{login_flow.id}")
    # 16: the /folders page is gone, so the items are buttons that fetch
    # dialog fragments into the single dialog, not links to a page.
    assert f'hx-get="/folders/{login_flow.id}/edit"' in popover
    assert f'hx-get="/folders/{login_flow.id}/delete"' in popover
    assert f'hx-get="/folders/new?team_id={payments.id}"' in popover
    # No link anywhere in the menu points at the removed page.
    assert 'href="/folders' not in popover
    # The row's menu button targets this popover and carries the row's name.
    assert f'popovertarget="folder-menu-{login_flow.id}"' in aside
    assert 'aria-label="Folder actions: Login flow"' in aside


def test_team_menu_offers_new_folder(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    aside = _aside(authed_client.get(LIST).text)
    popover = _popover(aside, f"team-menu-{payments.id}")
    assert f'hx-get="/folders/new?team_id={payments.id}"' in popover


def test_manage_team_in_team_menu_only_for_admins(
    authed_client: TestClient,
    admin_client: TestClient,
    db_session: Session,
    test_cases: list[TestCase],
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    menu_id = f"team-menu-{payments.id}"
    assert "/admin/teams" not in _popover(_aside(authed_client.get(LIST).text), menu_id)
    assert "/admin/teams" in _popover(_aside(admin_client.get(LIST).text), menu_id)


def test_unfiled_row_has_no_menu_button(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    _case(db_session, payments, "An unfiled case")  # no folder
    aside = _aside(authed_client.get(LIST).text)
    assert ">Unfiled</span>" in aside  # the row is definitely rendered
    assert not re.search(r'aria-label="[^"]*Unfiled', aside)
    assert not re.search(r'popovertarget="[^"]*unfiled', aside)
    # Every button targets one rendered popover and nothing else: exactly
    # one per team row and folder row, none for All or Unfiled.
    buttons = re.findall(r'popovertarget="(team-menu-\d+|folder-menu-\d+)"', aside)
    popovers = re.findall(r'id="(team-menu-\d+|folder-menu-\d+)" popover', aside)
    assert sorted(buttons) == sorted(popovers)


def test_the_dialog_opts_in_to_swapping_400s_on_itself(authed_client: TestClient) -> None:
    # The routes return 400 for a validation error (the status is part of the
    # API and the tests assert it), and htmx does not swap non-2xx by default
    # — the dialog opts in for THIS element so a duplicate name leaves it open
    # with the field error. It is deliberately not a global <meta
    # htmx-config>: responseHandling is an array of {code, swap} objects in
    # htmx 2, and one bad default disables htmx across the app (step rows,
    # the folder select, everything).
    html = authed_client.get(LIST).text
    dialog = re.search(r"<dialog[^>]*>", html)
    assert dialog, "no dialog on the page"
    assert 'hx-on::before-swap="if (event.detail.xhr.status === 400)' in dialog.group(0)
    assert "event.detail.shouldSwap = true" in dialog.group(0)
    assert 'name="htmx-config"' not in html


def test_nav_has_no_folders_link(authed_client: TestClient) -> None:
    # 16: the /folders page went, and with it the nav entry (spec.md §6: there
    # is no folder management page and no nav entry).
    html = authed_client.get(LIST).text
    assert 'href="/folders"' not in html


def test_popover_ids_are_unique_across_teams_and_folders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    for name in ("Gateway", "Ledger"):
        _folder(db_session, payments, name)
    for team_name in ("Meridian", "Quill"):
        team = _team(db_session, team_name)
        _folder(db_session, team, "Alpha")
        _folder(db_session, team, "Beta")
    aside = _aside(authed_client.get(LIST).text)
    ids = re.findall(r'id="(team-menu-\d+|folder-menu-\d+)" popover', aside)
    assert ids
    assert len(ids) == len(set(ids))


# --- anchor positioning (iteration 15b) ------------------------------------------


def _populate_menu_tree(db_session: Session) -> Team:
    """Two folders on Payments plus two fresh teams with two folders each —
    the same shape the popover-id uniqueness test builds."""
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    for name in ("Gateway", "Ledger"):
        _folder(db_session, payments, name)
    for team_name in ("Meridian", "Quill"):
        team = _team(db_session, team_name)
        _folder(db_session, team, "Alpha")
        _folder(db_session, team, "Beta")
    return payments


def test_menu_button_glyph_is_vertical_ellipsis(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # A horizontal ellipsis reads as truncated text, not as "more actions"
    # (spec §6 says ⋮, the vertical one).
    _populate_menu_tree(db_session)
    aside = _aside(authed_client.get(LIST).text)
    glyphs = re.findall(r'<button [^>]*popovertarget="[^"]*"[^>]*>(.*?)</button>', aside, re.S)
    assert glyphs
    for glyph in glyphs:
        assert glyph == "\u22ee"  # ⋮ VERTICAL ELLIPSIS
    assert "\u22ef" not in aside  # ⋯ HORIZONTAL ELLIPSIS is the wrong affordance


def test_anchor_names_are_unique_across_teams_and_folders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # Every row needs its OWN anchor name, or every menu anchors to whichever
    # button the browser resolves first: same count-vs-set check as the
    # popover ids.
    _populate_menu_tree(db_session)
    aside = _aside(authed_client.get(LIST).text)
    anchors = re.findall(r"anchor-name:\s*(--[A-Za-z][\w-]*)", aside)
    assert anchors
    assert len(anchors) == len(set(anchors))
    # Each anchor is the row's menu id namespaced, matching that row's popover.
    menu_ids = re.findall(r'id="(team-menu-\d+|folder-menu-\d+)" popover', aside)
    assert sorted(f"--{m}" for m in menu_ids) == sorted(anchors)


# --- folder icons (iteration 27) --------------------------------------------------


def _row(aside_html: str, href: str) -> str:
    """The sidebar anchor for one exact href (its & renders escaped)."""
    match = re.search(
        rf'<a href="{re.escape(html_escape.escape(href))}"[^>]*>.*?</a>',
        aside_html,
        re.S,
    )
    assert match, f"no sidebar link {href}"
    return match.group(0)


def test_team_rows_are_solid_and_folder_rows_outlined(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The two levels are told apart by icon weight as well as by indent:
    # teams carry the solid folder, folders the same path outlined.
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    login_flow = _folder(db_session, payments, "Login flow")
    aside = _aside(authed_client.get(LIST).text)
    team_row = _row(aside, f"/test-cases?team_id={payments.id}")
    assert 'fill="currentColor"' in team_row
    assert 'stroke="currentColor"' not in team_row
    folder_row = _row(aside, f"/test-cases?team_id={payments.id}&folder_id={login_flow.id}")
    assert 'stroke="currentColor"' in folder_row
    # The outline is the same path drawn, not a lighter fill: no fill at all.
    assert 'fill="none"' in folder_row
    assert 'fill="currentColor"' not in folder_row


def test_all_and_unfiled_rows_reserve_the_slot_without_an_icon(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # Every label starts at the same x for its level, so the two rows that
    # are not folders at all still render the 16px slot — empty.
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    aside = _aside(authed_client.get(LIST).text)  # the fixture leaves two Payments cases unfiled
    for href in ("/test-cases", f"/test-cases?team_id={payments.id}&folder_id=none"):
        row = _row(aside, href)
        assert 'class="mr-1 flex w-4 shrink-0 items-center"' in row
        assert "<svg" not in row


def test_left_padding_marks_the_level_not_the_icon(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # The slot renders on every row, so the left padding alone decides the
    # level: pl-2 for All and teams, pl-6 for folders and Unfiled. The
    # old icon-conditional paddings are gone from every row.
    payments = db_session.scalars(select(Team).where(Team.name == "Payments")).one()
    login_flow = _folder(db_session, payments, "Login flow")
    aside = _aside(authed_client.get(LIST).text)
    assert re.search(r"\bpl-2\b", _row(aside, "/test-cases"))
    assert re.search(r"\bpl-2\b", _row(aside, f"/test-cases?team_id={payments.id}"))
    assert re.search(
        r"\bpl-6\b",
        _row(aside, f"/test-cases?team_id={payments.id}&folder_id={login_flow.id}"),
    )
    assert re.search(
        r"\bpl-6\b", _row(aside, f"/test-cases?team_id={payments.id}&folder_id=none")
    )
    for anchor in re.findall(r'<a href="/test-cases[^"]*"[^>]*>', aside):
        assert not re.search(r"\bpl-3\b", anchor)
        assert not re.search(r"\bpl-7\b", anchor)


def test_every_sidebar_row_reserves_the_button_column(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    # pr-7 is unconditional: a menu-less row (All, Unfiled) with less right
    # padding would leave the counts alternating between two x positions
    # down the sidebar, so no row may render pr-3.
    _populate_menu_tree(db_session)
    aside = _aside(authed_client.get(LIST).text)
    rows = re.findall(r'<a href="/test-cases[^"]*"[^>]*>', aside)
    assert rows
    for row in rows:
        assert "pr-7" in row
        assert not re.search(r"\bpr-3\b", row)
