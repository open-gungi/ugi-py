"""What the shared tests leave to each library, and what is particular to this one."""

from __future__ import annotations

import asyncio
import json
import pickle
import signal
import socket
import sys
import threading
from typing import TYPE_CHECKING, Any, Self

import pytest

import ugi_client
from support import ENDLESS, ENGINE, POSITION, RULES, SEARCH, load, run, wait_until_gone, within
from ugi_client import CallTimeoutError, EngineError, SessionError, sync

if TYPE_CHECKING:
    from collections.abc import Callable

INFO = next(
    vector["value"]
    for vector in load("client/vectors.json")["results"]
    if vector["type"] == "InitializeResult"
)


class Scripted:
    """An engine that answers only what a test tells it to, and a session with it."""

    session: ugi_client.Session

    def __init__(self, *, greet: bool = True) -> None:
        self._greet = greet

    async def __aenter__(self) -> Self:
        library_end, engine_end = socket.socketpair()
        self._reader, self._writer = await asyncio.open_connection(sock=engine_end)
        self.opening = ugi_client.connect(*await asyncio.open_connection(sock=library_end))
        if self._greet:
            self.write(id=(await self.read())["id"], result=INFO)
            self.session = await self.opening
        return self

    async def __aexit__(self, *_: object) -> None:
        self._writer.close()

    async def read(self) -> Any:
        """Read a message. `None` is the end of the input."""
        line = await self._reader.readline()
        return json.loads(line) if line else None

    def write(self, **message: object) -> None:
        self._writer.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    def progress(self, search: object, nodes: int) -> None:
        self.write(method="progress", params={"search": search, "stats": {"nodes": nodes}})


# Cancelling (rule 15).


async def wait_for_result(search: ugi_client.Search) -> None:
    await search.result()


async def wait_for_progress(search: ugi_client.Search) -> None:
    async for _ in search.progress:
        pass


@pytest.mark.parametrize("wait", [wait_for_result, wait_for_progress])
def test_cancelling_a_task_stops_its_search(wait: Callable[[ugi_client.Search], Any]) -> None:
    async def test() -> None:
        async with Scripted() as engine:
            search = engine.session.search(ENDLESS)
            id_ = (await engine.read())["id"]
            engine.progress(id_, 1)
            waiting = asyncio.create_task(wait(search))
            await asyncio.sleep(0.05)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting

            stop = await engine.read()
            assert stop["method"] == "stop"
            assert stop["params"] == {"search": id_, "discard": True}

            # Whoever else waits for the search learns what has become of it.
            cancelled = {"code": 8, "message": "", "data": {"kind": "cancelled"}}
            engine.write(id=id_, error=cancelled)
            engine.write(id=stop["id"], result={"stopped": True})
            with pytest.raises(EngineError, match="cancelled"):
                await search.result()

    run(test)


def test_cancelling_another_call_drops_its_answer() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            waiting = asyncio.create_task(asyncio.wait_for(engine.session.ping(), 0.02))
            first = await engine.read()
            with pytest.raises(TimeoutError):
                await waiting
            second = engine.session.ping()
            engine.write(id=first["id"], result={})
            engine.write(id=(await engine.read())["id"], result={})
            assert await second == {}

    run(test)


def test_cancelling_the_wait_for_a_search_that_is_over_sends_nothing() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            search = engine.session.search(SEARCH)
            engine.write(id=(await engine.read())["id"], result={"move": "done"})
            await search.result()
            waiting = asyncio.create_task(search.result())
            await asyncio.sleep(0)
            waiting.cancel()
            await asyncio.wait({waiting})
            engine.session.ping()
            assert (await engine.read())["method"] == "ping"

    run(test)


@pytest.mark.parametrize("wait", [sync.Search.result, lambda search: list(search.progress)])
@pytest.mark.skipif(sys.platform == "win32", reason="there are no such signals")
def test_ctrl_c_stops_the_search_of_a_blocking_program(
    wait: Callable[[sync.Search], object],
) -> None:
    def interrupt() -> None:
        if sys.platform != "win32":
            signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)

    with sync.start(sys.executable, ENGINE, "good") as session:
        search = session.search(ENDLESS)
        threading.Timer(0.3, interrupt).start()
        with pytest.raises(KeyboardInterrupt):
            wait(search)
        with pytest.raises(EngineError, match="cancelled"):
            search.result()
        assert session.ping() == {}


def test_cancelling_the_start_leaves_no_engine_behind() -> None:
    async def test() -> None:
        async with Scripted(greet=False) as engine:
            assert (await engine.read())["method"] == "initialize"
            engine.opening.cancel()
            assert await engine.read() is None
        async with Scripted(greet=False) as engine:
            engine.opening.cancel()  # before the task has begun
            assert (await engine.read())["method"] == "initialize"
            assert await engine.read() is None

    run(test)


# Progress (rule 6).


@pytest.mark.parametrize(
    ("sent", "least", "most"), [(63, 63, 63), (1000, 64, 1000), (5000, 64, 1000)]
)
def test_progress_that_waits(sent: int, least: int, most: int) -> None:
    async def test() -> None:
        async with Scripted() as engine:
            search = engine.session.search(SEARCH)
            id_ = (await engine.read())["id"]
            for nodes in range(1, sent + 1):
                engine.progress(id_, nodes)
            engine.write(id=id_, result={"move": "done"})
            await search.result()
            taken = [progress["stats"]["nodes"] async for progress in search.progress]
            assert least <= len(taken) <= most
            assert taken == sorted(taken)
            assert taken[-1] == sent

    run(test)


# Params (rule 3).


