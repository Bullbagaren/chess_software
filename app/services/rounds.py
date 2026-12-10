"""Pairing rounds and recording results."""

import random
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import Game, Round, Tournament, TournamentFormat, TournamentStatus, User
from app.services.pairing import (
    History,
    Pairing,
    PairingError,
    Result,
    round_robin,
    schackfyran,
    swiss,
)
from app.services.permissions import can_manage_tournaments

# Accepted spellings -> stored value. Forms send the ASCII "1/2-1/2" for a draw so a
# wrongly encoded "½" can never break saving.
RESULT_INPUTS = {
    "1-0": Result.WHITE_WIN.value,
    "0-1": Result.BLACK_WIN.value,
    "½-½": Result.DRAW.value,
    "1/2-1/2": Result.DRAW.value,
}


class MissingResults(Exception):
    """Earlier rounds have games without a result. The arbiter may pair anyway."""

    def __init__(self, games: list[Game]):
        super().__init__(f"{len(games)} game(s) without a result")
        self.games = games


def can_arbitrate(user: User | None, tournament: Tournament) -> bool:
    """Admins and arbiters may pair rounds, enter results and modify tournaments.
    (Creating a tournament no longer makes a player its arbiter.)"""
    return can_manage_tournaments(user)


def build_history(tournament: Tournament, *, missing_as_unknown: bool) -> History:
    """The paired rounds as pairing-module input. Missing results become Result.UNKNOWN
    (0 points each, game still counts as played) when `missing_as_unknown` is set."""
    history: History = []
    for rnd in tournament.paired_rounds:
        pairings = []
        for g in rnd.games:
            if g.result:
                result = Result(g.result)
            elif g.is_bye:
                result = None
            else:
                result = Result.UNKNOWN if missing_as_unknown else None
            pairings.append(
                Pairing(white=g.white, black=g.black, board=g.board, table=g.table, result=result)
            )
        history.append(pairings)
    return history


def _without_withdrawn(pairings: list[Pairing]) -> list[Pairing]:
    """Round robin: a game against a withdrawn player becomes a bye for the other player."""
    result: list[Pairing] = []
    byes: list[Pairing] = []
    for p in pairings:
        players = [x for x in (p.white, p.black) if x is not None and x.is_active]
        if len(players) == 2:
            result.append(p)
        elif len(players) == 1:
            byes.append(Pairing(white=players[0], black=None, board=0))
    for board, p in enumerate(result, start=1):
        p.board = board
    return result + byes


def pair_next_round(
    db: Session,
    tournament: Tournament,
    *,
    expected_round: int | None = None,
    ignore_missing_results: bool = False,
    rng: random.Random | None = None,
) -> Round:
    """Pair the next round and save it.

    Raises MissingResults if earlier games have no result (unless ignore_missing_results),
    PairingError if the round can't be paired, swiss.EngineNotFound if the Swiss engine
    is missing.
    """
    rng = rng or random.Random()
    number = tournament.next_round_number

    if expected_round is not None and expected_round != number:
        raise PairingError(f"Round {expected_round} has already been paired.")
    if tournament.status == TournamentStatus.FINISHED:
        raise PairingError("This tournament is finished.")
    if tournament.all_rounds_paired:
        raise PairingError(f"All {tournament.rounds} rounds have already been paired.")

    missing = tournament.missing_results
    if missing and not ignore_missing_results:
        raise MissingResults(missing)

    everyone = list(tournament.players)
    active = [p for p in everyone if p.is_active]  # withdrawn players are never paired
    if len(active) < 2:
        raise PairingError("Fewer than 2 active players left — nothing to pair.")
    history = build_history(tournament, missing_as_unknown=True)
    fmt = TournamentFormat(tournament.format)

    if fmt == TournamentFormat.ROUND_ROBIN:
        # The Berger schedule needs the full field; games against a withdrawn player
        # become byes for the opponent
        pairings = _without_withdrawn(round_robin.pair_round(everyone, number, history))
    elif fmt == TournamentFormat.SWISS:
        if not tournament.rounds:
            raise PairingError("Set the number of rounds before pairing a Swiss tournament.")
        if tournament.initial_colour is None:  # drawn by lot before round 1
            tournament.initial_colour = rng.choice([swiss.WHITE, swiss.BLACK])
        pairings = swiss.pair_round(
            active,
            number,
            history,
            total_rounds=tournament.rounds,
            all_players=everyone,  # withdrawn players keep their pairing numbers
            initial_colour=tournament.initial_colour,
        )
    elif fmt == TournamentFormat.SCHACKFYRAN:
        if not tournament.paired_rounds:
            # The table draw, once, before round 1: onto the arbiter's hall layout if
            # there is one (A has 5 boards, B has 6, ...), else equal tables
            if tournament.table_layout:
                sizing = {"table_layout": tournament.table_layout}
            else:
                sizing = {"boards_per_table": tournament.boards_per_table or len(active)}
            schackfyran.assign_tables(active, rounds=tournament.rounds, rng=rng, **sizing)
        else:
            for p in active:  # late entries not seated yet (normally seated when added)
                if p.table is None:
                    schackfyran.place_late_player(
                        p,
                        everyone,
                        boards_per_table=tournament.boards_per_table,
                        table_boards=tournament.table_boards,
                    )
        pairings = schackfyran.pair_round(active, number, history)
    else:
        raise PairingError(f"Pairing for {fmt.label.lower()} tournaments isn't available yet.")

    rnd = Round(
        number=number,
        paired_with_missing_results=bool(missing),
        games=[
            Game(
                position=i,
                table=p.table,
                board=p.board,
                white_id=p.white.id,
                black_id=p.black.id if p.black else None,
            )
            for i, p in enumerate(pairings)
        ],
    )
    tournament.paired_rounds.append(rnd)
    if tournament.status == TournamentStatus.UPCOMING:
        tournament.status = TournamentStatus.ONGOING
    db.commit()
    return rnd


