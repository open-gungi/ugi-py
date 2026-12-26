"""The params, results and errors of UGI, as they stand in its messages.

Generated from spec/ugi.types.schema.json by tools/generate_types.py. Do not edit.
"""

from __future__ import annotations

from typing import Literal, NotRequired, TypeAlias, TypedDict


class ClientInfo(TypedDict):
    name: str
    version: NotRequired[str]


Color: TypeAlias = Literal["white", "black"]


class Drafting(TypedDict):
    white: bool
    black: bool


class EngineInfo(TypedDict):
    name: str
    version: NotRequired[str]
    author: NotRequired[str]
    url: NotRequired[str]


Format: TypeAlias = Literal["intro", "beginner", "intermediate", "advanced"]


Hand: TypeAlias = dict[str, int]


class Hands(TypedDict):
    white: Hand
    black: Hand


Id: TypeAlias = str | int


class InitializeParams(TypedDict):
    versions: list[str]
    client: ClientInfo


Move: TypeAlias = str
"""Section 6.4."""


class Option(TypedDict):
    """Section 8."""

    name: str
    description: NotRequired[str]
    type: str
    """boolean, integer, number, string, choice"""
    default: bool | int | float | str
    min: NotRequired[int | float]
    max: NotRequired[int | float]
    choices: NotRequired[list[str]]


class PingParams(TypedDict):
    pass


class PingResult(TypedDict):
    pass


class PlayerClock(TypedDict):
    remainingMs: int
    incrementMs: NotRequired[int]
    byoyomiMs: NotRequired[int]


class PonderHitResult(TypedDict):
    pass


class RulesetSettings(TypedDict):
    """Section 5.2. A missing setting has its value of ligungi-0.26."""

    draftDone: NotRequired[Literal["own-turn", "with-placement"]]
    draftEnd: NotRequired[Literal["second-player-done", "both-done", "all-placed"]]
    firstMove: NotRequired[Literal["first-player", "second-player", "first-done", "last-done"]]
    betrayal: NotRequired[Literal["all", "any", "any-if-all"]]
    exposeMarshal: NotRequired[bool]
    plyLimit: NotRequired[int | None]


WdlItem: TypeAlias = float


class Score(TypedDict):
    """Section 7."""

    wdl: NotRequired[list[WdlItem]]
    cp: NotRequired[int]
    mate: NotRequired[int]


class SetOptionsParams(TypedDict):
    options: dict[str, bool | int | float | str]


class SetOptionsResult(TypedDict):
    pass


class Start(TypedDict):
    """Section 6.2."""

    board: str
    hands: Hands
    turn: Color
    drafting: NotRequired[Drafting]
    firstPlayer: NotRequired[Color]
    ply: NotRequired[int]


class Stats(TypedDict):
    nodes: NotRequired[int]
    depth: NotRequired[int]
    timeMs: NotRequired[int]


class Status(TypedDict):
    """Section 5.4. `winner` and `reason` are there if `over` is true; `winner` is null for a draw."""

    over: bool
    winner: NotRequired[Color | None]
    reason: NotRequired[
        Literal[
            "marshal-captured",
            "ply-limit",
            "mate",
            "stalemate",
            "repetition",
            "insufficient-material",
        ]
    ]


class StopParams(TypedDict):
    search: Id
    discard: NotRequired[bool]


class StopResult(TypedDict):
    stopped: bool


class SupportedRules(TypedDict):
    format: str
    ruleset: str


class Clock(TypedDict):
    white: PlayerClock
    black: PlayerClock


ErrorData = TypedDict(
    "ErrorData",
    {
        "kind": Literal[
            "parseError",
            "invalidRequest",
            "unknownMethod",
            "invalidParams",
            "engineFailure",
            "notInitialized",
            "unsupportedVersion",
            "unsupportedRules",
            "invalidPosition",
            "illegalMove",
            "gameOver",
            "busy",
            "cancelled",
            "unsupportedFeature",
            "invalidOption",
        ],
        "field": NotRequired[str],
        "setting": NotRequired[str],
        "index": NotRequired[int],
        "move": NotRequired[str],
        "in": NotRequired[str],
        "status": NotRequired[Status],
        "feature": NotRequired[str],
        "option": NotRequired[str],
    },
)


class InitializeResult(TypedDict):
    version: str
    engine: EngineInfo
    rules: list[SupportedRules]
    customRules: NotRequired[bool]
    limits: list[str]
    """timeMs, nodes, depth, clock"""
    features: list[str]
    """ponder, lines, only, seed"""
    options: list[Option]


class LegalMovesResult(TypedDict):
    moves: list[Move]
    turn: NotRequired[Color]
    status: Status


class Limits(TypedDict):
    """Section 4.5."""

    timeMs: NotRequired[int]
    nodes: NotRequired[int]
    depth: NotRequired[int]
    clock: NotRequired[Clock]
    infinite: NotRequired[bool]


class Line(TypedDict):
    moves: list[Move]
    score: NotRequired[Score]


class PonderHitParams(TypedDict):
    search: Id
    clock: NotRequired[Clock]


class Position(TypedDict):
    """Section 6."""

    start: NotRequired[Start]
    moves: list[str]
    """Moves of section 6.4. Text that is none is no error of the message: the engine answers illegalMove."""


class ProgressParams(TypedDict):
    search: Id
    lines: NotRequired[list[Line]]
    stats: NotRequired[Stats]


class Rules(TypedDict):
    """Section 5."""

    format: Format
    ruleset: str | RulesetSettings


class SearchParams(TypedDict):
    rules: Rules
    position: Position
    limits: Limits
    game: NotRequired[str]
    progress: NotRequired[bool]
    lines: NotRequired[int]
    only: NotRequired[list[str]]
    seed: NotRequired[int]
    ponder: NotRequired[bool]


class SearchResult(TypedDict):
    move: Move
    lines: NotRequired[list[Line]]
    stats: NotRequired[Stats]


class Error(TypedDict):
    """Section 9."""

    code: int
    message: str
    data: ErrorData


class LegalMovesParams(TypedDict):
    rules: Rules
    position: Position