@pytest.mark.parametrize(
    ("change", "complaint"),
    [
        ({"limits": {"timeMs": 2000.0}}, "SearchParams.limits.timeMs: an integer expected"),
        ({"limits": {"timeMs": True}}, "SearchParams.limits.timeMs: an integer expected"),
        ({"limits": {"time_ms": 1}}, "there is no field 'time_ms'"),
        ({"limits": {}}, "SearchParams.limits: there is none"),
        ({"game": None}, "SearchParams.game: a text expected, not None"),
        ({"x-later": float("nan")}, "not JSON compliant"),
    ],
)
def test_what_does_not_fit_is_not_sent(change: dict[str, Any], complaint: str) -> None:
    async def test() -> None:
        async with Scripted() as engine:
            with pytest.raises(ValueError, match=complaint):
                engine.session.search({**SEARCH, **change})  # type: ignore[typeddict-item]
            engine.session.ping()
            assert (await engine.read())["method"] == "ping"

    run(test)


def test_private_extensions_are_sent() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            engine.session.search({**SEARCH, "x-later": [None]})  # type: ignore[typeddict-unknown-key]
            assert (await engine.read())["params"] == {**SEARCH, "x-later": [None]}

    run(test)


# The end (rules 1, 4, 9 and 12).


def test_nothing_but_initialize_is_sent_before_its_answer() -> None:
    async def test() -> None:
        async with Scripted(greet=False) as engine:
            assert (await engine.read())["method"] == "initialize"
            engine.write(id="nobody", result={})
            with pytest.raises(SessionError):
                await engine.opening
            assert await engine.read() is None

    run(test)


def test_a_broken_engine_is_told_to_quit_and_quoted() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            engine.write(id=99, result={"text": "a" * 10_000})
            call = engine.session.ping()
            with pytest.raises(SessionError) as raised:
                await call
            assert '{"jsonrpc": "2.0", "id": 99' in str(raised.value)
            assert len(str(raised.value)) < 500
            assert (await engine.read())["method"] == "ping"
            assert (await engine.read())["method"] == "quit"
            assert await engine.read() is None

    run(test)


def test_a_forgotten_session_ends() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            del engine.session, engine.opening
            assert (await engine.read())["method"] == "quit"
            assert await engine.read() is None

    run(test)


def test_the_output_of_a_closing_engine_is_still_read() -> None:
    """Or else it could not get to `quit`."""

    async def test() -> None:
        async with Scripted() as engine:
            closing = engine.session.close()
            engine._writer.write(b"no matter what\n" * 500_000)
            await engine._writer.drain()
            assert (await engine.read())["method"] == "quit"
            engine._writer.write_eof()
            await closing

    run(test)


def test_a_program_of_the_engine_does_not_hold_up_the_end() -> None:
    """The engine starts another program, which holds its pipes open, and ends."""
    child = "import time; time.sleep(4)"
    program = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}])"

    async def test() -> None:
        with pytest.raises(SessionError) as raised:
            await ugi_client.start(sys.executable, "-c", program)
        assert (raised.value.reason, raised.value.exit_code) == ("ended", 0)

    run(test, 3.5)


# The rest.


def test_a_time_limit_is_a_timeout_error() -> None:
    async def test() -> None:
        async with Scripted() as engine:
            with pytest.raises(TimeoutError) as raised:
                await engine.session.legal_moves(RULES, POSITION, timeout=0.01)
            assert isinstance(raised.value, CallTimeoutError)

    run(test)


def test_a_faulty_reader_of_standard_error_does_no_harm(caplog: pytest.LogCaptureFixture) -> None:
    def fail(_: str) -> None:
        raise RuntimeError("cannot take it")

    async def test() -> None:
        command = (sys.executable, ENGINE, "noisy")
        async with await ugi_client.start(*command, stderr=fail) as session:
            assert await session.ping() == {}

    run(test)
    assert "cannot take it" in caplog.text
    caplog.clear()


def test_the_blocking_session_cannot_be_called_from_its_own_thread() -> None:
    sessions: list[sync.Session] = []
    errors: list[str] = []

    def call(_: str) -> None:
        try:
            sessions[0].ping()
        except RuntimeError as error:
            errors.append(str(error))

    def test() -> None:
        with sync.start(sys.executable, ENGINE, "noisy", stderr=call) as session:
            sessions.append(session)
            session.ping()

    within(10, test)
    assert errors


def test_a_blocking_start_that_fails_leaves_nothing_behind() -> None:
    threads = threading.active_count()
    with pytest.raises(CallTimeoutError):
        sync.start(sys.executable, "-c", "import time; time.sleep(60)", timeout=0.5)
    assert threading.active_count() == threads


def test_errors_can_be_pickled() -> None:
    error = EngineError({"code": 7, "message": "wait", "data": {"kind": "busy"}})
    copy = pickle.loads(pickle.dumps(error))
    assert (copy.kind, copy.code, str(copy)) == ("busy", 7, "busy: wait")
    ended = pickle.loads(pickle.dumps(SessionError("ended", "gone", 3)))
    assert (ended.reason, str(ended), ended.exit_code) == ("ended", "gone", 3)


def test_the_directory_and_the_environment_are_passed_on(tmp_path: Any) -> None:
    program = "import os; print(os.getcwd(), os.environ['UGI_TEST'], flush=True)"

    async def test() -> None:
        with pytest.raises(SessionError, match="ever so"):
            await ugi_client.start(
                sys.executable, "-c", program, cwd=tmp_path, env={"UGI_TEST": "ever so"}
            )

    run(test)


def test_closing_twice_at_once() -> None:
    async def test() -> None:
        session = await ugi_client.start(sys.executable, ENGINE, "good")
        await asyncio.gather(session.close(), session.close())
        await asyncio.to_thread(wait_until_gone, int(session.info["engine"]["version"]))

    run(test)
