"""Model and migration tests. Expected values come from spec.md §6."""

import time

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Team, TestCase, TestCaseType, TestStep, User
from app.services.users import create_user


def _make_user(session: Session, username: str = "alice") -> User:
    user = User(username=username, password_hash="test-hash-not-real")
    session.add(user)
    session.flush()
    return user


def _make_team(session: Session, name: str = "Backend") -> Team:
    team = Team(name=name)
    session.add(team)
    session.flush()
    return team


def _make_type(session: Session, name: str = "Load") -> TestCaseType:
    type_ = TestCaseType(name=name)
    session.add(type_)
    session.flush()
    return type_


def _make_case(session: Session, name: str = "Log in as admin") -> TestCase:
    user = _make_user(session)
    team = _make_team(session)
    type_ = _make_type(session)
    case = TestCase(
        name=name,
        type_id=type_.id,
        team_id=team.id,
        owner_id=user.id,
        author_id=user.id,
    )
    session.add(case)
    session.flush()
    return case


def test_migration_creates_all_eight_tables(db_engine: Engine) -> None:
    tables = set(inspect(db_engine).get_table_names()) - {"alembic_version"}
    assert tables == {
        "users",
        "teams",
        "test_case_types",
        "test_cases",
        "test_steps",
        "folders",
        "attachments",
        "api_tokens",
    }


def test_three_types_seeded_in_insertion_order(db_session: Session) -> None:
    count = db_session.scalar(select(func.count()).select_from(TestCaseType))
    assert count == 3
    # spec.md §6: types order by id — insertion order — and new types append.
    types = db_session.scalars(select(TestCaseType).order_by(TestCaseType.id)).all()
    assert [type_.name for type_ in types] == ["Sanity", "Smoke", "Regression"]
    assert all(type_.is_active for type_ in types)


def test_steps_round_trip_ordered_by_position(db_session: Session) -> None:
    case = _make_case(db_session)
    # Insert out of order: the relationship, not insertion order, must order them.
    rows = [
        (3, "Log out", "Session ends"),
        (1, "Open the login page", "Form is shown"),
        (2, "Enter credentials", None),
    ]
    for position, action, expected in rows:
        db_session.add(
            TestStep(
                test_case_id=case.id, position=position, action=action, expected_result=expected
            )
        )
    db_session.flush()

    fetched = db_session.get(TestCase, case.id)
    assert fetched is not None
    assert [step.position for step in fetched.steps] == [1, 2, 3]
    assert [step.action for step in fetched.steps] == [
        "Open the login page",
        "Enter credentials",
        "Log out",
    ]
    assert [step.expected_result for step in fetched.steps] == [
        "Form is shown",
        None,
        "Session ends",
    ]


def test_deleting_test_case_deletes_steps(db_session: Session) -> None:
    case = _make_case(db_session)
    db_session.add_all(
        [
            TestStep(test_case_id=case.id, position=1, action="Do a"),
            TestStep(test_case_id=case.id, position=2, action="Do b"),
        ]
    )
    db_session.flush()
    assert db_session.scalar(select(func.count()).select_from(TestStep)) == 2

    db_session.delete(case)
    db_session.flush()

    assert db_session.scalar(select(func.count()).select_from(TestStep)) == 0


def test_nonexistent_team_id_raises(db_session: Session) -> None:
    user = _make_user(db_session)
    db_session.add(
        TestCase(
            name="Bad team",
            type_id=1,
            team_id=999999,
            owner_id=user.id,
            author_id=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_username_raises(db_session: Session) -> None:
    _make_user(db_session, "dup")
    db_session.add(User(username="dup", password_hash="test-hash-not-real"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_team_name_raises(db_session: Session) -> None:
    _make_team(db_session, "Dup")
    db_session.add(Team(name="Dup"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_type_name_raises(db_session: Session) -> None:
    _make_type(db_session, "Dup")
    db_session.add(TestCaseType(name="Dup"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_duplicate_step_position_raises(db_session: Session) -> None:
    case = _make_case(db_session)
    db_session.add_all(
        [
            TestStep(test_case_id=case.id, position=1, action="First"),
            TestStep(test_case_id=case.id, position=1, action="Also first"),
        ]
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_username_stored_lowercase(db_session: Session) -> None:
    user = _make_user(db_session, "Alice_QA")
    db_session.expire(user)
    assert user.username == "alice_qa"


@pytest.mark.parametrize(
    "bad",
    [
        "",  # shorter than 3
        "ab",  # shorter than 3
        "a" * 51,  # longer than 50
        "-lead",  # starts with a separator
        "qa@x",  # @ is not in the allowed set
        "qa lead",  # spaces are not in the allowed set
    ],
)
def test_invalid_username_rejected(db_session: Session, bad: str) -> None:
    with pytest.raises(ValueError):
        db_session.add(User(username=bad, password_hash="x"))
        db_session.flush()


@pytest.mark.parametrize("bad", ["ab", "qa@x"])
def test_create_user_rejects_bad_username_and_writes_nothing(db_session: Session, bad: str) -> None:
    with pytest.raises(ValueError):
        create_user(db_session, bad, "irrelevant-password")
    assert db_session.scalar(select(func.count()).select_from(User)) == 0


def test_max_length_username_accepted(db_session: Session) -> None:
    _make_user(db_session, "a" * 50)


def test_timestamps_populated_and_updated_on_change(db_session: Session) -> None:
    case = _make_case(db_session)
    assert case.created_at is not None
    assert case.updated_at is not None
    created_at = case.created_at

    time.sleep(0.05)
    case.name = "Log in as admin (edited)"
    db_session.flush()

    assert case.created_at == created_at
    assert case.updated_at > created_at
