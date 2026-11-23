"""The JSON API routes (spec.md §7, 21b).

No /v1 prefix, deliberately: the only client is `client/` in this repo,
installed from it and versioned with the API (DECISIONS.md 2026-11-21). A
version segment would be ceremony for a compatibility problem that cannot
arise here (21b §2) — its absence in main.py's include_router is a
decision, not an oversight.

Every route calls the same services/ functions the web routes do: the whole
reason services/ is framework-free is that both front ends share it (21b §2).
Nothing here creates a team, type or folder — an API token grants create and
update on test cases, and nothing else (spec.md §8, 21b §7).
"""

import logging

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.schemas import (
    AttachmentOut,
    AttachmentWriteOut,
    MeOut,
    NamedRef,
    StepOut,
    TestCaseIn,
    TestCaseOut,
    TestCaseWriteOut,
)
from app.db.session import get_db
from app.models.attachment import Attachment
from app.models.folder import Folder
from app.models.team import Team
from app.models.test_case import TestCase
from app.models.test_case_type import TestCaseType
from app.models.user import User
from app.services import api_tokens as api_tokens_service
from app.services import attachments as attachments_service
from app.services import folders as folders_service
from app.services import test_cases as test_cases_service
from app.web.deps import require_api_token

router = APIRouter()
log = logging.getLogger(__name__)


def _active_teams(db: Session) -> list[Team]:
    """Active teams by name — the same rule the web forms use (21b §3)."""
    return list(
        db.scalars(
            select(Team).where(Team.is_active.is_(True)).order_by(func.lower(Team.name))
        ).all()
    )


def _active_types(db: Session) -> list[TestCaseType]:
    """Active types in insertion order, the order they are listed
    everywhere (spec.md §6)."""
    return list(
        db.scalars(
            select(TestCaseType).where(TestCaseType.is_active.is_(True)).order_by(
                TestCaseType.id
            )
        ).all()
    )


def _resolve_name(rows: list[Team] | list[TestCaseType], name: str) -> Team | TestCaseType | None:
    """The row whose name matches case-insensitively, or None.

    Team and type names are unique case-insensitively (8a), so a caller that
    got the casing wrong still resolves to the one row — and at most one row
    can match.
    """
    wanted = name.lower()
    for row in rows:
        if row.name.lower() == wanted:
            return row
    return None


def _detail(options: list[str]) -> str:
    # An empty list reads better spelled out than as a dangling colon.
    return ", ".join(options) or "none"


# --- the discovery endpoints (21b §3) -------------------------------------------


@router.get("/me", response_model=MeOut)
async def me(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> dict[str, str | None]:
    """The token's user and label (spec.md §7): a caller checks it works
    without guessing which of its credentials it is holding."""
    presented = request.headers.get("authorization", "").partition(" ")[2].strip()
    # A second lookup, on purpose: require_api_token returns the User, and
    # the label lives on the token row. The token was verified a moment ago
    # in the same session; this is a read of one row by its unique hash.
    row = api_tokens_service.find_by_token(db, presented)
    return {"username": user.username, "label": row.label if row is not None else None}


@router.get("/teams", response_model=list[NamedRef])
async def list_teams(
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> list[dict[str, object]]:
    return [{"id": team.id, "name": team.name} for team in _active_teams(db)]


@router.get("/types", response_model=list[NamedRef])
async def list_types(
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> list[dict[str, object]]:
    return [{"id": test_type.id, "name": test_type.name} for test_type in _active_types(db)]


@router.get("/folders", response_model=list[NamedRef])
async def list_folders(
    team: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> list[dict[str, object]]:
    if team is None:
        raise HTTPException(status_code=400, detail="The team query parameter is required.")
    team_row = _resolve_name(_active_teams(db), team)
    if team_row is None:
        # 404, naming the problem (21b §3): the resource asked for does not
        # exist, unlike a 400 which would blame the caller's phrasing.
        raise HTTPException(status_code=404, detail=f"No active team named '{team}'.")
    return [
        {"id": folder.id, "name": folder.name}
        for folder in folders_service.list_for_team(db, team_row.id)
    ]


# --- create or update (21b §4) ----------------------------------------------------


@router.post("/test-cases")
async def upsert_test_case(
    payload: TestCaseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> JSONResponse:
    """Create, or update by external_id (spec.md §7).

    Names are resolved against the database before anything is written, and
    a name that does not exist is a 400 that NAMES the valid options — the
    caller is often a model, and a bare "invalid team" gives it nothing to
    correct (21b §4). Nothing is ever created implicitly: a typo would
    silently grow the taxonomy, and nobody would notice until the sidebar
    had two spellings of the same thing.
    """
    teams = _active_teams(db)
    team = _resolve_name(teams, payload.team)
    if team is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown team '{payload.team}'. "
                f"Active teams: {_detail([t.name for t in teams])}."
            ),
        )
    types = _active_types(db)
    case_type = _resolve_name(types, payload.type)
    if case_type is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown type '{payload.type}'. "
                f"Active types: {_detail([t.name for t in types])}."
            ),
        )
    folder_id: int | None = None
    if payload.folder is not None:
        # In THAT team (21b §4): "Login flow" may exist in several teams,
        # and the one that matters is the team of this request.
        folder = db.scalar(
            select(Folder).where(
                Folder.team_id == team.id,
                func.lower(Folder.name) == payload.folder.lower(),
            )
        )
        if folder is None:
            team_folders = [
                f.name for f in folders_service.list_for_team(db, team.id)
            ]
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unknown folder '{payload.folder}' in team '{team.name}'. "
                    f"Folders in '{team.name}': {_detail(team_folders)}."
                ),
            )
        folder_id = folder.id

    steps = [(step.action, step.expected_result) for step in payload.steps]
    existing = None
    if payload.external_id is not None:
        # The upsert key (spec.md §6). external_id is never touched on
        # update: it is the automation test's own identifier, not an
        # editable field.
        existing = db.scalar(select(TestCase).where(TestCase.external_id == payload.external_id))

    if existing is None:
        case = test_cases_service.create(
            db,
            name=payload.name,
            prerequisites=payload.prerequisites,
            description=payload.description,
            type_id=case_type.id,
            team_id=team.id,
            is_automated=payload.is_automated,
            jira_key=payload.jira_key,
            folder_id=folder_id,
            steps=steps,
            author=user,
            external_id=payload.external_id,
        )
        created = True
    else:
        # Update replaces the steps wholesale, as the web edit does — the
        # service owns the flush-before-reassign the (test_case_id,
        # position) constraint needs (21b §4).
        case = test_cases_service.update(
            db,
            existing,
            name=payload.name,
            prerequisites=payload.prerequisites,
            description=payload.description,
            type_id=case_type.id,
            team_id=team.id,
            is_automated=payload.is_automated,
            jira_key=payload.jira_key,
            folder_id=folder_id,
            steps=steps,
            editor=user,
        )
        created = False

    body = TestCaseWriteOut(
        id=case.id,
        display_id=f"TC-{case.id}",
        # The request's base URL, not a hardcoded host (21b §4): the app may
        # sit behind any origin.
        url=str(request.base_url) + f"test-cases/{case.id}",
        created=created,
    )
    # 201 created, 200 updated: the caller distinguishes the two outcomes by
    # status code as well as the body.
    return JSONResponse(status_code=201 if created else 200, content=body.model_dump())


