"""Game analysis: read a PGN into what the analysis board needs.

python-chess parses and validates the game; the browser only draws positions, so the page
needs no chess library of its own. Only the main line is used for now (no variations).
"""

import io
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import chess
import chess.pgn
import chess.svg

MAX_PGN_BYTES = 1_000_000

# Public domain: Paul Morphy vs. Duke Karl of Brunswick & Count Isouard, Paris 1858
EXAMPLE_PGN = """[Event "Paris Opera"]
[Site "Paris FRA"]
[Date "1858.??.??"]
[White "Paul Morphy"]
[Black "Duke Karl / Count Isouard"]
[Result "1-0"]
[ECO "C41"]
[Opening "Philidor Defense"]

1. e4 e5 2. Nf3 d6 3. d4 Bg4 4. dxe5 Bxf3 5. Qxf3 dxe5 6. Bc4 Nf6 7. Qb3 Qe7
8. Nc3 c6 9. Bg5 b5 10. Nxb5 cxb5 11. Bxb5+ Nbd7 12. O-O-O Rd8 13. Rxd7 Rxd7
14. Rd1 Qe6 15. Bxd7+ Nxd7 16. Qb8+ Nxb8 17. Rd8# 1-0
"""


class PgnError(ValueError):
    """The PGN could not be read (empty, not a game, or an illegal move)."""


@dataclass
class Ply:
    """One half-move and the position after it."""

    ply: int  # 1 = White's first move
    move_number: int  # 1, 1, 2, 2, ...
    color: str  # "w" or "b" (who made the move)
    san: str  # e.g. "Nf3", "O-O-O", "Rd8#"
    uci: str  # e.g. "g1f3" — the from/to squares, for highlighting
    fen: str  # position after the move
    check: str | None = None  # square of the king in check after the move, e.g. "e8"
    comment: str = ""


@dataclass
class Player:
    name: str
    rating: str = ""
    title: str = ""


@dataclass
class GameData:
    white: Player
    black: Player
    result: str  # "1-0", "0-1", "1/2-1/2" or "*"
    event: str = ""
    site: str = ""
    date: str = ""
    round: str = ""
    opening: str = ""
    start_fen: str = chess.STARTING_FEN
    start_check: str | None = None
    plies: list[Ply] = field(default_factory=list)
    termination: str = ""  # "Checkmate", "Stalemate", ... when the final position says so
    games_in_file: int = 1

    def to_json(self) -> dict:
        return asdict(self)

    def move_rows(self) -> list[dict]:
        """Moves grouped per move number for the move list:
        [{"number": 1, "white": Ply | None, "black": Ply | None, "comments": [Ply, ...]}]
        A game starting with Black to move has no white move in its first row.
        """
        rows: list[dict] = []
        for p in self.plies:
            last = rows[-1] if rows else None
            if p.color == "b" and last and last["number"] == p.move_number and not last["black"]:
                last["black"] = p
            else:
                rows.append({"number": p.move_number, "white": None, "black": None, "comments": []})
                rows[-1]["white" if p.color == "w" else "black"] = p
            if p.comment:
                rows[-1]["comments"].append(p)
        return rows


def _header(game: chess.pgn.Game, key: str) -> str:
    value = game.headers.get(key, "").strip()
    return "" if value in ("?", "????.??.??", "-") else value


def _clean_date(value: str) -> str:
    """'1858.??.??' -> '1858', '2026.11.24' -> '2026-11-24'."""
    parts = [p for p in value.split(".") if p and "?" not in p]
    return "-".join(parts)


