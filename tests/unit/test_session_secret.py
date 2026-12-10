"""The key signing the login cookie is never a value from the code."""

import pytest

from app.config import SECRET_KEY_FILE, Settings, session_secret


def settings(tmp_path, key: str) -> Settings:
    return Settings(secret_key=key, data_dir=str(tmp_path), _env_file=None)


@pytest.mark.parametrize("key", ["", "change-me", "  CHANGE-ME  "])
def test_missing_or_public_key_is_replaced_by_a_random_one(tmp_path, key):
    first = session_secret(settings(tmp_path, key))
    assert first.lower() != "change-me" and len(first) >= 64
    assert (tmp_path / SECRET_KEY_FILE).read_text() == first
    # Kept across restarts: logins stay valid
    assert session_secret(settings(tmp_path, key)) == first


def test_every_server_gets_its_own_key(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    assert session_secret(settings(a, "")) != session_secret(settings(b, ""))


def test_a_key_of_your_own_is_used_as_it_is(tmp_path):
    own = "x" * 50
    assert session_secret(settings(tmp_path, own)) == own
    assert not (tmp_path / SECRET_KEY_FILE).exists()


def test_a_damaged_key_file_is_reported(tmp_path):
    (tmp_path / SECRET_KEY_FILE).write_text("short")
    with pytest.raises(RuntimeError, match="too short"):
        session_secret(settings(tmp_path, ""))
