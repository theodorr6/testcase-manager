"""Design reference page: the component gallery at /_design.

Every component macro rendered once, so the page doubles as a living preview
of what pages in this app are composed from. Iteration 9 decides whether it
gets gated behind ENV == "dev".
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.models.user import User
from app.web.deps import get_current_user
from app.web.templates import templates

router = APIRouter()


@router.get("/_design", response_class=HTMLResponse)
async def design_gallery(
    request: Request, user: User | None = Depends(get_current_user)
) -> HTMLResponse:
    # `current_user` fills base.html's header user block; anonymous it renders nothing.
    return templates.TemplateResponse(
        request,
        "_design.html",
        {"current_user": user, "csrf_token": request.session.get("csrf_token", "")},
    )
