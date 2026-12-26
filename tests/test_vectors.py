"""The values of `spec/client/vectors.json`, and the moves of the conformance cases."""

from __future__ import annotations

import asyncio
import json
import socket
from typing import Any, Self

import pytest

import ugi_client
from support import POSITION, RULES, SEARCH, load, run
from ugi_client import (
    BoardMove,
    Done,
    Drop,
    EngineError,
    ParsedMove,
    SessionError,
    _checks,
    _connection,
    format_board,
    format_move,
    parse_board,
    parse_move,
)

VECTORS = load("client/vectors.json")
INFO = next(each["value"] for each in VECTORS["results"] if each["type"] == "InitializeResult")


def short(value: object) -> str:
    return json.dumps(value)[:60]


@pytest.mark.parametrize("vector", VECTORS["results"], ids=short)
def test_result(vector: dict[str, Any]) -> None:
    """An engine sends the value. It arrives, or the session is broken."""
    test = {
        "InitializeResult": initialize,
        "SearchResult": search,
        "Error": search,
        "Progress": search,
    }.get(vector["type"], request)
    run(lambda: test(vector["type"], vector["value"], ok=vector["ok"]))


class Engine:
    """The other end of the streams of the library."""

    async def __aenter__(self) -> Self:
        self.library_end, engine_end = socket.socketpair()
        self._reader, self._writer = await asyncio.open_connection(sock=engine_end)
        return self

    async def __aexit__(self, *_: object) -> None:
        self._writer.close()

    async def read_id(self) -> object:
        return json.loads(await self._reader.readline())["id"]

    def write(self, **message: object) -> None:
        self._writer.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    async def connect(self, info: object = INFO) -> ugi_client.Session:
        streams = await asyncio.open_connection(sock=self.library_end)
        opening = ugi_client.connect(*streams)
        self.write(id=await self.read_id(), result=info)
        return await opening


async def initialize(_: str, value: Any, *, ok: bool) -> None:
    async with Engine() as engine:
        if ok:
            session = await engine.connect(value)
            assert session.info == value
        else:
            with pytest.raises(SessionError, match="broke the protocol"):
                await engine.connect(value)


async def request(kind: str, value: Any, *, ok: bool) -> None:
    async with Engine() as engine:
        session = await engine.connect()
        call: asyncio.Future[Any]
        if kind == "LegalMovesResult":
            call = session.legal_moves(RULES, POSITION)
        elif kind == "PingResult":
            call = session.ping()
        else:
            assert kind == "StopResult"
            call = session.search(SEARCH).stop()
            await engine.read_id()
        engine.write(id=await engine.read_id(), result=value)
        if ok:
            assert exact(await call) == exact(value)
        else:
            with pytest.raises(SessionError, match="broke the protocol"):
                await call


async def search(kind: str, value: Any, *, ok: bool) -> None:
    async with Engine() as engine:
        session = await engine.connect()
        search = session.search(SEARCH)
        id_ = await engine.read_id()
        if kind == "SearchResult":
            engine.write(id=id_, result=value)
        elif kind == "Error":
            engine.write(id=id_, error=value)
        else:
            value = {"search": id_, **value}
            engine.write(method="progress", params=value)
            engine.write(id=id_, result={"move": "done"})

        if not ok:
            with pytest.raises(SessionError, match="broke the protocol"):
                await search.result()
        elif kind == "SearchResult":
            assert exact(await search.result()) == exact(value)
        elif kind == "Error":
            with pytest.raises(EngineError) as raised:
                await search.result()
            error = raised.value
            assert {"code": error.code, "message": error.message, "data": error.data} == value
            assert error.kind == value["data"]["kind"]
        else:
            assert [exact(each) async for each in search.progress] == [exact(value)]


CHECKS = {
    "SearchParams": _checks.search_params,
    "LegalMovesParams": _checks.legal_moves_params,
    "SetOptionsParams": _checks.set_options_params,
    "PonderHitParams": _checks.ponder_hit_params,
    "StopParams": _checks.stop_params,
}


@pytest.mark.parametrize("vector", VECTORS["params"], ids=short)
def test_params(vector: dict[str, Any]) -> None:
    """The library's types are dicts, so all that is left to do is to accept and write them."""
    params = CHECKS[vector["type"]](vector["value"])
    assert exact(json.loads(_connection._encode(params))) == exact(vector["value"])


def exact(value: object) -> str:
    """JSON as a text, in which 1, 1.0 and true differ."""
    return json.dumps(value, sort_keys=True)


def as_json(move: ParsedMove) -> dict[str, object]:
    match move:
        case Done():
            return {"kind": "done"}
        case Drop(piece, to, betray, done):
            return {"kind": "drop", "piece": piece, "to": to, "betray": [*betray], "done": done}
        case BoardMove(from_, to, action, betray):
            return {
                "kind": "board",
                "from": from_,
                "to": to,
                "action": action,
                "betray": [*betray],
            }


@pytest.mark.parametrize("vector", VECTORS["moves"], ids=lambda vector: ascii(vector["text"]))
def test_move(vector: dict[str, Any]) -> None:
    if vector["move"] is None:
        with pytest.raises(ValueError, match="not a move"):
            parse_move(vector["text"])
    else:
        move = parse_move(vector["text"])
        assert as_json(move) == vector["move"]
        assert format_move(move) == vector["text"]


@pytest.mark.parametrize("vector", VECTORS["boards"], ids=lambda vector: vector["text"])
def test_board(vector: dict[str, Any]) -> None:
    if vector["squares"] is None:
        with pytest.raises(ValueError, match="not a board"):
            parse_board(vector["text"])
    else:
        assert parse_board(vector["text"]) == vector["squares"]
        assert format_board(vector["squares"]) == vector["text"]


def test_moves_of_the_conformance_cases() -> None:
    cases = load("conformance/cases.json")["cases"]
    moves = {
        move for case in cases for move in [*case["position"]["moves"], *case["result"]["moves"]]
    }
    assert len(moves) > 1000
    for text in moves:
        assert format_move(parse_move(text)) == text


@pytest.mark.parametrize(
    "move",
    [
        Drop("Q", "e4"),
        Drop("P", "j1"),
        Drop("T", "e4", betray=(2, 1)),
        BoardMove("e3", "e0"),
        BoardMove("e3", "e4", betray=(1,)),
        BoardMove("e3", "e4", "capture", betray=(1,)),
    ],
)
def test_a_move_that_cannot_be_is_not_written(move: ParsedMove) -> None:
    with pytest.raises(ValueError, match="no such move"):
        format_move(move)


@pytest.mark.parametrize(
    "squares", [{"j1": "P"}, {"e10": "P"}, {"e4": ""}, {"e4": "PPPP"}, {"e4": "X"}]
)
def test_a_board_that_cannot_be_is_not_written(squares: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="no such tower"):
        format_board(squares)
