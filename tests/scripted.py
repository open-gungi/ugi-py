"""Plays the conversations of `spec/client/scenarios.json` against the library.

The library talks to one end of a pair of sockets, and the script holds the other. A `Program`
makes the calls, once with asyncio and once with the blocking library.
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, cast

from jsonschema import Draft202012Validator

import ugi_client
from support import load
from ugi_client import CallTimeoutError, EngineError, MessageTooLongError, SessionError, sync

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from ugi_client.types import ProgressParams

    Predicate = Callable[[], bool]

PATIENCE = 5.0
PATIENCE_AFTER_MANY = 30.0
A_WHILE = 0.05

_SCHEMA = load("ugi.schema.json")
CLIENT_MESSAGE = Draft202012Validator({**_SCHEMA, "anyOf": [{"$ref": "#/$defs/ClientMessage"}]})


class Engine:
    """The other end of the library's streams."""

    def __init__(self, end: socket.socket) -> None:
        self._end = end
        self.arrived: list[dict[str, Any]] = []
        self.taken = 0
        self.input_closed = False
        self.reads = True

    async def open(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(sock=self._end, limit=1 << 22)
        self._listening = asyncio.create_task(self._listen())

    async def _listen(self) -> None:
        try:
            while line := await self._reader.readline():
                message = json.loads(line)
                CLIENT_MESSAGE.validate(message)
                self.arrived.append(message)
        except ConnectionError:
            pass
        self.input_closed = True

    async def write(self, data: bytes, pieces: int | None = None) -> None:
        for start in range(0, len(data), pieces or len(data)):
            self._writer.write(data[start : start + (pieces or len(data))])
            await asyncio.sleep(0)

    def read_on(self, reads: bool) -> None:
        self.reads = reads
        transport = cast("asyncio.Transport", self._writer.transport)
        if reads:
            transport.resume_reading()
        else:
            transport.pause_reading()

    def end_output(self) -> None:
        self._writer.write_eof()

    async def close(self) -> None:
        if self._listening.done():
            self._listening.result()  # a message that is none fails the test
        self._listening.cancel()
        self._writer.close()


class Program(ABC):
    """A program that uses the library."""

    def __init__(self) -> None:
        self.progress: dict[str, list[ProgressParams]] = {}

    @abstractmethod
    async def call(
        self, method: str, name: str, args: dict[str, Any], limit: float | None
    ) -> Awaitable[Any]:
        """Make a call, and give back its result as something to wait for."""

    @abstractmethod
    async def finish(self) -> None:
        """Close the session if there is one."""


class AsyncProgram(Program):
    """Uses `ugi_client`. A call has put its message in line as soon as it returns."""

    def __init__(self, end: socket.socket, _: Engine) -> None:
        super().__init__()
        self._end = end
        self._session: ugi_client.Session | None = None
        self._searches: dict[str, ugi_client.Search] = {}
        self._takers: list[asyncio.Task[None]] = []

    async def call(
        self, method: str, name: str, args: dict[str, Any], limit: float | None
    ) -> Awaitable[Any]:
        if method == "open":
            return self._open(limit)
        assert self._session is not None
        match method:
            case "ping":
                return self._session.ping(timeout=limit)
            case "setOptions":
                return self._session.set_options(args["options"], timeout=limit)
            case "legalMoves":
                return self._session.legal_moves(args["rules"], args["position"], timeout=limit)
            case "search":
                search = self._session.search(args, timeout=limit)  # type: ignore[arg-type]
                self._searches[name] = search
                self._takers.append(asyncio.create_task(self._take(search, name)))
                return search.result()
            case "stop":
                return self._searches[args["of"]].stop(args.get("discard"), timeout=limit)
            case "ponderHit":
                return self._searches[args["of"]].ponder_hit(args.get("clock"), timeout=limit)
            case "close":
                return self._session.close()
        raise AssertionError(method)

    async def _open(self, limit: float | None) -> object:
        reader, writer = await asyncio.open_connection(sock=self._end)
        self._session = await ugi_client.connect(reader, writer, timeout=limit)
        return self._session.info

    async def _take(self, search: ugi_client.Search, name: str) -> None:
        taken = self.progress.setdefault(name, [])
        async for progress in search.progress:
            taken.append(progress)

    async def finish(self) -> None:
        if self._session is not None:
            await self._session.close()
        await asyncio.gather(*self._takers)


class SyncProgram(Program):
    """Uses `ugi_client.sync`, with a thread for each call that blocks."""

    def __init__(self, end: socket.socket, engine: Engine) -> None:
        super().__init__()
        self._end = end
        self._engine = engine
        self._threads = ThreadPoolExecutor(32)
        self._session: sync.Session | None = None
        self._searches: dict[str, sync.Search] = {}

    async def call(
        self, method: str, name: str, args: dict[str, Any], limit: float | None
    ) -> Awaitable[Any]:
        before = len(self._engine.arrived)
        call = self._begin(method, name, args, limit)
        if not self._engine.reads:  # then no message can be there
            return call
        # The threads may begin in any order. A call has begun if its message is there or it failed.
        await until(lambda: len(self._engine.arrived) > before or call.done(), method)
        return call

    def _begin(
        self, method: str, name: str, args: dict[str, Any], limit: float | None
    ) -> asyncio.Future[Any]:
        if method == "open":
            return self._in_thread(lambda: self._open(limit))
        session = self._session
        assert session is not None
        match method:
            case "ping":
                return self._in_thread(lambda: session.ping(timeout=limit))
            case "setOptions":
                return self._in_thread(lambda: session.set_options(args["options"], timeout=limit))
            case "legalMoves":
                return self._in_thread(
                    lambda: session.legal_moves(args["rules"], args["position"], timeout=limit)
                )
            case "search":
                search = session.search(args, timeout=limit)  # type: ignore[arg-type]
                self._searches[name] = search
                self._in_thread(lambda: self._take(search, name))
                return self._in_thread(search.result)
            case "stop":
                search = self._searches[args["of"]]
                return self._in_thread(lambda: search.stop(args.get("discard"), timeout=limit))
            case "ponderHit":
                search = self._searches[args["of"]]
                return self._in_thread(lambda: search.ponder_hit(args.get("clock"), timeout=limit))
            case "close":
                return self._in_thread(session.close)
        raise AssertionError(method)

    def _in_thread(self, call: Callable[[], object]) -> asyncio.Future[Any]:
        return asyncio.get_running_loop().run_in_executor(self._threads, call)

    def _open(self, limit: float | None) -> object:
        async def opening() -> ugi_client.Session:
            reader, writer = await asyncio.open_connection(sock=self._end)
            return await ugi_client.connect(reader, writer, timeout=limit)

        self._session = sync._open(opening)
        return self._session.info

    def _take(self, search: sync.Search, name: str) -> None:
        taken = self.progress.setdefault(name, [])
        taken.extend(search.progress)

    async def finish(self) -> None:
        if self._session is not None:
            await self._in_thread(self._session.close)
        self._threads.shutdown()


async def until(happened: Predicate, what: str, patience: float = PATIENCE) -> None:
    """Wait for something to happen."""
    end = asyncio.get_running_loop().time() + patience
    while not happened():
        assert asyncio.get_running_loop().time() < end, f"waited in vain for {what}"
        await asyncio.sleep(0.001)


class Script:
    """The steps of a scenario, one method for each kind."""

    def __init__(self, program: type[AsyncProgram | SyncProgram], setups: dict[str, Any]) -> None:
        library_end, engine_end = socket.socketpair()
        self._engine = Engine(engine_end)
        self._program = program(library_end, self._engine)
        self._setups = setups
        self._ids: dict[str, Any] = {}
        self._calls: dict[str, asyncio.Future[Any]] = {}
        self._patience = PATIENCE

    async def play(self, steps: list[dict[str, Any]]) -> None:
        await self._engine.open()
        try:
            await self._steps(steps)
        finally:
            await self._engine.close()
            await self._program.finish()
            # Now every call ends, also those that the scenario did not wait for.
            await asyncio.wait_for(asyncio.wait(self._calls.values()), PATIENCE)
            for call in self._calls.values():
                call.exception()

    async def _steps(self, steps: list[dict[str, Any]]) -> None:
        for step in steps:
            kind = next(iter(step))
            await getattr(self, f"_{kind}")(step)

    async def _setup(self, step: dict[str, Any]) -> None:
        await self._steps(self._setups[step["setup"]])

    async def _call(self, step: dict[str, Any]) -> None:
        limit = step["timeoutMs"] / 1000 if "timeoutMs" in step else None
        args = self._filled(step.get("args", {}))
        try:
            call = await self._program.call(step["call"], step["as"], args, limit)
        except ValueError as error:  # a mistake of the program is told at once
            call = asyncio.get_running_loop().create_future()
            call.set_exception(error)
        self._calls[step["as"]] = asyncio.ensure_future(call)

    # What the engine reads and writes.

    async def _read(self, step: dict[str, Any]) -> None:
        engine = self._engine
        await until(lambda: len(engine.arrived) > engine.taken, str(step["read"]), self._patience)
        message = engine.arrived[engine.taken]
        engine.taken += 1
        assert message["method"] == step["read"]["method"]
        assert fits(message.get("params", {}), self._filled(step["read"].get("params", {})))
        if "as" in step:
            assert message["id"] not in self._ids.values()
            self._ids[step["as"]] = message["id"]

    async def _write(self, step: dict[str, Any]) -> None:
        line = self._line(step["write"]) + step.get("end", "\n").encode()
        await self._engine.write(line, step.get("pieces"))

    async def _writeAll(self, step: dict[str, Any]) -> None:  # noqa: N802 - the name of the step
        await self._engine.write(b"".join(self._line(m) + b"\n" for m in step["writeAll"]))

    async def _writeText(self, step: dict[str, Any]) -> None:  # noqa: N802
        await self._engine.write(self._filled(step["writeText"]).encode())

    async def _writeHex(self, step: dict[str, Any]) -> None:  # noqa: N802
        await self._engine.write(bytes.fromhex(step["writeHex"]))

    async def _writeLong(self, step: dict[str, Any]) -> None:  # noqa: N802
        empty = self._line(progress("$s", {"x-pad": ""}))
        padding = b"a" * (step["writeLong"] - len(empty))
        await self._engine.write(empty.replace(b'"x-pad":""', b'"x-pad":"%s"' % padding) + b"\n")

    async def _writeMany(self, step: dict[str, Any]) -> None:  # noqa: N802
        self._patience = PATIENCE_AFTER_MANY
        numbers = range(1, step["writeMany"] + 1)
        lines = [self._line(progress(f"${step['of']}", {"stats": {"nodes": n}})) for n in numbers]
        await self._engine.write(b"\n".join(lines) + b"\n")

    async def _engineStopsReading(self, _: dict[str, Any]) -> None:  # noqa: N802
        self._engine.read_on(False)

    async def _engineReadsOn(self, _: dict[str, Any]) -> None:  # noqa: N802
        self._engine.read_on(True)

    async def _engineEnds(self, _: dict[str, Any]) -> None:  # noqa: N802
        self._engine.end_output()

    async def _inputClosed(self, _: dict[str, Any]) -> None:  # noqa: N802
        await until(lambda: self._engine.input_closed, "the end of the input")

    async def _silent(self, _: dict[str, Any]) -> None:
        await asyncio.sleep(A_WHILE)
        assert self._engine.arrived[self._engine.taken :] == []

    # How the calls end.

    async def _result(self, step: dict[str, Any]) -> None:
        result = await self._ended(step["result"])
        assert fits(result or {}, step["is"], others=True)

    async def _error(self, step: dict[str, Any]) -> None:
        error = await self._failed(step["error"])
        assert isinstance(error, EngineError)
        data = {name: value for name, value in error.data.items() if name != "kind"}
        found = {"kind": error.kind, "code": error.code, "message": error.message}
        assert fits({**found, **({"data": data} if data else {})}, step["is"])

    async def _fails(self, step: dict[str, Any]) -> None:
        assert reason(await self._failed(step["fails"])) == step["why"]

    async def _progress(self, step: dict[str, Any]) -> None:
        def nodes() -> list[int]:
            taken = self._program.progress.get(step["progress"], [])
            return [each["stats"]["nodes"] for each in taken if "stats" in each]

        if "nodes" in step:
            await until(lambda: nodes() == step["nodes"], f"{step}", self._patience)
        else:
            await until(lambda: nodes()[-1:] == [step["last"]], f"{step}", self._patience)
            assert nodes() == sorted(set(nodes()))

    async def _open(self, step: dict[str, Any]) -> None:
        await asyncio.sleep(A_WHILE)
        assert not self._calls[step["open"]].done()

    async def _ended(self, name: str) -> Any:
        return await asyncio.wait_for(asyncio.shield(self._calls[name]), self._patience)

    async def _failed(self, name: str) -> BaseException | None:
        await asyncio.wait({self._calls[name]}, timeout=self._patience)
        assert self._calls[name].done(), f"{name} has not ended"
        return self._calls[name].exception()

    # The values in the steps.

    def _line(self, message: object) -> bytes:
        text = json.dumps(self._filled(message), ensure_ascii=False, separators=(",", ":"))
        return re.sub(r'"\$number ([^"]*)"', r"\1", text).encode()

    def _filled(self, value: Any) -> Any:
        match value:
            case {"$repeat": [text, times]}:
                return text * times
            case {"$number": text}:
                return f"$number {text}"  # see `_line`
            case dict():
                return {name: self._filled(each) for name, each in value.items()}
            case list():
                return [self._filled(each) for each in value]
            case str() if value.startswith("$~"):
                return other_type(self._ids[value[2:]])
            case str() if value.startswith("$"):
                return self._ids[value[1:]]
        return value


def progress(search: str, rest: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "method": "progress", "params": {"search": search, **rest}}


def other_type(id_: str | int) -> str | int:
    if isinstance(id_, int):
        return str(id_)
    return int(id_) if id_.isdecimal() else f"{id_} "


def reason(error: BaseException | None) -> str:
    match error:
        case SessionError():
            return error.reason
        case CallTimeoutError():
            return "timeout"
        case MessageTooLongError():
            return "tooLong"
        case ValueError():
            return "invalid"
    raise AssertionError(f"another kind of end: {error!r}")


def fits(value: object, wanted: object, *, others: bool = False) -> bool:
    """Compare JSON, where 1, 1.0 and true differ. With `others`, more fields may be there."""
    if wanted == "*":
        return True
    if isinstance(wanted, dict) and isinstance(value, dict):
        names = wanted.keys() <= value.keys() if others else wanted.keys() == value.keys()
        return names and all(fits(value[name], wanted[name], others=others) for name in wanted)
    if isinstance(wanted, list) and isinstance(value, list):
        return len(wanted) == len(value) and all(
            fits(each, other, others=others) for each, other in zip(value, wanted, strict=True)
        )
    return type(value) is type(wanted) and value == wanted
