# Chess Software – TODO

Three pillars: **Tournament management**, **Game analysis**, and **Lichess / Chess.com integration** (auto-fetch games + rating/stat tracking).

**Architecture:** a FastAPI (Python) backend that can be **self-hosted** on a home/club server and used by **multiple users over the local network** (or the internet behind a reverse proxy).

---

## 0. Project setup & stack
- [ ] Python 3.12+ project with `pyproject.toml` (uv or poetry), virtualenv
- [ ] **FastAPI** + **Uvicorn** as the app server
- [ ] **Pydantic v2** schemas for request/response models; `pydantic-settings` for config (`.env`)
- [ ] **SQLAlchemy 2.0** (or SQLModel) ORM + **Alembic** migrations
- [ ] Database: **SQLite** default for small setups, **PostgreSQL** option for multi-user / larger installs (configurable via `DATABASE_URL`)
- [ ] **python-chess** for move validation, PGN/FEN parsing, opening detection, and the Stockfish UCI interface
- [ ] **httpx** (async) for calls to Lichess / Chess.com
- [ ] Frontend choice: server-rendered **Jinja2 + HTMX** (simplest to self-host, single container) *or* a separate SPA (React/Vue) talking to the API
- [ ] Board UI: chessground (Lichess's board) or chessboard.js
- [ ] Linting/formatting (ruff), type checking (mypy/pyright), **pytest** + `httpx.AsyncClient` test setup
- [ ] Project layout: `app/api/` (routers), `app/models/`, `app/schemas/`, `app/services/`, `app/integrations/`, `app/engine/`, `app/tasks/`
- [ ] Data model: User, Player, Tournament, Round, Pairing, Game, LinkedAccount, RatingSnapshot, AnalysisJob

## 1. Multi-user, auth & self-hosting
- [ ] User registration & login (password hashing with argon2/bcrypt)
- [ ] Auth: session cookies (for HTMX frontend) or OAuth2 password flow + JWT (for SPA/API clients)
- [ ] Roles & permissions: **admin** (server settings, users), **arbiter/organizer** (manage tournaments), **player** (own games & stats)
- [ ] First-run setup: create initial admin account
- [ ] Admin options: open registration vs. invite-only, user management
- [ ] Data isolation: each user only sees/edits their own games, analyses, and linked accounts (shared: tournaments they're part of)
- [ ] Bind to `0.0.0.0` with configurable host/port so other devices on the LAN can connect
- [ ] CORS configuration (if a separate frontend is used)
- [ ] **Dockerfile** + **docker-compose.yml** (app + optional Postgres) for one-command self-hosting
- [ ] Bundle/install Stockfish inside the Docker image
- [ ] Persistent volumes for database and uploaded PGNs
- [ ] Docs for running behind a reverse proxy (Caddy/Nginx/Traefik) with HTTPS
- [ ] Health check endpoint (`/health`) and structured logging
- [ ] Backup/restore (DB dump + export command)

## 2. Players & profiles
- [ ] Player profile (name, rating, club, optional FIDE ID) — can exist without a user account (e.g. tournament guests)
- [ ] Link a Player to a User account
- [ ] Link Lichess and/or Chess.com usernames to a profile
- [ ] User settings (default platform, engine depth, theme)

## 3. Tournament creation & management (API + UI)
- [ ] CRUD endpoints for tournaments (`/api/tournaments`)
- [ ] Settings: name, date, location, time control, number of rounds
- [ ] Formats
  - [ ] Round robin (incl. double round robin)
  - [ ] Swiss system (Dutch pairing rules)
  - [ ] Knockout / bracket
- [ ] Register / remove players; import player list (CSV upload)
- [ ] Seeding by rating
- [ ] Automatic pairing generation per round (color balance, no rematches)
- [ ] Byes, withdrawals, forfeits, late entries
- [ ] Manual pairing override (arbiter only)
- [ ] Result entry by arbiter; optionally players report their own results (arbiter confirms)
- [ ] Standings with tiebreaks (Buchholz, Sonneborn-Berger, direct encounter, wins)
- [ ] Crosstable view
- [ ] **Live updates** for pairings/standings via WebSocket or Server-Sent Events (everyone on the network sees changes instantly)
- [ ] Attach PGN to each tournament game (upload or link from Lichess/Chess.com)
- [ ] Export: pairings & standings as PDF/print view, all games as one PGN
- [ ] Public read-only tournament page (no login needed, toggleable)

## 4. Game analysis
- [ ] Import games: paste PGN, upload .pgn file, or pick from fetched online games (`POST /api/games/import`)
- [ ] Interactive board: step through moves, flip board, keyboard navigation
- [ ] Move list with variations, comments, NAGs (!, ?, !?, …)
- [ ] **Server-side Stockfish** via `python-chess` (`chess.engine.popen_uci`, async)
  - [ ] Live position analysis streamed to the browser over WebSocket (eval, best lines, multi-PV)
  - [ ] Configurable depth/time limit and thread/hash settings
- [ ] Full-game auto analysis as a **background job** (don't block requests)
  - [ ] Job queue with limited concurrent engine processes (so multiple users don't overload the server)
  - [ ] Job status endpoint + progress updates
- [ ] Move classification (best / good / inaccuracy / mistake / blunder)
- [ ] Evaluation graph; click to jump to a move
- [ ] Accuracy / average centipawn loss per player
- [ ] Opening detection (ECO code + name)
- [ ] Own variations & annotations; save annotated PGN
- [ ] Personal game library: search/filter by opponent, opening, result, date, color, platform
- [ ] Export analyzed game (annotated PGN, FEN, board image)
- [ ] (Optional) Client-side Stockfish WASM fallback to reduce server load

## 5. Lichess integration (`app/integrations/lichess.py`)
- [ ] Profile & current ratings — `GET https://lichess.org/api/user/{username}`
- [ ] Rating history — `GET https://lichess.org/api/user/{username}/rating-history`
- [ ] Most recent game as PGN — `GET https://lichess.org/api/games/user/{username}?max=1` (Accept: `application/x-chess-pgn`)
- [ ] Last N games / games since a date (`max`, `since`, `perfType`)
- [ ] Handle NDJSON streaming and rate limits (HTTP 429 → back off)
- [ ] (Optional) Lichess OAuth for private data / studies

## 6. Chess.com integration (`app/integrations/chesscom.py`)
- [ ] Player profile — `GET https://api.chess.com/pub/player/{username}`
- [ ] Stats (ratings per time control, best, W/L/D) — `GET https://api.chess.com/pub/player/{username}/stats`
- [ ] Archive list — `GET https://api.chess.com/pub/player/{username}/games/archives`
- [ ] Most recent game: latest monthly archive → last game → `pgn` field
- [ ] Descriptive `User-Agent` header (required by Chess.com); serial requests, respect rate limits
- [ ] Handle empty months / newest month with no games

## 7. Sync & stats tracking
- [ ] `POST /api/sync/latest` — "Fetch my latest game" → opens it directly in the analysis board
- [ ] **Scheduled background sync** for all users' linked accounts (APScheduler, or arq/Celery + Redis for bigger installs)
- [ ] Shared, server-wide request throttling so many users don't hit Lichess/Chess.com rate limits
- [ ] De-duplicate imported games (by platform game ID / URL)
- [ ] Rating snapshots over time (per platform and time control)
- [ ] Rating history chart (combined Lichess + Chess.com)
- [ ] Stats dashboard
  - [ ] W/D/L overall, as white, as black
  - [ ] Performance by opening
  - [ ] Performance by time control
  - [ ] Results vs. opponent rating difference
  - [ ] Most frequent opponents
  - [ ] Blunder rate / accuracy trends (from auto analysis)
- [ ] Cache API responses (DB or Redis) to avoid repeat requests

## 8. Quality, testing & release
- [ ] Unit tests: pairing algorithms, tiebreaks, PGN parsing, move classification
- [ ] API tests with FastAPI test client (auth, permissions, data isolation between users)
- [ ] Integration tests for Lichess / Chess.com clients (mocked with `respx`)
- [ ] Error handling: unknown username, network failures, API downtime, engine crash
- [ ] Auto-generated API docs (FastAPI `/docs`) reviewed and kept tidy
- [ ] Security: rate-limit login, CSRF protection for cookie auth, secure secret key handling
- [ ] Responsive UI (desktop + mobile/tablet for players at the board)
- [ ] README: quick start (Docker), configuration reference, LAN access, reverse proxy + HTTPS guide
- [ ] Release: versioned Docker image, upgrade path via Alembic migrations

---

## Suggested order
1. FastAPI skeleton, DB, Alembic, Docker (0)
2. Auth, users & roles (1, 2) — needed for everything multi-user
3. PGN import + analysis board + server-side Stockfish with job queue (4)
4. Lichess + Chess.com fetching → feeds the analysis board (5, 6)
5. Background sync, rating & stats tracking (7)
6. Tournament management with live updates (3)
7. Hardening, tests, docs, release (8)
