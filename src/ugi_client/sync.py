"""The same library for programs without asyncio, such as scripts and notebooks.

A session here runs one of `ugi_client` in an event loop of its own, in a thread of its own. Its
methods have the same names and arguments, and block until the answer is there. They may be called
from several threads.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import weakref
from typing import TYPE_CHECKING, TypeVar

from . import _session

if TYPE_CHECKING:
    import os
    from collections.abc import Awaitable, Callable, Iterator, Mapping
    from types import TracebackType
    from typing import Self

    from .types import (
        ClientInfo,
        Clock,
        InitializeResult,
        LegalMovesResult,
        PingResult,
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

# Seconds that Python waits at its end for the thread: more than an engine gets after `quit`.
_JOIN_TIME = 5.0


def _new_loop() -> asyncio.AbstractEventLoop:
    # On Windows a program may have asked for a loop by default that cannot start programs.
    loop: asyncio.AbstractEventLoop
    if sys.platform == "win32":
        loop = asyncio.ProactorEventLoop()
    else:
        loop = asyncio.new_event_loop()
    return loop


def _join(thread: threading.Thread) -> None:
    if thread is not threading.current_thread():
        thread.join(_JOIN_TIME)


class _LoopThread:
    """A thread that runs an event loop until it is told to stop and nothing runs in it."""

    def __init__(self) -> None:
        self._runner = asyncio.Runner(loop_factory=_new_loop)
        self._loop = self._runner.get_loop()
        self._stopped = asyncio.Event()
        # A daemon, because at its end Python waits for all others before it runs any clean-up.
        self._thread = threading.Thread(target=self._run, name="ugi-client", daemon=True)
        self._thread.start()
        # So Python waits for it all the same, but later, when it has been told to stop.
        weakref.finalize(self, _join, self._thread)

    def _run(self) -> None:
        with self._runner:
            self._runner.run(self._serve())

    async def _serve(self) -> None:
        await self._stopped.wait()
        # An engine still gets its time to end. Nobody else waits for that.
        rest = asyncio.all_tasks() - {asyncio.current_task()}
        if rest:
            await asyncio.wait(rest)

    def run(self, call: Callable[[], Awaitable[T]]) -> T:
        """Make a call in the loop, and wait for what comes of it."""
        if threading.current_thread() is self._thread:
            raise RuntimeError("the session's own thread cannot wait for the session")

        async def calling() -> T:
            return await call()

        future = asyncio.run_coroutine_threadsafe(calling(), self._loop)
        try:
            return future.result()
        finally:
            future.cancel()  # if the wait was interrupted, the call is given up

    def stop(self, session: _session.Session | None = None) -> None:
        """Close the session, and end the thread when the engine is gone. This does not wait."""
        if session is not None:
            self._loop.call_soon_threadsafe(session.close)
        self._loop.call_soon_threadsafe(self._stopped.set)


def start(
    program: str | os.PathLike[str],
    *args: str | os.PathLike[str],
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    stderr: Callable[[str], object] | None = None,
    client: ClientInfo | None = None,
    timeout: float | None = None,
) -> Session:
    """Start an engine and greet it. See `ugi_client.start`.

    `with start("./engine", "--quiet") as session:` ends it again. `stderr` is called in the
    session's own thread, and must not call the session.

    If this fails after the engine was started, as by `timeout`, the engine still gets two seconds
    to end by itself. That is not waited for here, but at the end of the program.
    """
    return _open(
        lambda: _session.start(
            program, *args, cwd=cwd, env=env, stderr=stderr, client=client, timeout=timeout
        )
    )


def _open(opening: Callable[[], Awaitable[_session.Session]]) -> Session:
    thread = _LoopThread()
    try:
        session = thread.run(opening)
    except BaseException:
        thread.stop()
        raise
    return Session(thread, session)


class Session:
    """A running engine. Made by `start`.

    The methods are those of `ugi_client.Session` and raise the same errors, but they block.
    """

    def __init__(self, thread: _LoopThread, session: _session.Session) -> None:
        self._thread = thread
        self._session = session
        # When this object goes away, or Python ends. Until then the thread stays, so that what
        # is called after the end of the session fails as it should.
        weakref.finalize(self, thread.stop, session)

    @property
    def info(self) -> InitializeResult:
        """What the engine said of itself: its name, rules, limits, features and options."""
        return self._session.info

    def ping(self, *, timeout: float | None = None) -> PingResult:
        """Ask for a sign of life."""
        return self._thread.run(lambda: self._session.ping(timeout=timeout))

    def set_options(
        self, options: Mapping[str, bool | float | str], *, timeout: float | None = None
    ) -> SetOptionsResult:
        """Set options of the engine: all of them or, if it refuses one, none."""
        return self._thread.run(lambda: self._session.set_options(options, timeout=timeout))

    def legal_moves(
        self, rules: Rules, position: Position, *, timeout: float | None = None
    ) -> LegalMovesResult:
        """Ask for the legal moves, who is to move, and whether the game is over."""
        return self._thread.run(lambda: self._session.legal_moves(rules, position, timeout=timeout))

    def search(self, params: SearchParams, *, timeout: float | None = None) -> Search:
        """Let the engine look for a move. This does not wait for it."""

        async def searching() -> _session.Search:
            return self._session.search(params, timeout=timeout)

        return Search(self, self._thread, self._thread.run(searching))

    def close(self) -> int | None:
        """End the session and wait for the end of the engine. May be called twice.

        The result is the exit code, `-9` if a signal 9 from elsewhere has ended the engine, and
        `None` if this library had to kill it.
        """
        return self._thread.run(self._session.close)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class Search:
    """A search. Made by `Session.search`.

    `with session.search(params) as search:` stops it if it still runs when the block is left, be
    it by `break`, `return` or an error. Without a block it goes on, also when nobody looks at it
    any more, and the engine answers the next one with `busy`.

    If the wait for the result or for progress is interrupted, as by Ctrl+C, that stops the search
    too. In both cases the engine is told to discard what it has found.
    """

    def __init__(self, session: Session, thread: _LoopThread, search: _session.Search) -> None:
        self._session = session  # it must not go away while there is a search
        self._thread = thread
        self._search = search

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._thread.run(lambda: self._search.__aexit__(kind, error, traceback))

    def result(self) -> SearchResult:
        """Wait for the move to play."""
        return self._thread.run(self._search.result)

    @property
    def progress(self) -> Iterator[ProgressParams]:
        """What the engine reports while it searches, for `for`. It ends with the search.

        If the program is slow, old reports are left out, but never the newest. Why a search has
        failed is said by `result`, not here.
        """
        reports = self._search.progress
        while True:
            try:
                yield self._thread.run(lambda: anext(reports))
            except StopAsyncIteration:
                return

    def stop(self, discard: bool | None = None, *, timeout: float | None = None) -> StopResult:
        """Let the engine end the search now. `result` then gives the best move so far.

        With `discard` there is no move, and `result` raises the `EngineError` `cancelled`. To stop
        a search that is over does no harm.
        """
        return self._thread.run(lambda: self._search.stop(discard, timeout=timeout))

    def ponder_hit(
        self, clock: Clock | None = None, *, timeout: float | None = None
    ) -> PonderHitResult:
        """Tell a search with `ponder` that the expected move was played.

        `clock` is needed if the search has a limit of that kind.
        """
        return self._thread.run(lambda: self._search.ponder_hit(clock, timeout=timeout))
