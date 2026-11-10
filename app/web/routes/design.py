"""Design reference page: the component gallery at /_design.

Every component macro rendered once, so the page doubles as a living preview
of what pages in this app are composed from. It is gated behind the
SHOW_DESIGN_GALLERY setting, which defaults to false.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.core.config import get_settings
from app.models.user import User
from app.web.deps import get_current_user
from app.web.templates import render

router = APIRouter()


@router.get("/_design", response_class=HTMLResponse)
async def design_gallery(
    request: Request, user: User | None = Depends(get_current_user)
) -> HTMLResponse:
    # Gated by SHOW_DESIGN_GALLERY (9a §5). 404, not 403: a 403 would confirm
    # the page exists.
    if not get_settings().SHOW_DESIGN_GALLERY:
        raise HTTPException(status_code=404)
    # `user` fills base.html's header user block; anonymous it renders nothing.
    return render(request, "_design.html", user=user)
