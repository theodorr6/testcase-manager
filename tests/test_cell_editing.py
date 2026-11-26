"""Tests for inline cell editing (iteration 25e; the menu shape is 25e⁴;
Team is 25f — spec.md §6 Inline editing, §7).

Four fields are editable from the list: Type, Team, Automated, Owner. Team is
the one with consequences (spec.md §6): it clears the case's folder, the
sidebar's counts move, and a filtered row can leave the list — so a team
change answers HX-Refresh while the other three keep swapping their cell.
The Jira key went with its field (25e²): its route now 404s like any other
unknown field, and that absence is pinned below.

The cell is NEVER a form control (spec.md §6): it stays the badge or text it
is, and clicking opens a menu of options anchored beneath it. Choosing one
posts through the same routes 25e built — the allowlist, the validation and
the service are unchanged — and the answer replaces the cell's wrapper, so
the menu closes and the new cell is rebound in one htmx-performed swap.

Expected values come from the spec: the field name is an allowlist (an
unknown field is a 404, not a writable column), the menus offer active rows
plus the case's own deactivated one, and the current value is marked with a
check.
"""

import re
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services.users import create_user
from tests.conftest import TEST_PASSWORD

LIST = "/test-cases"
# The list's column order: Type, Team, Automated, Owner.
FIELDS = ("type_id", "team_id", "is_automated", "owner_id")


def _teams(db_session: Session) -> dict[str, Team]:
    return {team.name: team for team in db_session.scalars(select(Team)).all()}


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


def _menu_option_label(html: str, label: str) -> str:
    """The menu row for an option, whether or not it is the checked one."""
    match = re.search(rf">((?:✓ )?{re.escape(label)})</button>", html)
    assert match, f"no menu row for {label!r}"
    return match.group(1)


# --- saving the three fields --------------------------------------------------


def test_type_cell_saves_and_renders(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)
    smoke = _type(db_session, "Smoke")

    response = _post_cell(authed_client, case.id, "type_id", str(smoke.id), csrf)

    assert response.status_code == 200
    # The answer is the cell's wrapper: the NEW badge on the trigger, the
    # trigger's popover wiring back on it, and no option left in the menu.
    # The badge renders its label on its own line; match whitespace-flexible.
    assert re.search(rf">\s*{smoke.name}\s*</span>", response.text)
    assert f'popovertarget="cell-menu-{case.id}-type_id"' in response.text
    assert "<form" not in response.text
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
    assert "<form" not in response.text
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
    assert "<form" not in response.text
    assert _reloaded(db_session, case.id).owner_id == other.id


def test_team_cell_saves_and_clears_the_folder(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """25f, section 2: changing the team clears the folder — a folder belongs
    to one team, so the old one is wrong — and the change is an edit, so
    updated_by and updated_at move as with the other fields."""
    case = test_cases[0]
    teams = _teams(db_session)
    target = teams["Identity"]
    assert case.team_id != target.id
    folder = Folder(name="Login flow", team_id=case.team_id)
    db_session.add(folder)
    db_session.flush()
    case.folder_id = folder.id
    author = create_user(db_session, "stale_editor", TEST_PASSWORD)
    stale = case.updated_at - timedelta(hours=1)
    case.updated_by_id = author.id
    case.updated_at = stale
    db_session.commit()
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "team_id", str(target.id), csrf)

    # The team change is more than its cell (spec.md §6, 25f, section 2):
    # HX-Refresh, not the wrapper swap the other three fields answer with.
    assert response.status_code == 204
    assert response.headers["HX-Refresh"] == "true"
    saved = _reloaded(db_session, case.id)
    assert saved.team_id == target.id
    assert saved.folder_id is None
    signer_in = db_session.scalars(select(User).where(User.username == "qa_lead")).one()
    assert saved.updated_by_id == signer_in.id
    assert saved.updated_at > stale


