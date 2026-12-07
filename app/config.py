from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/chess.db"
    secret_key: str = "change-me"
    # FIDE Dutch Swiss pairing engine (bbpPairings), installed in the Docker image
    bbppairings_path: str = "/usr/local/bin/bbpPairings"
    # Persistent files (uploaded chess engines live in <data_dir>/engines)
    data_dir: str = "./data"
    # Chess engines running at the same time, across all users (protects the server's CPU)
    engine_max_concurrent: int = 2
    # Largest engine upload (Stockfish with its built-in network is ~80 MB)
    engine_max_upload_mb: int = 300
    # Check linked Lichess / Chess.com usernames against the platforms' public APIs
    # (needs internet; off = names are only checked for their format)
    platform_lookup: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
