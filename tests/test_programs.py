"""The library with a real program: the tests P1 to P20 of `spec/client/client.md`."""

from __future__ import annotations

import asyncio
import gc
import json
import re
import subprocess
import sys
import threading
import time
from contextlib import suppress
from typing import TYPE_CHECKING

import pytest

from support import ENDLESS, ENGINE, RULES, SEARCH, run, wait_until_gone, within
from ugi_client import EngineError, Session, SessionError, start, sync

if TYPE_CHECKING:
    from collections.abc import Callable

    from support import Programs
    from ugi_client.types import EngineInfo, SearchParams

CLOSING_LIMIT = 5.0


def engine(
    behaviour: str, *args: str, stderr: Callable[[str], object] | None = None
) -> asyncio.Task[Session]:
    return start(sys.executable, ENGINE, behaviour, *args, stderr=stderr)


def blocking_engine(behaviour: str) -> sync.Session:
    return sync.start(sys.executable, ENGINE, behaviour)


def pid(session: Session | sync.Session) -> int:
    info: EngineInfo = session.info["engine"]
    return int(info["version"])


def test_p1_from_start_to_end(programs: Programs) -> None:
    async def test() -> None:
        async with await engine("good") as session:
            search = session.search(SEARCH)
            nodes = [progress["stats"]["nodes"] async for progress in search.progress]
            assert nodes == [100, 200, 300]
            assert (await search.result())["move"] == "P*e3"

            endless = session.search(ENDLESS)
            assert (await anext(endless.progress))["stats"]["nodes"] == 100
            assert await endless.stop() == {"stopped": True}
            assert (await endless.result())["move"] == "P*e3"
        wait_until_gone(pid(session))

    run(test)
    assert programs.exit_codes() == [0]


def test_p1_from_start_to_end_blocking(programs: Programs) -> None:
    def test() -> None:
        with blocking_engine("good") as session:
            search = session.search(SEARCH)
            nodes = [progress["stats"]["nodes"] for progress in search.progress]
            assert nodes == [100, 200, 300]
            assert search.result()["move"] == "P*e3"

            endless = session.search(ENDLESS)
            assert next(endless.progress)["stats"]["nodes"] == 100
            assert endless.stop() == {"stopped": True}
            assert endless.result()["move"] == "P*e3"
        wait_until_gone(pid(session))

    within(10, test)
    assert programs.exit_codes() == [0]


@pytest.mark.parametrize("wanted", [True, False])
def test_p2_much_on_standard_error(wanted: bool) -> None:
    pieces: list[str] = []

    async def test() -> None:
        async with await engine("noisy", stderr=pieces.append if wanted else None) as session:
            await session.ping()

    run(test)
    assert sum(map(len, pieces)) == (10 << 20 if wanted else 0)


def test_p3_a_flood_of_progress_that_nobody_takes() -> None:
    async def test() -> None:
        async with await engine("flood") as session:
            search = session.search(SEARCH)
            await search.result()
            nodes = [progress["stats"]["nodes"] async for progress in search.progress]
            assert 64 <= len(nodes) <= 1000
            assert nodes == sorted(nodes)
            assert nodes[-1] == 20_000

    run(test)


def test_p4_both_write_much_at_once() -> None:
    async def test() -> None:
        async with await engine("slow-reader") as session:
            assert await session.set_options({"book": "a" * 900 * 1024}) == {}

    run(test)


def test_p5_the_engine_crashes() -> None:
    pieces: list[str] = []

    async def test() -> None:
        async with await engine("crash", stderr=pieces.append) as session:
            search = session.search(SEARCH)
            with pytest.raises(SessionError) as raised:
                await search.result()
            assert raised.value.reason == "ended"
            assert raised.value.exit_code == 3
            later = session.ping()
            assert later.done()
            assert isinstance(later.exception(), SessionError)
        wait_until_gone(pid(session))

    run(test)
    assert "".join(pieces).split() == ["out", "of", "luck"]


def test_p5_the_engine_crashes_blocking() -> None:
    def test() -> None:
        with blocking_engine("crash") as session:
            for call in (session.search(SEARCH).result, session.ping):
                with pytest.raises(SessionError) as raised:
                    call()
                assert (raised.value.reason, raised.value.exit_code) == ("ended", 3)

    within(10, test)


@pytest.mark.parametrize("behaviour", ["stubborn", "stubborn-nonsense"])
def test_p6_the_engine_does_not_want_to_end(behaviour: str) -> None:
    async def test() -> None:
        session = await engine(behaviour)
        if behaviour == "stubborn-nonsense":
            with pytest.raises(SessionError, match="thinking") as raised:
                await session.search(ENDLESS).result()
            assert raised.value.reason == "broken"
        begin = time.monotonic()
        assert await session.close() is None
        assert time.monotonic() - begin < CLOSING_LIMIT
        wait_until_gone(pid(session), 1)

    run(test)


