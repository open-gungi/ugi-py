"""One session on the wire: requests go out, answers and progress come back to their owners.

The program never sees a connection. It has a `Session`, which holds the connection and closes it
when it goes away. The connection in turn does not know the session, or else the event loop, which
keeps the connection alive, would keep the session too.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from collections import deque
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Any, Generic, Literal, NoReturn, TypeVar

from . import _checks
from .errors import CallTimeoutError, EngineError, MessageTooLongError, SessionError

if TYPE_CHECKING:
    from collections.abc import Callable

    from ._links import Link
    from .types import ProgressParams, StopParams, StopResult

T = TypeVar("T")

MAX_BYTES = 1 << 20

# How much progress waits for a program that does not take it.
MAX_WAITING = 256
MAX_WAITING_BYTES = 16 << 20

# Seconds that the engine gets to end after `quit`, before it is killed.
CLOSING_TIME = 2.0

_QUOTED_BYTES = 200

# Python reads half of a surrogate pair without a word, and stumbles over it when it is printed.
# In a line that is UTF-8 it can only stand as an escape. It is what is left when the whole pairs
# are taken out, and the backslashes that stand for themselves.
_WHOLE = re.compile(r"\\\\|\\u[dD][89abAB]..\\u[dD][c-fC-F]..")
_HALF = re.compile(r"\\u[dD][89a-fA-F]")


class Progress:
    """The progress of a search that the program has not taken yet. The oldest gives way.

    It waits as the lines that were read, which are taken apart again when their turn comes: as
    objects they can need more than twenty times the memory, and most are never looked at.
    """

    def __init__(self) -> None:
        self._waiting: deque[bytes] = deque()
        self._bytes = 0
        self._news = asyncio.Event()
        self._over = False

    def add(self, line: bytes) -> None:
        if self._over:
            return
        self._waiting.append(line)
        self._bytes += len(line)
        while len(self._waiting) > MAX_WAITING or self._bytes > MAX_WAITING_BYTES:
            self._take()
        self._news.set()

    def _take(self) -> bytes:
        line = self._waiting.popleft()
        self._bytes -= len(line)
        return line

    def end(self) -> None:
        self._over = True
        self._news.set()

    async def next(self) -> ProgressParams | None:
        """Wait for the next one. `None` if the search is over and all have been taken."""
        while not self._waiting:
            if self._over:
                return None
            self._news.clear()
            await self._news.wait()
        progress: ProgressParams = json.loads(self._take())["params"]
        return progress


class Call(Generic[T]):
    """A request and what comes back for it: a result or an error, and before it the progress."""

    def __init__(self, id_: int, read: Callable[[object], T], progress: Progress | None) -> None:
        self.id = id_
        self.read = read
        self.progress = progress
        self.result: asyncio.Future[T] = asyncio.get_running_loop().create_future()
        self.time_limit: asyncio.TimerHandle | None = None

    def succeed(self, result: T) -> None:
        if not self.result.done():
            self.result.set_result(result)
        self._end()

    def fail(self, error: Exception) -> None:
        if not self.result.done():
            self.result.set_exception(error)
            if isinstance(error, SessionError) or (
                isinstance(error, EngineError) and error.kind == "cancelled"
            ):
                # The program asked for it or will learn of it from its next call: asyncio need
                # not complain if nobody looks at this result.
                self.result.exception()
        self._end()

    def _end(self) -> None:
        if self.time_limit is not None:
            self.time_limit.cancel()
        if self.progress is not None:
            self.progress.end()


class Connection:
    """A session, from the first message to the end of the engine."""

    def __init__(self, link: Link) -> None:
        self._link = link
        self._loop = asyncio.get_running_loop()
        self._ids = itertools.count(1)
        # The requests without an answer, also those for which nobody waits any more.
        self._calls: dict[int, Call[Any]] = {}
        self._unread = bytearray()
        self._greeted = False
        self._over: Callable[[], SessionError] | None = None
        self._life = self._loop.create_task(self._live())

    # What goes out.

    def request(
        self,
        method: str,
        params: Callable[[], object] | None,
        read: Callable[[object], T],
        *,
        timeout: float | None = None,
        progress: Progress | None = None,
    ) -> Call[T]:
        """Put a request in line.

        `params` makes and checks its params, and is only asked while the session is open: after
        that, its end is all there is to say. `read` checks the result and gives it its type.
        """
        call = Call(next(self._ids), read, progress)
        if self._over is not None:
            call.fail(self._over())
            return call
        _checks.time_limit(timeout)
        message = {"jsonrpc": "2.0", "id": call.id, "method": method}
        if params is not None:
            message["params"] = params()
        _checks.sendable(message, method)
        line = _encode(message)
        if len(line) > MAX_BYTES:
            call.fail(MessageTooLongError(f"{method}: {len(line)} bytes, at most {MAX_BYTES} go"))
        else:
            self._calls[call.id] = call
            if timeout is not None:
                call.time_limit = self._loop.call_later(timeout, self._expire, call, method)
            self._link.write(line + b"\n")
        return call

    def stop(
        self, search: Call[Any], *, discard: bool | None, timeout: float | None = None
    ) -> Call[StopResult]:
        params: StopParams = {"search": search.id}
        if discard is not None:
            params["discard"] = discard
        return self.request(
            "stop", lambda: _checks.stop_params(params), _checks.stop_result, timeout=timeout
        )

    def give_up(self, search: Call[Any]) -> None:
        """Stop a search in which nobody is interested any more."""
        if not search.result.done():
            self.stop(search, discard=True)

    def _expire(self, call: Call[Any], method: str) -> None:
        call.fail(CallTimeoutError(f"the time limit of {method} has passed"))
        if call.progress is not None:
            self.stop(call, discard=True)

    def close(self) -> asyncio.Future[int | None]:
        """End the session. The future is done when the engine is gone, and has its exit code."""
        if self._over is None:
            self._end("closed", "the session has been closed")
            self._dismiss()
        gone: asyncio.Future[int | None] = self._loop.create_future()

        def tell(life: asyncio.Task[int | None]) -> None:
            if not gone.done():
                killed = life.cancelled() or life.exception() is not None
                gone.set_result(None if killed else life.result())

        self._life.add_done_callback(tell)
        return gone

    def _dismiss(self) -> None:
        """Send the engine away, and see to it that it goes."""
        if self._greeted:  # before that, nothing but `initialize` may be sent
            self._link.write(_encode({"jsonrpc": "2.0", "method": "quit"}) + b"\n")
        self._part()

    def _part(self) -> None:
        self._link.end_input()
        self._loop.call_later(CLOSING_TIME, self._cut_off)

    def _cut_off(self) -> None:
        self._life.cancel()

    # What comes in.

    async def _live(self) -> int | None:
        """Read until the engine is gone, and give its exit code.

        If this task is cancelled, the engine is killed.
        """
        exit_code = None
        try:
            with suppress(OSError):  # a stream may end so as well
                while data := await self._link.read():
                    if self._over is None:
                        self._receive(data)
            self._part()
            exit_code = await self._link.exit_code()
        finally:
            how = "" if exit_code is None else f" with exit code {exit_code}"
            self._end("ended", f"the engine has ended{how}", exit_code)
            await self._link.kill()
        return exit_code

    def _receive(self, data: bytes) -> None:
        # The lines are taken apart here because the readers of asyncio have a limit of their own,
        # and because it counts characters that are no part of the message.
        *ends, rest = data.split(b"\n")
        for end in ends:
            line = (self._unread + end).removesuffix(b"\r")
            self._unread.clear()
            self._read_line(line)
        self._unread += rest
        if len(self._unread) > MAX_BYTES + len(b"\r"):
            self._break("a message of more than 1 MiB", self._unread)

    def _read_line(self, line: bytearray) -> None:
        if not line or self._over is not None:
            return
        if len(line) > MAX_BYTES:
            self._break("a message of more than 1 MiB", line)
            return
        try:
            self._read_message(_decode(line), line)
        except (ValueError, RecursionError) as error:
            self._break(str(error), line)

    def _read_message(self, message: object, line: bytearray) -> None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise ValueError("this is no message")
        if "id" in message:
            self._read_answer(message)
        elif message.get("method") == "progress":
            progress = _checks.progress_params(message.get("params"))
            search = self._call(progress["search"])
            if search.progress is None:
                raise ValueError("progress of something that is no search")
            search.progress.add(bytes(line))
        elif not isinstance(message.get("method"), str):
            raise ValueError("neither an answer nor a notification")

    def _read_answer(self, message: dict[str, object]) -> None:
        call = self._call(message["id"])
        self._greeted = True
        if ("result" in message) == ("error" in message):
            raise ValueError("an answer has either a result or an error")
        if "error" in message:
            error = EngineError(_checks.error(message["error"]))
            del self._calls[call.id]
            call.fail(error)
        else:
            result = call.read(message["result"])
            del self._calls[call.id]
            call.succeed(result)

    def _call(self, id_: object) -> Call[Any]:
        # To a dict, 1, 1.0 and True are the same.
        call = self._calls.get(id_) if type(id_) is int else None
        if call is None:
            raise ValueError(f"there is no open request {id_!r}")
        return call

    # The end.

    def _break(self, why: str, line: bytearray) -> None:
        start = line[:_QUOTED_BYTES].decode(errors="replace")
        self._end("broken", f"the engine broke the protocol: {why}. It sent {start!r}")
        self._dismiss()

    def _end(
        self, reason: Literal["broken", "ended", "closed"], message: str, code: int | None = None
    ) -> None:
        if self._over is not None:
            return
        self._over = partial(SessionError, reason, message, code)
        for call in self._calls.values():
            call.fail(self._over())
        self._calls.clear()


def _encode(message: object) -> bytes:
    text = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode()


def _decode(line: bytearray) -> object:
    text = line.decode()
    message: object = json.loads(text, parse_constant=_refuse_constant)
    if _HALF.search(_WHOLE.sub("", text)):
        raise ValueError("half of a surrogate pair")
    return message


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is no JSON")
