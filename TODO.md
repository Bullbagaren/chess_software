# Chess Software – TODO

Three pillars: **Tournament management**, **Game analysis**, and **Lichess / Chess.com integration** (auto-fetch games + rating/stat tracking).

**Architecture:** a FastAPI (Python) backend that can be **self-hosted** on a home/club server and used by **multiple users over the local network** (or the internet behind a reverse proxy, see section 9).

`[x]` = done · `[ ]` = not done · *partly:* = started, the note says what is missing

---

## 0. Project setup & stack
- [x] Python 3.12+ project with `pyproject.toml`, virtualenv
- [x] **FastAPI** + **Uvicorn** as the app server
- [x] `pydantic-settings` for config (`.env`)
- [x] **SQLAlchemy 2.0** ORM + **Alembic** migrations (run automatically when the container starts)
- [x] Database: **SQLite** default, **PostgreSQL** option (`DATABASE_URL`, compose profile `postgres`)
- [x] **python-chess** for move validation, PGN/FEN parsing and the UCI engine interface
- [x] **httpx** (async) for calls to Lichess / Chess.com / SSF / FIDE
- [x] Frontend: server-rendered **Jinja2** + plain JavaScript (no build step)
- [x] Board UI: own board (drag or click to move, promotion, resizable, flip)
- [x] Linting/formatting (ruff), type checking (mypy), **pytest** test setup
- [ ] Project layout: `app/api/`, `app/models/`, `app/services/`, `app/integrations/` — *partly:* `app/schemas/`, `app/engine/`, `app/tasks/` not needed so far
- [ ] Data model — *partly:* User, TournamentPlayer, Tournament, TournamentTable, Round, Game, Engine exist; LinkedAccount, RatingSnapshot, AnalysisJob are empty placeholders

## 1. Multi-user, auth & self-hosting
- [x] User registration & login (argon2 password hashing)
- [x] Auth: signed session cookies; login required for everything except public pages
- [x] Roles & permissions: **admin**, **arbiter**, **functionary** (scans results), **player**
- [x] First-run setup: create initial admin account (`/register` only while there are no users)
- [x] Admin user management: create users, set roles, reset passwords (user picks their own at next login), remove users
- [ ] Open registration vs. invite-only setting — *partly:* accounts are made by admins only
- [ ] Data isolation per user — *partly:* not needed yet (no personal game library)
- [x] Bind to `0.0.0.0`, configurable port, so other devices on the LAN can connect
- [x] **Dockerfile** + **docker-compose.yml** (app + optional Postgres) for one-command self-hosting
- [x] bbpPairings (FIDE Dutch Swiss) built into the Docker image
- [ ] Stockfish bundled in the image — *partly:* admins upload engines (e.g. Stockfish) on the Engines page
- [x] Persistent volume for database, engines and the session key
- [x] HTTPS on the LAN with Caddy (own certificate authority, for the phone camera scanner)
- [x] Health check endpoint (`/health`) + Docker HEALTHCHECK
- [ ] Structured logging
- [x] Backup/restore scripts (`scripts/backup.py`, `scripts/restore.py`)
- [x] Session key: random per server, kept in `data/secret_key` (never the public default)

## 2. Players & profiles
- [x] Tournament players with name, rating, club/team — no user account needed (guests)
- [x] Tournament player linked to a user account (matched by username when added)
- [x] Link Lichess and/or Chess.com accounts (username or profile link; looked up on the platform when saved)
- [x] FIDE/SSF ID on the account (FIDE ID or SSF member ID)
- [ ] User settings (default platform, engine depth) — *partly:* light/dark theme toggle; engine settings remembered in the browser