def test_p6_the_engine_does_not_want_to_end_blocking() -> None:
    def test() -> None:
        session = blocking_engine("stubborn")
        session.close()
        wait_until_gone(pid(session), 1)

    within(CLOSING_LIMIT, test)


def test_p7_the_arguments_arrive_unchanged() -> None:
    args = ["a b", '"', "*", "$HOME", "", "\\", 'a\\"b c\\', "%PATH%", "軍儀"]

    async def test() -> None:
        async with await engine("good", *args) as session:
            assert json.loads(session.info["engine"]["author"]) == args

    run(test)


@pytest.mark.parametrize("program", ["/there/is/no-such-engine", "no-such-engine"])
def test_p8_there_is_no_such_program(program: str) -> None:
    async def test() -> None:
        await start(program)

    with pytest.raises(OSError, match="no-such-engine"):
        run(test)
    with pytest.raises(OSError, match="no-such-engine"):
        sync.start(program)


def test_p9_many_tasks() -> None:
    async def test() -> None:
        async with await engine("good") as session:

            async def ping() -> None:
                for _ in range(100):
                    assert await session.ping() == {}

            await asyncio.gather(*(ping() for _ in range(8)))

    run(test)


def test_p9_many_threads() -> None:
    answers: list[object] = []

    def test() -> None:
        with blocking_engine("good") as session:

            def ping() -> None:
                answers.extend(session.ping() for _ in range(100))

            threads = [threading.Thread(target=ping) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

    within(10, test)
    assert answers == [{}] * 800


def test_p10_last_words() -> None:
    async def test() -> None:
        async with await engine("last-words") as session:
            assert (await session.search(SEARCH).result())["move"] == "P*e3"
            with pytest.raises(SessionError) as raised:
                await session.ping()
            assert (raised.value.reason, raised.value.exit_code) == ("ended", 0)

    run(test)


def test_p11_the_engine_reads_nothing() -> None:
    async def test() -> None:
        session = await engine("deaf")
        calls = [session.set_options({"book": "a" * 10 * 1024}) for _ in range(200)]
        begin = time.monotonic()
        await session.close()
        assert time.monotonic() - begin < CLOSING_LIMIT
        for call in calls:
            with pytest.raises(SessionError) as raised:
                await call
            assert raised.value.reason == "closed"
        wait_until_gone(pid(session), 1)

    run(test)


def test_p12_two_at_once(programs: Programs) -> None:
    async def test() -> None:
        first, second = await asyncio.gather(engine("good"), engine("good"))
        async with second:
            await first.close()
            assert sorted(programs.exit_codes(), key=str) == [0, None]
            assert await second.ping() == {}
            assert (await second.search(SEARCH).result())["move"] == "P*e3"

    run(test)
    assert programs.exit_codes() == [0, 0]


def test_p13_the_engine_has_ended_unnoticed() -> None:
    async def test() -> None:
        async with await engine("leave") as session:
            time.sleep(0.5)  # noqa: ASYNC251 - so that the library cannot notice it
            with pytest.raises(SessionError) as raised:
                await session.legal_moves(RULES, {"moves": ["a" * 100_000]})
            assert (raised.value.reason, raised.value.exit_code) == ("ended", 4)

    run(test)


def test_p14_the_engine_waits_for_the_end_of_its_input() -> None:
    async def test() -> None:
        session = await engine("waits-for-the-end-of-its-input")
        assert await session.close() == 0

    run(test)


def test_p14_the_engine_waits_for_the_end_of_its_input_blocking() -> None:
    def test() -> None:
        assert blocking_engine("waits-for-the-end-of-its-input").close() == 0

    within(10, test)


@pytest.mark.parametrize("searching", [False, True])
def test_p15_the_session_is_forgotten(searching: bool) -> None:
    async def test() -> None:
        session = await engine("good")
        process = pid(session)
        if searching:
            session.search(ENDLESS)
            await session.ping()
        del session
        gc.collect()
        await asyncio.to_thread(wait_until_gone, process)

    run(test)


@pytest.mark.parametrize("behaviour", ["good", "stubborn"])
def test_p15_the_session_is_forgotten_blocking(behaviour: str) -> None:
    def test() -> None:
        session = blocking_engine(behaviour)
        process = pid(session)
        session.search(ENDLESS)
        del session
        gc.collect()
        wait_until_gone(process)

    within(10, test)


def much() -> list[SearchParams]:
    game = "a" * 10 * 1024
    return [{**SEARCH, "game": game, "seed": seed} for seed in range(1, 201)]


def test_p16_quit_overtakes_nothing() -> None:
    async def test() -> None:
        session = await engine("late-reader")
        searches = [session.search(params) for params in much()]
        assert await session.close() == 0
        assert len(searches) == 200

    run(test)


def test_p16_quit_overtakes_nothing_blocking() -> None:
    def test() -> None:
        session = blocking_engine("late-reader")
        searches = [session.search(params) for params in much()]
        assert session.close() == 0
        assert len(searches) == 200

    within(10, test)


def test_p17_the_engine_never_reads_again() -> None:
    async def test() -> None:
        session = await engine("deaf")
        searches = [session.search(params) for params in much()]
        begin = time.monotonic()
        assert await session.close() is None
        assert 1.9 <= time.monotonic() - begin <= CLOSING_LIMIT
        wait_until_gone(pid(session), 1)
        for search in searches:
            with pytest.raises(SessionError) as raised:
                await search.result()
            assert raised.value.reason == "closed"

    run(test)


def test_p17_the_engine_never_reads_again_blocking() -> None:
    def test() -> None:
        session = blocking_engine("deaf")
        searches = [session.search(params) for params in much()]
        begin = time.monotonic()
        assert session.close() is None
        assert 1.9 <= time.monotonic() - begin <= CLOSING_LIMIT
        wait_until_gone(pid(session), 1)
        assert len(searches) == 200

    within(10, test)


def test_p15_the_program_ends_behind_a_start_that_failed() -> None:
    program = f"""
from ugi_client import sync
try:
    engine = {[sys.executable, ENGINE, "silent-stubborn"]}
    sync.start(*engine, timeout=1, stderr=lambda text: print(text, flush=True))
except TimeoutError:
    print("failed")
"""
    done = subprocess.run(
        [sys.executable, "-W", "error", "-c", program],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert "failed" in done.stdout
    assert done.stderr == ""
    wait_until_gone(int(re.findall(r"\d+", done.stdout)[0]))


def test_p18_a_crash_is_seen_though_a_child_holds_the_pipes() -> None:
    async def test() -> None:
        async with await engine("crash-with-a-child") as session:
            begin = time.monotonic()
            search = session.search(SEARCH)
            assert [each["stats"]["nodes"] async for each in search.progress] == [1]
            with pytest.raises(SessionError) as raised:
                await search.result()
            assert time.monotonic() - begin < 2
            assert (raised.value.reason, raised.value.exit_code) == ("ended", 3)
            assert await session.close() == 3

    run(test)


@pytest.mark.skipif(sys.platform == "win32", reason="there are no such signals")
def test_p19_a_signal_from_elsewhere() -> None:
    async def test() -> None:
        session = await engine("signal")
        with pytest.raises(SessionError) as raised:
            await session.search(SEARCH).result()
        assert (raised.value.reason, raised.value.exit_code) == ("ended", -9)
        assert await session.close() == -9

    run(test)


class OwnError(Exception):
    """An error of the program."""


@pytest.mark.parametrize("by_error", [False, True])
def test_p20_leaving_the_block_of_a_search(by_error: bool) -> None:
    async def test() -> None:
        async with await engine("good") as session:
            with suppress(OwnError):
                async with session.search(ENDLESS) as search:
                    async for _ in search.progress:
                        if by_error:
                            raise OwnError
                        break
            assert (await session.search(SEARCH).result())["move"] == "P*e3"
            with pytest.raises(EngineError, match="cancelled"):
                await search.result()

    run(test)


@pytest.mark.parametrize("by_error", [False, True])
def test_p20_leaving_the_block_of_a_search_blocking(by_error: bool) -> None:
    def test() -> None:
        with blocking_engine("good") as session:
            with suppress(OwnError), session.search(ENDLESS) as search:
                for _ in search.progress:
                    if by_error:
                        raise OwnError
                    break
            assert session.search(SEARCH).result()["move"] == "P*e3"
            with pytest.raises(EngineError, match="cancelled"):
                search.result()

    within(10, test)


def test_p20_without_a_block_the_search_goes_on() -> None:
    """The README says so."""

    async def test() -> None:
        async with await engine("good") as session:
            async for _ in session.search(ENDLESS).progress:
                break
            with pytest.raises(EngineError, match="busy"):
                await session.search(SEARCH).result()

    run(test)


@pytest.mark.parametrize("behaviour", ["good", "stubborn"])
@pytest.mark.parametrize(
    "ending",
    [
        "session = asyncio.run(main())",
        "session = sync.start(*engine)",
        "session = sync.start(*engine); session.search({endless}); raise SystemExit",
    ],
)
def test_p15_the_program_ends(behaviour: str, ending: str) -> None:
    program = f"""
import asyncio, sys
from ugi_client import start, sync
engine = {[sys.executable, ENGINE, behaviour]}
async def main():
    session = await start(*engine)
    print(session.info["engine"]["version"], flush=True)
    session.search({ENDLESS})
    return session
{ending.format(endless=ENDLESS).replace("; ", chr(10))}
""".replace("sync.start(*engine)", "sync.start(*engine)\nprint(session.info['engine']['version'])")
    done = subprocess.run(
        [sys.executable, "-W", "error", "-c", program],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert done.stderr == ""
    wait_until_gone(int(re.findall(r"\d+", done.stdout)[0]))
