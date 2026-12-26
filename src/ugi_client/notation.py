"""Moves and boards: text to values and back (section 6 of the protocol).

Only the notation is known here, not the rules of the game: `a1i9` is a move.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypeAlias

if TYPE_CHECKING:
    from collections.abc import Mapping

_FILES = "abcdefghi"
_PIECE = "[MGLJSNRYFPCAKTmgljsnryfpcakt]"
_TOWER = rf"(?:{_PIECE}|\({_PIECE}{{2,3}}\))"
_RANK = rf"(?:[1-9]|[1-9]?{_TOWER}(?:[1-9]?{_TOWER})*[1-9]?)"

BOARD = re.compile(rf"{_RANK}(?:/{_RANK}){{8}}")
MOVE = re.compile(
    r"done"
    r"|(?P<piece>[MGLJSNRYFPCAKT])\*(?P<onto>[a-i][1-9])(?:\^(?P<drop_betray>1|2|12))?(?P<done>!)?"
    r"|(?P<from>[a-i][1-9])(?P<to>[a-i][1-9])(?:(?P<capture>x)|(?P<stack>=)(?:\^(?P<betray>1|2|12))?)?"
)
_SQUARE = re.compile(r"[a-i][1-9]")
_FIELD = re.compile(rf"(?P<empty>[1-9])|{_PIECE}|\((?P<tower>{_PIECE}+)\)")

Action: TypeAlias = Literal["move", "stack", "capture"]


@dataclass(frozen=True, slots=True)
class Done:
    """A player says "done" in the draft: `done`."""


@dataclass(frozen=True, slots=True)
class Drop:
    """A piece comes from the hand: `P*e3`.

    `betray` has the tiers of the pieces that change sides, and `done` says whether the player is
    done with the draft (`!`).
    """

    piece: str
    to: str
    betray: tuple[int, ...] = ()
    done: bool = False


@dataclass(frozen=True, slots=True)
class BoardMove:
    """A piece on the board moves: `e3e4`, `e3e4=`, `e3e4x`."""

    from_: str
    to: str
    action: Action = "move"
    betray: tuple[int, ...] = ()


ParsedMove: TypeAlias = Done | Drop | BoardMove


def parse_move(text: str) -> ParsedMove:
    """Read a move. Raises `ValueError` if the text is none."""
    match = MOVE.fullmatch(text)
    if match is None:
        raise ValueError(f"not a move: {text!r}")
    if match["piece"]:
        return Drop(
            match["piece"], match["onto"], _tiers(match["drop_betray"]), bool(match["done"])
        )
    if match["from"]:
        action: Action = "capture" if match["capture"] else "stack" if match["stack"] else "move"
        return BoardMove(match["from"], match["to"], action, _tiers(match["betray"]))
    return Done()


def _tiers(digits: str | None) -> tuple[int, ...]:
    return tuple(int(digit) for digit in digits or "")


def format_move(move: ParsedMove) -> str:
    """Write a move. Raises `ValueError` if there is no such move, as for a square `j1`."""
    match move:
        case Done():
            return "done"
        case Drop(piece, to, betray, done):
            text = f"{piece}*{to}{_betrayal(betray)}{'!' if done else ''}"
        case BoardMove(from_, to, action, betray):
            sign = {"move": "", "stack": "=", "capture": "x"}[action]
            text = f"{from_}{to}{sign}{_betrayal(betray)}"
    if not MOVE.fullmatch(text):
        raise ValueError(f"no such move: {move}")
    return text


def _betrayal(tiers: tuple[int, ...]) -> str:
    return "^" + "".join(map(str, tiers)) if tiers else ""


def parse_board(text: str) -> dict[str, str]:
    """Read a board: the occupied squares, each with its tower from bottom to top.

    `4m4/9/9/9/9/4(NT)4/9/9/4M4` is `{"e9": "m", "e4": "NT", "e1": "M"}`. Raises `ValueError` if
    the text is no board.
    """
    if not BOARD.fullmatch(text):
        raise ValueError(f"not a board: {text!r}")
    squares = {}
    for rank, row in zip(range(9, 0, -1), text.split("/"), strict=True):
        file = 0
        for field in _FIELD.finditer(row):
            if field["empty"]:
                file += int(field["empty"])
            else:
                if file < len(_FILES):
                    squares[f"{_FILES[file]}{rank}"] = field["tower"] or field[0]
                file += 1
        if file != len(_FILES):
            raise ValueError(f"not a board, rank {rank} has {file} squares: {text!r}")
    return squares


def format_board(squares: Mapping[str, str]) -> str:
    """Write a board. Raises `ValueError` for a square or a tower that cannot be."""
    for square, tower in squares.items():
        if not _SQUARE.fullmatch(square) or not re.fullmatch(f"{_PIECE}{{1,3}}", tower):
            raise ValueError(f"no such tower: {tower!r} on {square!r}")
    rows = []
    for rank in range(9, 0, -1):
        fields = []
        for file in _FILES:
            tower = squares.get(f"{file}{rank}", "")
            fields.append(f"({tower})" if len(tower) > 1 else tower or " ")
        rows.append(re.sub(" +", lambda gap: str(len(gap[0])), "".join(fields)))
    return "/".join(rows)
