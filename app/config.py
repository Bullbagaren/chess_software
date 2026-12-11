import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)

# Keys that are public (in the code or the docs) and so protect nothing
WEAK_SECRET_KEYS = {"", "change-me", "changeme", "secret", "dev"}
SECRET_KEY_FILE = "secret_key"


class Settings(BaseSettings):
    """App settings, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/chess.db"
    # Signs the login cookie. Leave it unset: a random key is then made on the first start
    # and kept in <data_dir>/secret_key (see session_secret below).
    secret_key: str = ""
    # FIDE Dutch Swiss pairing engine (bbpPairings), installed in the Docker image
    bbppairings_path: str = "/usr/local/bin/bbpPairings"
    # Persistent files (uploaded chess engines live in <data_dir>/engines)
    data_dir: str = "./data"
    # Chess engines running at the same time, across all users (protects the server's CPU)
    engine_max_concurrent: int = 2
    # Largest engine upload (Stockfish with its built-in network is ~80 MB)
    engine_max_upload_mb: int = 300
    # Admins may upload engines on the website. Uploaded engines run as programs on the
    # server, so a stolen admin login could run anything. Off on a public server
    # (docker-compose.server.yml): engines are then added with scripts/add_engine.py
    engine_uploads: bool = True
    # Check linked Lichess / Chess.com usernames against the platforms' public APIs
    # (needs internet; off = names are only checked for their format)
    platform_lookup: bool = True
    # Login cookie only sent over https. On for a public server (docker-compose.server.yml);
    # off on the LAN, where the app is also used over plain http on port 8000
    secure_cookies: bool = False
    # A new server without an admin offers /register to set one up. Off on a public server
    # (docker-compose.server.yml): there the first admin is made with scripts/create_user.py
    # before the server is started, so nobody else can get there first
    first_run_setup: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def session_secret(config: Settings = settings) -> str:
    """The key that signs the login cookie.

    Anyone who knows it can make a cookie that logs them in as any user, so it must never
    be a value from the code. SECRET_KEY is used when it is set to something of its own;
    otherwise a random key is made once and kept in <data_dir>/secret_key (readable only
    by the app), so logins survive restarts.
    """
    configured = config.secret_key.strip()
    if configured and configured.lower() not in WEAK_SECRET_KEYS:
        return configured
    if configured:
        log.warning("SECRET_KEY is set to a public default and is ignored; using %s/%s",
                    config.data_dir, SECRET_KEY_FILE)
    path = Path(config.data_dir) / SECRET_KEY_FILE
    try:
        return _read_key(path)
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(64)
    try:
        # O_EXCL: if two processes start at once, only one writes; the other reads its key
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_key(path, wait=True)  # the other process may still be writing it
    with os.fdopen(fd, "w") as f:
        f.write(key)
    log.info("Made a new session key in %s", path)
    return key


def _read_key(path: Path, wait: bool = False) -> str:
    import time

    key = path.read_text().strip()
    for _ in range(40 if wait else 0):
        if key:
            break
        time.sleep(0.05)
        key = path.read_text().strip()
    if len(key) < 32:
        raise RuntimeError(f"{path} holds a key that is too short; delete it to make a new one.")
    return key
