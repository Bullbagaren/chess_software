"""Versioned static URLs, so browsers never keep a stale stylesheet."""

import os

from fastapi.testclient import TestClient

from app import templating
from app.main import app


def test_static_url_has_a_content_version(tmp_path, monkeypatch):
    monkeypatch.setattr(templating, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(templating, "_static_versions", {})
    css = tmp_path / "site.css"
    css.write_text("body { color: red }")
    first = templating.static_url("site.css")
    assert first.startswith("/static/site.css?v=")

    css.write_text("body { color: blue }")
    os.utime(css, (css.stat().st_atime, css.stat().st_mtime + 5))  # make sure mtime moves
    assert templating.static_url("site.css") != first  # changed file -> new URL


def test_missing_file_falls_back_to_plain_url(tmp_path, monkeypatch):
    monkeypatch.setattr(templating, "STATIC_DIR", tmp_path)
    assert templating.static_url("nope.js") == "/static/nope.js"


def test_pages_link_the_versioned_stylesheet():
    page = TestClient(app).get("/login").text
    assert "/static/css/main.css?v=" in page
    assert "/static/js/theme.js?v=" in page
