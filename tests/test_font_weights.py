"""App-wide guard: no template may use weight 500.

spec.md §9 (28) allows only weights 400, 600 and 700. The weight-500 utility
is ``font-weight: 500`` and, with no web font loaded, resolves DOWN to
Regular on a system stack that ships no 500 face (most Linux families), so the
emphasis silently disappears. The rule is app-wide and cheap to state, so a new
template that reaches for weight 500 is told by a failing test rather than by a
colleague on a different operating system.
"""

from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"

# Built by concatenation, not written as one literal: Tailwind v4 scans source
# files for class candidates, and the contiguous token here would be picked up
# and re-emitted as the very weight-500 utility this change removes from the
# build. Split, the scanner never sees it; the joined value is the string the
# guard looks for.
_FORBIDDEN = "font-" + "medium"


def test_no_template_uses_font_medium() -> None:
    """Every .html template, present or added later, carries no weight 500.

    The directory is walked (not a fixed list) so a template added later is
    covered automatically.
    """
    offenders = sorted(
        str(path.relative_to(TEMPLATES_DIR.parent))
        for path in TEMPLATES_DIR.rglob("*.html")
        if _FORBIDDEN in path.read_text(encoding="utf-8")
    )
    assert offenders == [], f"templates still use weight 500: {offenders}"
