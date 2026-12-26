"""What messages may hold: the parts of `ugi.schema.json` that a client needs, as a table.

What the text of the protocol asks of numbers and levels, which a schema cannot say, is here too.
A check takes a value and the name of its place, and raises `ValueError` if the value does not fit.
Fields that the table does not know are left alone in what an engine sends, and refused in what the
program sends (`closed`), unless their name begins with `x-`.
"""

from __future__ import annotations

import math
import reprlib
import sys
from collections.abc import Callable, Mapping
from typing import Any, NoReturn, TypeAlias, TypeVar, cast

from .notation import BOARD, MOVE
from .types import (
    Error,
    InitializeParams,
    InitializeResult,
    LegalMovesParams,
    LegalMovesResult,
    PingResult,
    PonderHitParams,
    PonderHitResult,
    ProgressParams,
    SearchParams,
    SearchResult,
    SetOptionsParams,
    SetOptionsResult,
    StopParams,
    StopResult,
)

T = TypeVar("T")
Check: TypeAlias = Callable[[object, str], None]
Fields: TypeAlias = Mapping[str, Check]

MAX_INTEGER = 2**53 - 1
MAX_LEVELS = 100


def refuse(where: str, wanted: str, value: object) -> NoReturn:
    raise ValueError(f"{where}: {wanted} expected, not {reprlib.repr(value)}")


# Single values. In Python a bool is an int, in JSON it is not.


def text(value: object, where: str) -> None:
    if not isinstance(value, str):
        refuse(where, "a text", value)


def some_text(value: object, where: str) -> None:
    if not isinstance(value, str) or not value:
        refuse(where, "a text that is not empty", value)


def one_of(*texts: str) -> Check:
    def check(value: object, where: str) -> None:
        if value not in texts:
            refuse(where, f"one of {', '.join(texts)}", value)

    return check


def move(value: object, where: str) -> None:
    if not isinstance(value, str) or not MOVE.fullmatch(value):
        refuse(where, "a move", value)


def board(value: object, where: str) -> None:
    if not isinstance(value, str) or not BOARD.fullmatch(value):
        refuse(where, "a board", value)


def boolean(value: object, where: str) -> None:
    if not isinstance(value, bool):
        refuse(where, "true or false", value)


def number(value: object, where: str) -> None:
    if not isinstance(value, int | float) or isinstance(value, bool):
        refuse(where, "a number", value)
    if not abs(value) <= sys.float_info.max:
        refuse(where, "a number that a double can hold", value)


def chance(value: object, where: str) -> None:
    if not isinstance(value, int | float) or isinstance(value, bool) or not 0 <= value <= 1:
        refuse(where, "a number from 0 to 1", value)