def parse_pgn(text: str) -> GameData:
    """The first game in a PGN text. Raises PgnError with a readable message."""
    if not text or not text.strip():
        raise PgnError("Paste a game in PGN format, or choose a .pgn file.")
    if len(text.encode("utf-8", "replace")) > MAX_PGN_BYTES:
        raise PgnError("That file is too large (max 1 MB).")

    stream = io.StringIO(text)
    game = chess.pgn.read_game(stream)
    if game is None:
        raise PgnError("No game found in that text.")
    if game.errors:
        raise PgnError(f"The game could not be read: {game.errors[0]}")
    moves = list(game.mainline())
    if not moves and not game.headers.get("FEN"):
        raise PgnError("No moves found — is this a PGN game?")

    games_in_file = 1
    while chess.pgn.skip_game(stream):
        games_in_file += 1

    board = game.board()
    data = GameData(
        white=Player(_header(game, "White") or "White", _header(game, "WhiteElo"),
                     _header(game, "WhiteTitle")),
        black=Player(_header(game, "Black") or "Black", _header(game, "BlackElo"),
                     _header(game, "BlackTitle")),
        result=game.headers.get("Result", "*"),
        event=_header(game, "Event"),
        site=_header(game, "Site"),
        date=_clean_date(_header(game, "Date")),
        round=_header(game, "Round"),
        opening=_header(game, "Opening"),
        start_fen=board.fen(),
        start_check=chess.square_name(board.king(board.turn)) if board.is_check() else None,
        games_in_file=games_in_file,
    )
    for node in moves:
        color = "w" if board.turn == chess.WHITE else "b"
        move_number = board.fullmove_number
        san = board.san(node.move)
        board.push(node.move)
        data.plies.append(
            Ply(
                ply=len(data.plies) + 1,
                move_number=move_number,
                color=color,
                san=san,
                uci=node.move.uci(),
                fen=board.fen(),
                check=chess.square_name(board.king(board.turn)) if board.is_check() else None,
                comment=node.comment.strip(),
            )
        )
    if board.is_checkmate():
        data.termination = "Checkmate"
    elif board.is_stalemate():
        data.termination = "Stalemate"
    elif board.is_insufficient_material():
        data.termination = "Insufficient material"
    return data


def _board_from_fen(fen: str) -> chess.Board:
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise PgnError("That position is not valid.") from exc
    if not board.is_valid():
        raise PgnError("That position is not valid.")
    return board


def legal_destinations(fen: str) -> dict[str, list[str]]:
    """Where each piece can move: {"e2": ["e3", "e4"], "g1": ["f3", "h3"], ...}.

    Promotions appear once per target square (the board then asks which piece).
    """
    board = _board_from_fen(fen)
    dests: dict[str, list[str]] = {}
    for move in board.legal_moves:
        targets = dests.setdefault(chess.square_name(move.from_square), [])
        to = chess.square_name(move.to_square)
        if to not in targets:
            targets.append(to)
    return dests


def play_move(fen: str, uci: str) -> dict:
    """Play one move (UCI, e.g. "e2e4" or "e7e8q") from a position.

    Returns the same fields as a Ply (without the ply counter) plus `game_over`.
    Raises PgnError if the move is illegal.
    """
    board = _board_from_fen(fen)
    try:
        move = chess.Move.from_uci(uci)
    except ValueError as exc:
        raise PgnError("That isn't a move.") from exc
    if move not in board.legal_moves:
        raise PgnError("That move isn't legal in this position.")
    color = "w" if board.turn == chess.WHITE else "b"
    move_number = board.fullmove_number
    san = board.san(move)
    board.push(move)
    game_over = ""
    if board.is_checkmate():
        game_over = "Checkmate"
    elif board.is_stalemate():
        game_over = "Stalemate"
    elif board.is_insufficient_material():
        game_over = "Insufficient material"
    return {
        "move_number": move_number,
        "color": color,
        "san": san,
        "uci": move.uci(),
        "fen": board.fen(),
        "check": chess.square_name(board.king(board.turn)) if board.is_check() else None,
        "comment": "",
        "game_over": game_over,
    }


def empty_game() -> GameData:
    """The start position with no moves — what the analysis board shows before a game is loaded."""
    return GameData(white=Player("White"), black=Player("Black"), result="*")


@lru_cache(maxsize=1)
def piece_svgs() -> dict[str, str]:
    """SVG for each piece ("K", "q", ...), from python-chess (the classic cburnett set)."""
    return {s: chess.svg.piece(chess.Piece.from_symbol(s)) for s in "KQRBNPkqrbnp"}
