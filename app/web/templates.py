"""Shared Jinja2 template instance.

Route modules import `templates` rather than building their own, so the
template directory is resolved exactly once — from `__file__`, never from the
working directory (the same bug iteration 1b fixed in conftest.py).
"""

from pathlib import Path

from fastapi.templating import Jinja2Templates

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
