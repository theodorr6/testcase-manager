"""Tests for case cloning (iteration 25d, spec.md §6 Cloning and §7).

Expected values come from the spec's Cloning paragraph: the copy carries the
name (prefixed ``Copy of ``, truncated to fit str(200)), prerequisites,
description, type, team, folder, automated flag, Jira key and steps — and
NOT external_id, NOT attachments; its author and owner are the cloning user.
"""

import re

from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.attachment import Attachment
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase, TestStep
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services.users import create_user
from tests.conftest import TEST_PASSWORD

LIST = "/test-cases"


def _csrf_token(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no csrf_token input in page"
    return match.group(1)


def _source_case(db_session: Session, **overrides) -> TestCase:
    """A source case owned by its own author, with two steps."""
    author = create_user(db_session, "case_author", TEST_PASSWORD)
    team = Team(name="Clone Team")
    db_session.add(team)
    db_session.flush()  # the folder needs the team's id
    folder = Folder(team_id=team.id, name="Clone flow")
    db_session.add(folder)
    db_session.flush()
    test_type = db_session.scalars(select(TestCaseType).where(TestCaseType.name == "Smoke")).one()
    case = TestCase(
        name="Source case",
        prerequisites="The service is up",
        description="The behaviour under test",
        type_id=test_type.id,
        team_id=team.id,
        is_automated=True,
        jira_key="QA-7777",
        folder_id=folder.id,
        owner_id=author.id,
        author_id=author.id,
        steps=[
            TestStep(position=1, action="Do the first thing"),
            TestStep(position=2, action="Do the second thing", expected_result="It holds"),
        ],
    )
    for key, value in overrides.items():
        setattr(case, key, value)
    db_session.add(case)
    db_session.commit()
    db_session.refresh(case)
    return case


def _clone(client: TestClient, case_id: int, **data) -> Response:
    data.setdefault("csrf_token", _csrf_token(client.get(LIST).text))
    return client.post(f"/test-cases/{case_id}/clone", data=data)


def _cases(db_session: Session) -> list[TestCase]:
    return list(db_session.scalars(select(TestCase).order_by(TestCase.id)).all())


# --- access -------------------------------------------------------------------


def test_clone_requires_login(client: TestClient, db_session: Session) -> None:
    case = _source_case(db_session)
    response = client.post(f"/test-cases/{case.id}/clone", data={})
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_clone_without_csrf_is_403_and_creates_nothing(
    authed_client: TestClient, db_session: Session
) -> None:
    case = _source_case(db_session)
    before = len(_cases(db_session))
    response = authed_client.post(f"/test-cases/{case.id}/clone", data={})
    assert response.status_code == 403
    assert len(_cases(db_session)) == before


# --- what the copy carries ------------------------------------------------------


def test_clone_copies_the_spec_fields_and_steps_in_order(
    authed_client: TestClient, db_session: Session
) -> None:
    source = _source_case(db_session)
    response = _clone(authed_client, source.id)
    assert response.status_code == 303
    assert response.headers["location"] == LIST

    clones = [case for case in _cases(db_session) if case.id != source.id]
    assert len(clones) == 1
    clone = clones[0]
    # The prefix, per spec §6 — and the rest of the copied list, field by field.
    assert clone.name == "Copy of Source case"
    assert clone.prerequisites == source.prerequisites
    assert clone.description == source.description
    assert clone.type_id == source.type_id
    assert clone.team_id == source.team_id
    assert clone.folder_id == source.folder_id
    assert clone.is_automated is source.is_automated
    assert clone.jira_key == source.jira_key
    # The steps, in order: positions renumbered contiguously, content kept.
    steps = sorted(clone.steps, key=lambda step: step.position)
    assert [step.action for step in steps] == [
        "Do the first thing",
        "Do the second thing",
    ]
    assert [step.expected_result for step in steps] == [None, "It holds"]
    assert [step.position for step in steps] == [1, 2]


def test_clone_flash_offers_a_view_link_to_the_new_case(
    authed_client: TestClient, db_session: Session
) -> None:
    source = _source_case(db_session)
    _clone(authed_client, source.id)
    clone = [case for case in _cases(db_session) if case.id != source.id][0]
    page = authed_client.get(LIST)
    # As create does: generated text, a View link to the new case.
    assert f"TC-{clone.id} cloned" in page.text
    assert f'href="/test-cases/{clone.id}"' in page.text


def test_a_200_character_name_clones_to_a_200_character_name(
    authed_client: TestClient, db_session: Session
) -> None:
    source = _source_case(db_session, name="n" * 200)
    response = _clone(authed_client, source.id)
    assert response.status_code == 303
    clone = [case for case in _cases(db_session) if case.id != source.id][0]
    # Truncating the original, not the prefix: still reads as a copy, and
    # fits str(200) — the insert did not fail, and neither did the name.
    assert clone.name.startswith("Copy of ")
    assert len(clone.name) == 200
    assert source.name == "n" * 200


# --- what the copy must NOT carry -----------------------------------------------


def test_clone_has_no_external_id_and_the_original_keeps_its(
    authed_client: TestClient, db_session: Session
) -> None:
    source = _source_case(db_session, external_id="pytest:test_clone.py::test_it")
    _clone(authed_client, source.id)
    clone = [case for case in _cases(db_session) if case.id != source.id][0]
    assert clone.external_id is None
    db_session.refresh(source)
    assert source.external_id == "pytest:test_clone.py::test_it"


def test_clone_has_no_attachments_and_the_original_keeps_its_three(
    authed_client: TestClient, db_session: Session
) -> None:
    source = _source_case(db_session)
    uploader = create_user(db_session, "uploader", TEST_PASSWORD)
    db_session.add_all(
        Attachment(
            test_case_id=source.id,
            stored_name=f"clone-src-{i}",
            original_filename=f"file{i}.txt",
            size_bytes=10,
            content_type="text/plain",
            uploaded_by_id=uploader.id,
        )
        for i in range(3)
    )
    db_session.commit()
    _clone(authed_client, source.id)
    clone = [case for case in _cases(db_session) if case.id != source.id][0]
    clone_attachments = db_session.scalars(
        select(Attachment).where(Attachment.test_case_id == clone.id)
    ).all()
    assert clone_attachments == []
    originals = db_session.scalars(
        select(Attachment).where(Attachment.test_case_id == source.id)
    ).all()
    assert len(originals) == 3


def test_clone_author_and_owner_are_the_cloning_user_not_the_originals(
    authed_client: TestClient, db_session: Session
) -> None:
    # The source is owned and authored by its own author; the clone is a new
    # case created by the signed-in user, so both point at them (spec §6,
    # and 25c's owner-is-not-the-author rule).
    source = _source_case(db_session)
    assert source.author.username == "case_author"
    _clone(authed_client, source.id)
    clone = [case for case in _cases(db_session) if case.id != source.id][0]
    cloner: User = db_session.scalars(select(User).where(User.username == "qa_lead")).one()
    assert clone.author_id == cloner.id
    assert clone.owner_id == cloner.id
    assert clone.author_id != source.author_id
    assert clone.owner_id != source.owner_id