## 3. Tournament creation & management
- [x] Create / modify / remove tournaments (UI; no JSON API)
- [x] Settings: name, dates, location, time control, number of rounds
- [x] Formats
  - [x] Round robin (incl. double round robin, FIDE Berger tables)
  - [x] Swiss system (FIDE Dutch via bbpPairings; byes left exactly as FIDE's program gives them)
  - [x] Schackfyran (Monrad within tables, team standings, table layout)
  - [ ] Knockout / bracket (`app/services/pairing/knockout.py` is empty)
- [x] Add / withdraw / reinstate players
- [ ] Import player list (CSV upload)
- [x] Seeding by rating
- [x] Automatic pairing per round (colour balance, no rematches)
- [x] Byes (count as a win), withdrawals, late entries
- [ ] Forfeits (result codes +/−, not counted as played games)
- [x] Arbiter corrections after pairing: swap colours (FIDE 7.3, 10-move rule) and change players who sat at the wrong board (search by name; latest round only)
- [x] Result entry by arbiter, with unsaved-change warnings
- [x] Results scanned from QR codes on printed slips by phone camera (functionaries, arbiters, admins)
- [ ] Players report their own results (arbiter confirms)
- [x] Standings with tiebreaks: Buchholz (Swiss), Sonneborn-Berger (round robin), Monrad positions (Schackfyran)
- [ ] More tiebreaks: direct encounter, number of wins, FIDE tie-break codes
- [ ] Crosstable view
- [x] Live updates: new results show up without reloading (polling)
- [ ] Attach PGN to each tournament game
- [x] Print view of pairings with result slips (QR codes)
- [ ] Export standings as PDF, all games as one PGN
- [x] Public read-only tournament page (no login needed)
- [ ] Public page on/off per tournament
- [x] **FIDE rating report** (TRF26) for finished tournaments, with FIDE data filled in from SSF / linked accounts

## 4. Game analysis
- [x] Import games: paste PGN or upload a .pgn file
- [x] Interactive board: step through moves, flip board, keyboard navigation
- [x] Move list one move per row (White, Black), comments; own lines played on the board
- [ ] NAGs (!, ?, !?, …) shown in the move list
- [x] **Server-side Stockfish** via `python-chess`
  - [x] Live analysis streamed to the browser (Server-Sent Events): eval, best lines, multi-PV, eval bar
  - [x] Configurable time limit and number of lines (Threads/Hash fixed at modest defaults)
  - [x] Limit on engines running at once (`ENGINE_MAX_CONCURRENT`)
- [ ] Full-game auto analysis as a **background job**
  - [ ] Job queue + job status / progress
- [ ] Move classification (best / good / inaccuracy / mistake / blunder)
- [ ] Evaluation graph; click to jump to a move
- [ ] Accuracy / average centipawn loss per player
- [ ] Opening detection (ECO code + name) — *partly:* shown when the PGN has an Opening header
- [ ] Save annotated PGN with own variations
- [ ] Personal game library: search/filter by opponent, opening, result, date, colour, platform
- [ ] Export analysed game (annotated PGN, FEN, board image)
- [ ] (Optional) Client-side Stockfish WASM fallback to reduce server load

## 5. Lichess integration (`app/integrations/lichess.py`)
- [x] Profile lookup when linking an account (exists / closed, correct capitals)
- [x] Rating history — `GET /api/user/{username}/rating-history`
- [x] Fallback when the history is hidden: current ratings + recent activity
- [ ] Most recent game as PGN — `GET /api/games/user/{username}?max=1`
- [ ] Last N games / games since a date
- [ ] NDJSON streaming
- [x] Rate limits / errors: shown as "couldn't be reached", other platforms still shown
- [ ] (Optional) Lichess OAuth for private data / studies

## 6. Chess.com integration (`app/integrations/chesscom.py`)
- [x] Profile lookup when linking an account (exists / closed, correct capitals)
- [ ] Stats endpoint (ratings per time control, best, W/L/D)
- [x] Archive list + monthly games → rating history (last 24 months, finished months cached)
- [ ] Most recent game: latest monthly archive → last game → `pgn` field
- [x] Generic `User-Agent`; serial requests
- [x] Empty months / newest month with no games

## 7. Sync & stats tracking
- [ ] "Fetch my latest game" → opens it in the analysis board
- [ ] Scheduled background sync for all users' linked accounts
- [ ] Shared, server-wide request throttling
- [ ] De-duplicate imported games
- [ ] Rating snapshots stored over time (so history builds up where platforms share little)
- [x] Rating history chart on the dashboard: Lichess, Chess.com and ELO (FIDE via SSF's API, FIDE website as fallback), credited to SSF
- [ ] Stats dashboard (`/stats` page)
  - [ ] W/D/L overall, as white, as black
  - [ ] Performance by opening
  - [ ] Performance by time control
  - [ ] Results vs. opponent rating difference
  - [ ] Most frequent opponents
  - [ ] Blunder rate / accuracy trends
- [x] Cache API responses (in memory; finished months kept longer)

## 8. Quality, testing & release
- [x] Unit tests: pairing (Swiss checked in Docker), standings, PGN parsing, TRF output
- [x] API tests (auth, permissions, roles)
- [x] Integration tests for Lichess / Chess.com / SSF clients (faked; tests never call the real sites)
- [x] Error handling: unknown username, network failures, API downtime
- [ ] Error handling: engine crash during analysis
- [x] Security: rate-limit login (see 9)
- [ ] Security: CSRF — *partly:* SameSite=Lax cookies only
- [x] Security: secret key handling (random per server)
- [ ] Responsive UI — *partly:* scanner and public pages work on phones; check the rest
- [ ] README: configuration reference, server guide (see 9)
- [ ] Release: versioned Docker image, changelog
- [ ] LICENSE file

## 9. Hosting on a public server with a domain (`server` branch)
Needed before the app is reachable from the internet; the LAN setup keeps working as it is.

**Infrastructure (outside the repo)**
- [ ] VPS (2 vCPU, 2–4 GB RAM) with Docker
- [ ] Domain: A/AAAA record pointing at the server
- [ ] Firewall: only 22 (SSH), 80 and 443 open
- [ ] Unattended OS security updates

**Must have**
- [x] Caddyfile for a domain: automatic Let's Encrypt certificate on 80/443 (`DOMAIN` in `.env`)
- [x] Compose override (`docker-compose.server.yml`): app port 8000 not published, only Caddy reaches the app
- [x] Uvicorn trusts forwarded headers only from Caddy (fixed address `CADDY_IP` on the compose network, `FORWARDED_ALLOW_IPS`)
- [x] Session cookie marked Secure (HTTPS only): `SECURE_COOKIES=true`, set by the server compose file
- [x] Rate-limit login: failed logins per account + address (5), per account (20), per address (50) in 15 minutes; 429 without checking the password
- [x] First admin: created before the server is reachable (`scripts/create_user.py` via `docker compose run`); `FIRST_RUN_SETUP=false` keeps `/register` closed on the server

**Should have**
- [x] Setting to turn engine uploads off (`ENGINE_UPLOADS=false`, set by the server compose file; engines then added with `scripts/add_engine.py`)
- [x] Security headers in Caddy: HSTS, `X-Content-Type-Options`, `frame-ancestors`, `Referrer-Policy`
- [ ] Daily backups (cron) copied off the server; restore tested
- [ ] Rebuild the image regularly for Python / library security fixes
- [ ] Server setup guide in the README

**Privacy (GDPR) — public pages show player names, often children in Schackfyran**
- [x] Public pages not indexed by search engines (`noindex` header, `robots.txt`)
- [ ] Option to show only first name + last initial on public pages
- [ ] Note for participants/parents that results are published, and who to contact to have a name removed
- [ ] FIDE IDs / ratings not shown publicly beyond what is needed

---

## Suggested order (from here)
1. Server hosting essentials (9, must have) on the `server` branch
2. Knockout pairing, forfeits, crosstable (3)
3. Fetch latest game + background sync + rating snapshots (5, 6, 7)
4. Full-game analysis jobs, eval graph, move classification (4)
5. Stats page (7)
6. Release polish: README, LICENSE, versioned image (8)