def whole(value: object, where: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        refuse(where, "an integer", value)


def integer(least: int = -MAX_INTEGER) -> Check:
    def check(value: object, where: str) -> None:
        whole(value, where)
        if not least <= cast("int", value) <= MAX_INTEGER:
            refuse(where, f"an integer from {least} to {MAX_INTEGER}", value)

    return check


def not_zero(value: object, where: str) -> None:
    integer()(value, where)
    if value == 0:
        refuse(where, "an integer other than 0", value)


def ident(value: object, where: str) -> None:
    if not isinstance(value, str):
        integer()(value, where)


def setting(value: object, where: str) -> None:
    if not isinstance(value, bool | int | float | str):
        refuse(where, "a boolean, a number or a text", value)
    if not isinstance(value, bool | str):
        number(value, where)


def option(value: object, where: str) -> None:
    """Check the value of an option that the program sets. Of its type the engine knows more."""
    setting(value, where)
    if isinstance(value, int) and not isinstance(value, bool):
        integer()(value, where)


# Lists and objects.


def list_of(item: Check, *, least: int = 0, most: int | None = None, unique: bool = False) -> Check:
    def check(value: object, where: str) -> None:
        if not isinstance(value, list | tuple):
            refuse(where, "a list", value)
        if len(value) < least or (most is not None and len(value) > most):
            refuse(where, f"a list of {least} {'items' if most else 'or more'}", value)
        for index, each in enumerate(value):
            item(each, f"{where}[{index}]")
        if unique and len(set(value)) < len(value):
            refuse(where, "a list without repetitions", value)

    return check


def table_of(key: Check, item: Check) -> Check:
    def check(value: object, where: str) -> None:
        if not isinstance(value, dict):
            refuse(where, "an object", value)
        for name, each in value.items():
            key(name, where)
            item(each, f"{where}.{name}")

    return check


def record(
    required: Fields,
    optional: Fields | None = None,
    also: Callable[[dict[str, Any], str], None] | None = None,
    *,
    closed: bool = False,
) -> Check:
    """Check the fields of an object, and then what `also` says of them together."""
    known = {**required, **(optional or {})}

    def check(value: object, where: str) -> None:
        if not isinstance(value, dict):
            refuse(where, "an object", value)
        for name in required:
            if name not in value:
                raise ValueError(f"{where}: {name} is missing")
        for name, each in value.items():
            if name in known:
                known[name](each, f"{where}.{name}")
            elif closed and not (isinstance(name, str) and name.startswith("x-")):
                raise ValueError(f"{where}: there is no field {name!r}")
        if also is not None:
            also(value, where)

    return check


# What the program sends.


def sendable(value: object, where: str, levels: int = MAX_LEVELS) -> None:
    """Check what a message may not have in any place, so also where the program adds fields."""
    if isinstance(value, dict | list | tuple):
        if not levels:
            raise ValueError(f"{where}: more than {MAX_LEVELS} levels")
        if isinstance(value, dict):
            for name in value:
                text(name, where)
            value = value.values()
        for each in value:
            sendable(each, where, levels - 1)
    elif isinstance(value, int | float) and not isinstance(value, bool):
        number(value, where)


def time_limit(seconds: float | None) -> None:
    if seconds is not None and math.isnan(seconds):
        raise ValueError("a time limit is a number of seconds, not NaN")


def any_limit(value: dict[str, Any], where: str) -> None:
    given = {"timeMs", "nodes", "depth", "clock", "infinite"} & value.keys()
    if not given:
        raise ValueError(f"{where}: there is none")
    if "infinite" in given and (given != {"infinite"} or not value["infinite"]):
        raise ValueError(f"{where}: infinite is true, and has no other limit beside it")


COLOR = one_of("white", "black")
PLAYER_CLOCK = record(
    {"remainingMs": integer(0)},
    {"incrementMs": integer(0), "byoyomiMs": integer(0)},
    closed=True,
)
CLOCK = record({"white": PLAYER_CLOCK, "black": PLAYER_CLOCK}, closed=True)
LIMITS = record(
    {},
    {
        "timeMs": integer(1),
        "nodes": integer(1),
        "depth": integer(1),
        "clock": CLOCK,
        "infinite": boolean,
    },
    any_limit,
    closed=True,
)


def ply_limit(value: object, where: str) -> None:
    if value is not None:
        integer(1)(value, where)


RULESET_SETTINGS = record(
    {},
    {
        "draftDone": one_of("own-turn", "with-placement"),
        "draftEnd": one_of("second-player-done", "both-done", "all-placed"),
        "firstMove": one_of("first-player", "second-player", "first-done", "last-done"),
        "betrayal": one_of("all", "any", "any-if-all"),
        "exposeMarshal": boolean,
        "plyLimit": ply_limit,
    },
    closed=True,
)


def ruleset(value: object, where: str) -> None:
    if isinstance(value, str):
        some_text(value, where)
    else:
        RULESET_SETTINGS(value, where)


RULES = record(
    {"format": one_of("intro", "beginner", "intermediate", "advanced"), "ruleset": ruleset},
    closed=True,
)
HAND = table_of(one_of(*"MGLJSNRYFPCAKT"), integer(1))
START = record(
    {
        "board": board,
        "hands": record({"white": HAND, "black": HAND}, closed=True),
        "turn": COLOR,
    },
    {
        "drafting": record({"white": boolean, "black": boolean}, closed=True),
        "firstPlayer": COLOR,
        "ply": integer(0),
    },
    closed=True,
)
POSITION = record({"moves": list_of(text)}, {"start": START}, closed=True)


# What the engine sends.


def any_score(value: dict[str, Any], where: str) -> None:
    if not {"wdl", "cp", "mate"} & value.keys():
        raise ValueError(f"{where}: there is none")


SCORE = record(
    {},
    {"wdl": list_of(chance, least=3, most=3), "cp": integer(), "mate": not_zero},
    any_score,
)
LINES = list_of(record({"moves": list_of(move, least=1)}, {"score": SCORE}))
STATS = record({}, {"nodes": integer(0), "depth": integer(0), "timeMs": integer(0)})


def winner(value: object, where: str) -> None:
    if value is not None:
        COLOR(value, where)


GAME_OVER = record(
    {
        "winner": winner,
        "reason": one_of(
            "marshal-captured",
            "ply-limit",
            "mate",
            "stalemate",
            "repetition",
            "insufficient-material",
        ),
    }
)


def end_of_game(value: dict[str, Any], where: str) -> None:
    if value["over"]:
        GAME_OVER(value, where)


STATUS = record({"over": boolean}, also=end_of_game)


def turn_or_end(value: dict[str, Any], where: str) -> None:
    over = value["status"]["over"]
    if over and value["moves"]:
        raise ValueError(f"{where}: the game is over, but there are moves")
    if over == ("turn" in value):
        raise ValueError(f"{where}: turn is there if the game is not over, and only then")


DEFAULTS = {
    "boolean": boolean,
    "integer": integer(),
    "number": number,
    "string": text,
    "choice": text,
}


def fields_of_type(value: dict[str, Any], where: str) -> None:
    DEFAULTS.get(value["type"], setting)(value["default"], f"{where}.default")
    if value["type"] == "integer":
        for name in {"min", "max"} & value.keys():
            integer()(value[name], f"{where}.{name}")
    if value["type"] == "choice" and "choices" not in value:
        raise ValueError(f"{where}: choices is missing")


OPTION = record(
    {"name": some_text, "type": text, "default": setting},
    {
        "description": text,
        "min": number,
        "max": number,
        "choices": list_of(text, least=1),
    },
    fields_of_type,
)


def has_time_limit(value: dict[str, Any], where: str) -> None:
    if "timeMs" not in value["limits"]:
        raise ValueError(f"{where}.limits: timeMs is missing")


# The code of each kind of error, and what its data has besides.
ERRORS = {
    "parseError": (-32700, record({})),
    "invalidRequest": (-32600, record({})),
    "unknownMethod": (-32601, record({})),
    "invalidParams": (-32602, record({"field": text})),
    "engineFailure": (-32603, record({})),
    "notInitialized": (1, record({})),
    "unsupportedVersion": (2, record({})),
    "unsupportedRules": (3, record({}, {"setting": text})),
    "invalidPosition": (4, record({})),
    "illegalMove": (5, record({"index": integer(0), "move": text}, {"in": one_of("only")})),
    "gameOver": (6, record({"status": STATUS})),
    "busy": (7, record({})),
    "cancelled": (8, record({})),
    "unsupportedFeature": (9, record({"feature": text})),
    "invalidOption": (10, record({"option": text})),
}


def error_of_kind(value: dict[str, Any], where: str) -> None:
    code, data = ERRORS[value["data"]["kind"]]
    if value["code"] != code:
        raise ValueError(f"{where}: the code of {value['data']['kind']} is {code}")
    data(value["data"], f"{where}.data")


# The parts of whole messages.


def typed(type_: type[T], check: Check) -> Callable[[object], T]:
    """Make a function that gives a value its type, once the check has passed."""

    def checked(value: object) -> T:
        check(value, type_.__name__)
        return cast("T", value)

    return checked


initialize_params = typed(
    InitializeParams,
    record(
        {
            "versions": list_of(text, least=1),
            "client": record({"name": text}, {"version": text}),
        }
    ),
)
set_options_params = typed(
    SetOptionsParams, record({"options": table_of(text, option)}, closed=True)
)
legal_moves_params = typed(
    LegalMovesParams, record({"rules": RULES, "position": POSITION}, closed=True)
)
search_params = typed(
    SearchParams,
    record(
        {"rules": RULES, "position": POSITION, "limits": LIMITS},
        {
            "game": text,
            "progress": boolean,
            "lines": integer(1),
            "only": list_of(text, least=1),
            "seed": integer(),
            "ponder": boolean,
        },
        closed=True,
    ),
)
stop_params = typed(StopParams, record({"search": ident}, {"discard": boolean}, closed=True))
ponder_hit_params = typed(PonderHitParams, record({"search": ident}, {"clock": CLOCK}, closed=True))

initialize_result = typed(
    InitializeResult,
    record(
        {
            "version": text,
            "engine": record({"name": text}, {"version": text, "author": text, "url": text}),
            "rules": list_of(record({"format": text, "ruleset": text}), least=1),
            "limits": list_of(text, unique=True),
            "features": list_of(text, unique=True),
            "options": list_of(OPTION),
        },
        {"customRules": boolean},
        has_time_limit,
    ),
)
ping_result = typed(PingResult, record({}))
set_options_result = typed(SetOptionsResult, record({}))
legal_moves_result = typed(
    LegalMovesResult,
    record(
        {"moves": list_of(move, unique=True), "status": STATUS},
        {"turn": COLOR},
        turn_or_end,
    ),
)
search_result = typed(SearchResult, record({"move": move}, {"lines": LINES, "stats": STATS}))
stop_result = typed(StopResult, record({"stopped": boolean}))
ponder_hit_result = typed(PonderHitResult, record({}))
progress_params = typed(ProgressParams, record({"search": ident}, {"lines": LINES, "stats": STATS}))
error = typed(
    Error,
    record(
        {"code": whole, "message": text, "data": record({"kind": one_of(*ERRORS)})},
        also=error_of_kind,
    ),
)