def test_the_other_fields_still_swap_their_cell(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """25f, section 2, the other half of the branch: only team reloads. The
    three other fields keep answering with the cell's wrapper — asserting
    both halves, since the divergence is the point and would otherwise read
    as an oversight."""
    case = test_cases[0]
    current = _reloaded(db_session, case.id)
    type_id = next(
        t.id for t in (_type(db_session, n) for n in ("Sanity", "Smoke", "Regression"))
        if t.id != current.type_id
    )
    owner = create_user(db_session, "cell_owner", TEST_PASSWORD)
    automated = "false" if current.is_automated else "true"
    csrf = _csrf_token(authed_client.get(LIST).text)

    for field, value in (
        ("type_id", str(type_id)),
        ("is_automated", automated),
        ("owner_id", str(owner.id)),
    ):
        response = _post_cell(authed_client, case.id, field, value, csrf)
        assert response.status_code == 200
        assert "HX-Refresh" not in response.headers
        # The wrapper: the new trigger in place, its menu wiring back on it.
        assert f'popovertarget="cell-menu-{case.id}-{field}"' in response.text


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


# --- the menus' deactivated-row rule -------------------------------------------


def test_type_menu_contains_deactivated_current_type(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The rule the forms already use: a case never loses its type because
    someone retired one — the menu keeps the case's own inactive row."""
    case = test_cases[0]
    current = _reloaded(db_session, case.id).type
    current.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "type_id").text

    # The check may prefix it: it is the current value.
    assert f"{current.name} (inactive)</button>" in html
    # The active types are still offered.
    assert ">Smoke</button>" in html
    assert ">Sanity</button>" in html


def test_type_menu_excludes_a_deactivated_type_the_case_does_not_have(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    assert _reloaded(db_session, case.id).type_id != _type(db_session, "Smoke").id
    smoke = _type(db_session, "Smoke")
    smoke.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "type_id").text

    assert "Smoke" not in html


def test_owner_menu_follows_the_same_rule(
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

    # The check may prefix it: it is the current owner.
    assert f"{departed.username} (inactive)</button>" in html
    assert f"{stranger.username}" not in html
    # The signer-in is offered, and in the admin list's order (username).
    assert ">qa_lead</button>" in html


def test_the_current_value_is_marked_with_a_check(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The menu must be readable at a glance (spec.md §6): a check against
    the current value, and exactly one — a second check says two values are
    saved, and none says the case holds a value the menu does not offer."""
    case = test_cases[0]
    reloaded = _reloaded(db_session, case.id)
    expected = {
        "type_id": reloaded.type.name,
        "team_id": reloaded.team.name,
        "is_automated": "Automated" if reloaded.is_automated else "Manual",
        "owner_id": reloaded.owner.username,
    }
    all_labels = {
        "type_id": [_type(db_session, n).name for n in ("Sanity", "Smoke", "Regression")],
        "team_id": [t.name for t in db_session.scalars(select(Team)) if t.is_active],
        "is_automated": ["Automated", "Manual"],
        "owner_id": [u.username for u in db_session.scalars(select(User)) if u.is_active],
    }
    if reloaded.owner.username not in all_labels["owner_id"]:
        all_labels["owner_id"].append(reloaded.owner.username)
    for field in FIELDS:
        html = _get_cell(authed_client, case.id, field).text
        checked = [
            label for label in all_labels[field] if _menu_option_label(html, label).startswith("✓")
        ]
        assert checked == [expected[field]], f"{field}: the check is not on the current value"


# --- the team's deactivated-row rule ------------------------------------------


def test_team_menu_contains_deactivated_current_team(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The rule the other pickers already follow (spec.md §6): a case never
    loses its team because someone retired one — the menu keeps the case's
    own inactive row."""
    case = test_cases[0]
    current = _reloaded(db_session, case.id).team
    current.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "team_id").text

    # The check may prefix it: it is the current value.
    assert f"{current.name} (inactive)</button>" in html
    # The active teams are still offered.
    assert ">Identity</button>" in html


def test_team_menu_excludes_a_deactivated_team_the_case_does_not_have(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[0]
    identity = _teams(db_session)["Identity"]
    assert case.team_id != identity.id
    identity.is_active = False
    db_session.commit()

    html = _get_cell(authed_client, case.id, "team_id").text

    assert "Identity" not in html


# --- the flash of a team change ------------------------------------------------


def test_team_flash_names_the_cleared_folder(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The list has no folder column, so a cleared folder is invisible
    (spec.md §6, 25f, section 2): the toast names it. A change with no folder
    in the way says nothing about one."""
    case = test_cases[0]
    target = _teams(db_session)["Identity"]
    folder = Folder(name="Login flow", team_id=case.team_id)
    db_session.add(folder)
    db_session.flush()
    case.folder_id = folder.id
    db_session.commit()
    csrf = _csrf_token(authed_client.get(LIST).text)

    assert _post_cell(authed_client, case.id, "team_id", str(target.id), csrf).status_code == 204

    # HX-Refresh means the next full page shows the toast: it is there, and
    # it names both what happened and what was lost.
    html = authed_client.get(LIST).text
    assert "moved to Identity" in html
    assert "removed from Login flow" in html


def test_team_flash_plain_when_there_was_no_folder(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    case = test_cases[1]
    assert _reloaded(db_session, case.id).folder_id is None
    target = _teams(db_session)["Payments"]
    assert case.team_id != target.id
    csrf = _csrf_token(authed_client.get(LIST).text)

    assert _post_cell(authed_client, case.id, "team_id", str(target.id), csrf).status_code == 204

    html = authed_client.get(LIST).text
    assert "moved to Payments" in html
    assert "removed from" not in html


# --- the fragments -------------------------------------------------------------


def test_menu_is_a_fragment(authed_client: TestClient, test_cases: list[TestCase]) -> None:
    case = test_cases[0]
    for field in FIELDS:
        response = _get_cell(authed_client, case.id, field)
        assert response.status_code == 200
        assert "<html" not in response.text
        assert "<nav" not in response.text


def test_menu_render_does_not_consume_the_flash(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """page=False (iteration 22): a fragment fetched between the write and
    the reload must not pop the flash, or the toast is eaten."""
    case = test_cases[0]
    csrf = _csrf_token(authed_client.get(LIST).text)
    # Clone sets a flash and 303s: the toast is pending for the next full page.
    clone = authed_client.post(f"/test-cases/{case.id}/clone", data={"csrf_token": csrf})
    assert clone.status_code == 303

    menu = _get_cell(authed_client, case.id, "type_id")
    assert menu.status_code == 200
    assert "data-toast" not in menu.text

    html = authed_client.get(LIST).text
    assert "data-toast" in html


# --- the list and the menu wiring ----------------------------------------------


def test_list_cells_are_the_buttons_that_open_their_menus(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """The cell is the <button> it always was — content-sized, keyboard-
    reachable, announcing itself — now with a popovertarget instead of an
    hx-swap (spec.md §6: never a form control, so content-sized again: no
    w-full on the trigger, the cell's own small hover, not the column's)."""
    case = test_cases[0]
    html = authed_client.get(LIST).text
    for field in FIELDS:
        trigger = re.search(
            rf'<button [^>]*popovertarget="cell-menu-{case.id}-{field}"[^>]*>', html
        )
        assert trigger, f"no trigger button for {field}"
        tag = trigger.group(0)
        # The menu opens on the same click that fetches its options, and the
        # options land in this trigger's own popover body.
        assert f'hx-get="/test-cases/{case.id}/cell/{field}"' in tag
        assert 'hx-trigger="click once"' in tag
        assert f'hx-target="next #cell-menu-{case.id}-{field}"' in tag
        assert 'hx-post' not in tag, "the display cell must never carry a save verb"
        # Content-sized: the w-full that pinned the old swap-in geometry is
        # gone from the trigger with the geometry.
        classes = set(re.search(r'class="([^"]+)"', tag).group(1).split())
        assert "w-full" not in classes
    assert 'aria-label="Change Type for TC-' in html
    assert 'aria-label="Change Team for TC-' in html


def test_cell_menu_anchor_names_and_popover_ids_are_unique(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """15b's rule, where it bites hardest: a page of rows × three fields is
    where a shared anchor name shows up loudly — every menu would anchor to
    whichever button the browser resolves first."""
    html = authed_client.get(LIST).text
    anchors = re.findall(r"anchor-name:\s*(--[A-Za-z][\w-]*)", html)
    assert len(anchors) == len(set(anchors)), "an anchor name is shared"
    # Each cell's anchor is its own popover id namespaced, as in the sidebar.
    cell_ids = re.findall(r'id="(cell-menu-\d+-[a-z_]+)" popover', html)
    expected = {f"cell-menu-{case.id}-{field}" for case in test_cases for field in FIELDS}
    assert set(cell_ids) == expected
    cell_anchors = [anchor for anchor in anchors if anchor.startswith("--cell-menu-")]
    assert sorted(cell_anchors) == sorted(f"--{menu_id}" for menu_id in cell_ids)
    # Each popover anchors to itself, not to a neighbour's button.
    for case in test_cases:
        for field in FIELDS:
            assert (
                f'style="position-anchor: --cell-menu-{case.id}-{field};"' in html
            )
            popover = re.search(
                rf'<div id="cell-menu-{case.id}-{field}" popover[^>]*>', html
            )
            assert popover, f"no popover for {case.id}/{field}"
            classes = set(re.search(r'class="([^"]+)"', popover.group(0)).group(1).split())
            # The menu opens rightward, left-aligned to the cell (span-right).
            # flip-inline mirrors it back leftward when there is no room at the
            # right edge — the Owner column is the case on a narrow window —
            # while flip-block alone only handles running off the bottom.
            assert "[position-area:bottom_span-right]" in classes
            assert "[position-try-fallbacks:flip-block,flip-inline]" in classes


def test_menu_options_are_forms_that_save_to_the_wrapper(
    authed_client: TestClient, test_cases: list[TestCase]
) -> None:
    """Each option is a form (25e⁴, section 3): the value in a hidden
    input, the CSRF token on the form — a save is a write, and a link would
    403 — posting to the field's route and targeting the WRAPPER with
    outerHTML, so the answer replaces the cell and its menu together. The
    plain method/action stay because every operation is a URL that accepts a
    form POST (spec.md §4)."""
    case = test_cases[0]
    for field in FIELDS:
        html = _get_cell(authed_client, case.id, field).text
        forms = re.findall(r"<form [^>]*>.*?</form>", html, re.S)
        assert forms, f"no option forms for {field}"
        for form in forms:
            assert f'action="/test-cases/{case.id}/cell/{field}"' in form
            assert f'hx-post="/test-cases/{case.id}/cell/{field}"' in form
            assert 'hx-target="closest [data-cell-wrapper]"' in form
            assert 'hx-swap="outerHTML"' in form
            assert 'name="value"' in form
            assert 'name="csrf_token"' in form


# --- the answer to a save ------------------------------------------------------


def test_save_answers_with_the_wrapper_carrying_the_new_value(
    authed_client: TestClient, db_session: Session, test_cases: list[TestCase]
) -> None:
    """The swap's server half: the POST answers with the cell's WRAPPER —
    the list's own macro, the NEW value on it, no option forms left in the
    menu — and it is the SAME markup the list row renders in that cell, so
    the two sides of the swap cannot drift. htmx performs the swap and
    rebinds the trigger itself: the client half no longer exists."""
    case = test_cases[0]
    current = _reloaded(db_session, case.id).type_id
    for name in ("Smoke", "Sanity", "Regression"):
        target = _type(db_session, name)
        if target.id != current:
            break
    csrf = _csrf_token(authed_client.get(LIST).text)

    response = _post_cell(authed_client, case.id, "type_id", str(target.id), csrf)

    assert response.status_code == 200
    # The wrapper: the trigger that reopens the menu, the new value on it,
    # an (empty) menu, and no forms.
    assert f'popovertarget="cell-menu-{case.id}-type_id"' in response.text
    assert re.search(rf">\s*{target.name}\s*</span>", response.text)
    assert "<form" not in response.text

    # And it is the SAME markup the list renders in that cell.
    list_html = authed_client.get(LIST).text
    cells = [
        td
        for td in re.findall(r"<td[^>]*>.*?</td>", list_html, re.S)
        if f'popovertarget="cell-menu-{case.id}-type_id"' in td
    ]
    assert len(cells) == 1, "the type cell is not in the list"
    assert re.sub(r"</?td[^>]*>", "", cells[0]).strip() == response.text.strip()
