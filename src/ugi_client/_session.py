"""The library for asyncio: `start`, `connect`, `Session` and `Search`."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import TYPE_CHECKING, TypeVar

from . import _checks
from ._connection import Call, Connection, Progress
from ._links import Link, ProcessLink, StreamLink

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping
    from types import TracebackType
    from typing import Self

    from .types import (
        ClientInfo,
        Clock,
        InitializeParams,
        InitializeResult,
        LegalMovesResult,
        PingResult,
        PonderHitParams,
        PonderHitResult,
        Position,
        ProgressParams,
        Rules,
        SearchParams,
        SearchResult,
        SetOptionsResult,
        StopResult,
    )

T = TypeVar("T")

_VERSIONS = ["0.1"]


def start(
    program: str | os.PathLike[str],
    *args: str | os.PathLike[str],
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    stderr: Callable[[str], object] | None = None,
    client: ClientInfo | None = None,
    timeout: float | None = None,
) -> asyncio.Task[Session]:
    """Start an engine and greet it.

    `async with await start("./engine", "--quiet") as session:` ends it again.

    The arguments reach the engine as they are; no shell sees them. `stderr` is called with what
    the engine writes to its standard error, piece by piece; without it, that is thrown away.
    `client` says who asks. If the engine has not answered within `timeout` seconds, it is ended.

    On Windows this needs asyncio's default event loop, the proactor.

    Raises `OSError` if the program cannot be started, `EngineError` if it speaks no version of
    the protocol that this library knows, `CallTimeoutError` or `SessionError`.
    """
    params = _introduction(client)
    _checks.time_limit(timeout)
    command = [os.fspath(part) for part in (program, *args)]
    directory = None if cwd is None else os.fspath(cwd)

    async def opening() -> Session:
        link = await ProcessLink.start(command, cwd=directory, env=env, stderr=stderr)
        return await _greet(link, params, timeout)

    return asyncio.create_task(opening())


def connect(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    client: ClientInfo | None = None,
    timeout: float | None = None,
) -> asyncio.Task[Session]:
    """Greet an engine at the other end of streams that are open already. See `start`."""
    params = _introduction(client)
    _checks.time_limit(timeout)
    return _greet(StreamLink(reader, writer), params, timeout)


def _introduction(client: ClientInfo | None) -> InitializeParams:
    if client is None:
        client = {"name": "ugi-client for Python"}
    return _checks.initialize_params({"versions": _VERSIONS, "client": client})


def _greet(link: Link, params: InitializeParams, timeout: float | None) -> asyncio.Task[Session]:
    connection = Connection(link)
    try:
        call = connection.request("initialize", lambda: params, _read_info, timeout=timeout)
    except ValueError:
        connection.close()
        raise

    async def opening() -> Session:
        return Session(connection, await call.result)

    def opened(task: asyncio.Task[Session]) -> None:
        if task.cancelled() or task.exception() is not None:
            connection.close()

    task = asyncio.create_task(opening())
    task.add_done_callback(opened)
    return task


def _read_info(value: object) -> InitializeResult:
    info = _checks.initialize_result(value)
    if info["version"] not in _VERSIONS:
        raise ValueError(f"version {info['version']!r} was not offered")
    return info


class Session:
    """A running engine. Made by `start` and `connect`.

    Every method puts its message in line at once, in the order of the calls, and returns
    something to wait for; nothing has to be awaited for the message to go out. The answers may
    come in another order. Each call takes a `timeout` in seconds. A session belongs to its event
    loop; for threads there is `ugi_client.sync`.

    What a call raises: `ValueError`, at once, if the params do not fit the protocol. When it is
    awaited: `EngineError` if the engine refuses, `CallTimeoutError`, `MessageTooLongError`, and
    `SessionError` once the session is over.
    """

    info: InitializeResult
    """What the engine said of itself: its name, rules, limits, features and options."""

    def __init__(self, connection: Connection, info: InitializeResult) -> None:
        self._connection = connection
        self._loop = asyncio.get_running_loop()
        self.info = info

    def ping(self, *, timeout: float | None = None) -> asyncio.Future[PingResult]:
        """Ask for a sign of life."""
        return self._connection.request("ping", None, _checks.ping_result, timeout=timeout).result

    def set_options(
        self, options: Mapping[str, bool | float | str], *, timeout: float | None = None
    ) -> asyncio.Future[SetOptionsResult]:
        """Set options of the engine: all of them or, if it refuses one, none."""
        return self._connection.request(
            "setOptions",
            lambda: _checks.set_options_params({"options": dict(options)}),
            _checks.set_options_result,
            timeout=timeout,
        ).result

    def legal_moves(
        self, rules: Rules, position: Position, *, timeout: float | None = None
    ) -> asyncio.Future[LegalMovesResult]:
        """Ask for the legal moves, who is to move, and whether the game is over."""
        return self._connection.request(
            "legalMoves",
            lambda: _checks.legal_moves_params({"rules": rules, "position": position}),
            _checks.legal_moves_result,
            timeout=timeout,
        ).result

    def search(self, params: SearchParams, *, timeout: float | None = None) -> Search:
        """Let the engine look for a move. When `timeout` passes, the search is stopped."""
        progress = Progress()
        call = self._connection.request(
            "search",
            lambda: _checks.search_params(params),
            _checks.search_result,
            timeout=timeout,
            progress=progress,
        )
        return Search(self, self._connection, call, progress)

    def close(self) -> asyncio.Future[int | None]:
        """End the session and the engine. May be called twice.

        What was called before is still sent, but open calls fail at once. The engine gets two
        seconds to end by itself, then it is killed. Its end can be waited for, but need not be.
        The result is its exit code, `-9` if a signal 9 from elsewhere has ended it, and `None` if
        this library had to kill it or did not start it.
        """
        return self._connection.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    def __del__(self) -> None:
        # A forgotten session leaves no engine behind. If the loop is closed, its end was also
        # that of the engine.
        with suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._connection.close)


class Search:
    """A search. Made by `Session.search`.

    `async with session.search(params) as search:` stops it if it still runs when the block is
    left, be it by `break`, `return` or an error. Without a block it goes on, also when nobody
    looks at it any more, and the engine answers the next one with `busy`.

    A task that is cancelled while it waits for the result or for progress stops the search too.
    In both cases the engine is told to discard what it has found.
    """

    def __init__(
        self, session: Session, connection: Connection, call: Call[SearchResult], progress: Progress
    ) -> None:
        self._session = session  # it must not go away while there is a search
        self._connection = connection
        self._call = call
        self._progress = progress

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # There is no need to wait: the next search goes out behind this, and finds the engine free.
        self._connection.give_up(self._call)

    async def result(self) -> SearchResult:
        """Wait for the move to play."""
        await self._or_give_up(asyncio.wait({self._call.result}))
        return self._call.result.result()

    @property
    def progress(self) -> AsyncIterator[ProgressParams]:
        """What the engine reports while it searches, for `async for`. It ends with the search.

        If the program is slow, old reports are left out, but never the newest. Why a search has
        failed is said by `result`, not here.
        """
        return _ProgressIterator(self)

    def stop(
        self, discard: bool | None = None, *, timeout: float | None = None
    ) -> asyncio.Future[StopResult]:
        """Let the engine end the search now. `result` then gives the best move so far.

        With `discard` there is no move, and `result` raises the `EngineError` `cancelled`. To stop
        a search that is over does no harm.
        """
        return self._connection.stop(self._call, discard=discard, timeout=timeout).result

    def ponder_hit(
        self, clock: Clock | None = None, *, timeout: float | None = None
    ) -> asyncio.Future[PonderHitResult]:
        """Tell a search with `ponder` that the expected move was played.

        `clock` is needed if the search has a limit of that kind.
        """
        params: PonderHitParams = {"search": self._call.id}
        if clock is not None:
            params["clock"] = clock
        return self._connection.request(
            "ponderHit",
            lambda: _checks.ponder_hit_params(params),
            _checks.ponder_hit_result,
            timeout=timeout,
        ).result

    async def _next_progress(self) -> ProgressParams | None:
        return await self._or_give_up(self._progress.next())

    async def _or_give_up(self, event: Awaitable[T]) -> T:
        try:
            return await event
        except asyncio.CancelledError:
            self._connection.give_up(self._call)
            raise


class _ProgressIterator(AsyncIterator["ProgressParams"]):
    def __init__(self, search: Search) -> None:
        self._search = search

    async def __anext__(self) -> ProgressParams:
        progress = await self._search._next_progress()  # noqa: SLF001 - a part of Search
        if progress is None:
            raise StopAsyncIteration
        return progress
