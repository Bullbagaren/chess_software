"""The login cookie is marked Secure on a public server, and not on the LAN (plain http)."""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings
from app.main import app


def test_off_by_default_so_the_lan_works_over_http():
    assert Settings(_env_file=None).secure_cookies is False


def test_switched_on_by_the_environment(monkeypatch):
    monkeypatch.setenv("SECURE_COOKIES", "true")
    assert Settings(_env_file=None).secure_cookies is True


def test_the_app_passes_the_setting_to_the_session_cookie():
    from app.config import settings

    [session] = [m for m in app.user_middleware if m.cls is SessionMiddleware]
    assert session.kwargs["https_only"] is settings.secure_cookies


@pytest.mark.parametrize("secure", [True, False])
def test_cookie_flag(secure):
    demo = FastAPI()
    demo.add_middleware(SessionMiddleware, secret_key="x" * 64, https_only=secure)

    @demo.get("/")
    def login(request: Request):
        request.session["user_id"] = 1
        return {}

    cookie = TestClient(demo).get("/").headers["set-cookie"].lower()
    assert ("; secure" in cookie) is secure