# --- read one back (21b §5) ---------------------------------------------------------


@router.get("/test-cases/{case_id}", response_model=TestCaseOut)
async def get_test_case(
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> TestCaseOut:
    case = test_cases_service.get(db, case_id)
    if case is None:
        # HTTPException answers JSON here: main.py's /api/ handler (21a §5).
        raise HTTPException(status_code=404, detail=f"Test case {case_id} not found.")
    return TestCaseOut(
        id=case.id,
        display_id=f"TC-{case.id}",
        external_id=case.external_id,
        name=case.name,
        prerequisites=case.prerequisites,
        description=case.description,
        # Names, not ids: the client verifies against what it sent (21b §5).
        type=case.type.name,
        team=case.team.name,
        folder=case.folder.name if case.folder is not None else None,
        is_automated=case.is_automated,
        jira_key=case.jira_key,
        steps=[
            StepOut(
                position=step.position,
                action=step.action,
                expected_result=step.expected_result,
            )
            for step in case.steps
        ],
        attachments=[
            AttachmentOut(
                id=attachment.id,
                filename=attachment.original_filename,
                size_bytes=attachment.size_bytes,
            )
            for attachment in case.attachments
        ],
    )


# --- attachments (21b §6) -------------------------------------------------------------


@router.post("/test-cases/{case_id}/attachments")
async def attach_file(
    case_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_api_token),
) -> JSONResponse:
    """One file per call, same service and same caps as the web upload
    (21b §6): the limits and the checks live in services/attachments, not
    here, so the two front ends share one set of rules."""
    case = test_cases_service.get(db, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"Test case {case_id} not found.")

    # The cap is per CASE, counting what is already there (20b §1), checked
    # before anything is read so a rejected submission writes no files.
    existing_count = len(case.attachments)
    if existing_count >= attachments_service.MAX_FILES_PER_CASE:
        remaining = attachments_service.MAX_FILES_PER_CASE - existing_count
        raise HTTPException(
            status_code=400,
            detail=(
                f"This case already has {existing_count} files; "
                f"you can add {remaining} more."
            ),
        )

    filename = attachments_service.sanitize_filename(file.filename or "")
    if not filename:
        # A curl -F file=@/dev/shm/x without a name is a caller mistake,
        # not the browser's "no file chosen" empty part (20a, section 4).
        raise HTTPException(status_code=400, detail="The file has no name.")

    # Chunked read, per-file cap checked while streaming (20a, section 4).
    size, payload = await attachments_service.read_bounded(file.read)
    if error := attachments_service.check_file_size(size):
        raise HTTPException(status_code=400, detail=error)

    stored_name = attachments_service.store(payload)
    attachment = Attachment(
        test_case_id=case.id,
        stored_name=stored_name,
        original_filename=filename,
        size_bytes=size,
        content_type=(file.content_type or "application/octet-stream")[:255],
        uploaded_by_id=user.id,
    )
    try:
        db.add(attachment)
        db.commit()
    except Exception:
        # The web path's cleanup (20a, section 4): whatever was written goes
        # back to where it came from.
        attachments_service.delete(stored_name)
        db.rollback()
        log.exception("storing an API-uploaded attachment failed")
        raise HTTPException(
            status_code=500, detail="The uploaded file could not be stored."
        ) from None
    db.refresh(attachment)
    body = AttachmentWriteOut(
        id=attachment.id,
        filename=attachment.original_filename,
        size_bytes=attachment.size_bytes,
    )
    return JSONResponse(status_code=201, content=body.model_dump())
