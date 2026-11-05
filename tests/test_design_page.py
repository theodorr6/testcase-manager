"""Tests for the /_design component gallery (iteration 2).

No database involved: these tests use only the `client` fixture.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

APP_CSS = Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css"


def test_design_page_renders(client: TestClient) -> None:
    response = client.get("/_design")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_design_page_contains_each_macro_group(client: TestClient) -> None:
    html = client.get("/_design").text
    # Assert on stable macro output, not on sample prose.
    assert "bg-indigo-600" in html  # primary button
    assert "bg-rose-600" in html  # destructive button
    assert "rounded-full" in html  # badge pill
    assert 'name="sample_name"' in html  # text input
    assert '<textarea name="sample_description"' in html  # textarea
    assert '<select name="sample_type"' in html  # select
    assert '<input type="checkbox" name="sample_flag"' in html  # checkbox
    assert "<thead" in html  # table header row
    assert "text-center" in html  # empty state (the only centred block on the page)
    assert 'role="alert"' in html  # alert


@pytest.mark.skipif(
    not APP_CSS.exists(),
    reason=(
        "app/static/css/app.css is missing — run the Tailwind build: "
        "tailwindcss -i app/static/css/input.css -o app/static/css/app.css --minify"
    ),
)
def test_app_css_is_served(client: TestClient) -> None:
    response = client.get("/static/css/app.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