def sync_finished(tournament: Tournament) -> str | None:
    """Finish the tournament once every result of its last round is in.

    The last round is the declared number of rounds (Tournament.rounds). If a result of that
    round is removed again (an arbiter's correction, or Undo right after a scan), the
    tournament is reopened. Returns "finished", "reopened" or None (no change).
    Doesn't commit.
    """
    if not tournament.rounds or tournament.status == TournamentStatus.UPCOMING:
        return None
    last = next((r for r in tournament.paired_rounds if r.number == tournament.rounds), None)
    complete = last is not None and not last.missing_results
    if complete and tournament.status == TournamentStatus.ONGOING:
        tournament.status = TournamentStatus.FINISHED
        return "finished"
    if not complete and tournament.status == TournamentStatus.FINISHED:
        tournament.status = TournamentStatus.ONGOING
        return "reopened"
    return None


FLIPPED_RESULT = {
    Result.WHITE_WIN.value: Result.BLACK_WIN.value,
    Result.BLACK_WIN.value: Result.WHITE_WIN.value,
    Result.DRAW.value: Result.DRAW.value,
}


def flip_result(result: str | None) -> str | None:
    """The same outcome seen from the other colour: 1-0 ↔ 0-1, a draw stays a draw."""
    return FLIPPED_RESULT.get(result, result) if result else None


def swap_colours(db: Session, game: Game) -> None:
    """The players sat with the wrong colours, and the game can't be restarted (FIDE Laws
    7.3: once 10 moves have been made by both it goes on as it is). Record the colours
    as actually played. A result already entered keeps its winner (1-0 becomes 0-1).

    Later pairings read these colours from the history, as FIDE counts the colours played.
    """
    if game.is_bye or game.black is None:
        raise ValueError("A bye has no colours to swap.")
    game.white, game.black = game.black, game.white
    game.result = flip_result(game.result)
    db.commit()


@dataclass
class PlayerChange:
    games: list[Game]  # every game that changed: the edited one first
    cleared: list[Game]  # games whose result was cleared (it belonged to the wrong pairing)


def seats(rnd: Round) -> dict[int, tuple[Game, str]]:
    """player id -> (game, "white" / "black") in this round."""
    out: dict[int, tuple[Game, str]] = {}
    for g in rnd.games:
        out[g.white_id] = (g, "white")
        if g.black_id is not None:
            out[g.black_id] = (g, "black")
    return out


def change_players(
    db: Session, rnd: Round, game: Game, white_id: int | None, black_id: int | None
) -> PlayerChange:
    """Players sat down against the wrong opponent and played: record the game as played.

    `white_id` / `black_id`: who actually played (None = unchanged). A player taken from
    another game swaps seats with the one they replace, so everyone still has one game.
    Results already entered for the games involved are cleared (they were for the wrong
    pairing). Only the latest round can be changed: later pairings are based on the games
    played. In Swiss the bye stays with the player the FIDE pairing program gave it to.
    """
    tournament = rnd.tournament
    if rnd is not tournament.paired_rounds[-1]:
        raise ValueError(
            f"Round {rnd.number + 1} has already been paired, so round {rnd.number} "
            "can no longer be changed."
        )
    swiss = tournament.format == TournamentFormat.SWISS
    if swiss and game.is_bye:
        raise ValueError("In a Swiss tournament the bye is given by the FIDE pairing and can't be moved.")
    if white_id is not None and white_id == black_id:
        raise ValueError("A player can't play against themselves.")
    touched = [game]
    try:
        for side, wanted in (("white", white_id), ("black", black_id)):
            current = getattr(game, f"{side}_id")
            if wanted is None or current is None or wanted == current:
                continue
            where = seats(rnd)
            if wanted not in where:
                raise ValueError("Choose the player from the list of this round's players.")
            other, other_side = where[wanted]
            if other is game:
                raise ValueError(
                    "These two already play each other. If they have the wrong colours, "
                    "use ⇄ Colours."
                )
            if swiss and other.is_bye:
                raise ValueError(
                    "In a Swiss tournament the bye is given by the FIDE pairing and can't be moved."
                )
            setattr(game, f"{side}_id", wanted)
            setattr(other, f"{other_side}_id", current)
            if other not in touched:
                touched.append(other)
    except ValueError:
        db.rollback()
        raise
    cleared = []
    for g in touched:
        if not g.is_bye and g.result and len(touched) > 1:
            g.result = None
            cleared.append(g)
    db.commit()
    for g in touched:
        db.refresh(g)
    return PlayerChange(games=touched if len(touched) > 1 else [], cleared=cleared)


def save_results(db: Session, rnd: Round, results: dict[int, str]) -> list[int]:
    """Set results for games in a round ({game id: "1-0" / "1/2-1/2" / "0-1" / ""}).

    An empty value clears the result. Nothing is saved if any value is invalid.
    Returns the ids of the games whose result changed.
    """
    new_values: dict[int, str | None] = {}
    for game in rnd.games:
        if game.is_bye or game.id not in results:
            continue
        raw = results[game.id].strip()
        if raw and raw not in RESULT_INPUTS:
            raise ValueError(
                f"Invalid result for {game.white.name} – {game.black.name}. "
                "Use 1-0, ½-½ or 0-1. Nothing was saved."
            )
        new_values[game.id] = RESULT_INPUTS[raw] if raw else None

    changed = []
    for game in rnd.games:
        if game.id in new_values and game.result != new_values[game.id]:
            game.result = new_values[game.id]
            changed.append(game.id)
    if changed:
        sync_finished(rnd.tournament)
    db.commit()
    return changed
