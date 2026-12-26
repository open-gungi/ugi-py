"""What the tests share."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Coroutine

    from ugi_client.types import Position, Rules, SearchParams

T = TypeVar("T")

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "spec"
ENGINE = str(ROOT / "tests" / "engine.py")

RULES: Rules = {"format": "advanced", "ruleset": "ligungi-0.26"}
POSITION: Position = {"moves": ["M*e1", "M*e9"]}
SEARCH: SearchParams = {"rules": RULES, "position": POSITION, "limits": {"timeMs": 2000}}
ENDLESS: SearchParams = {"rules": RULES, "position": POSITION, "limits": {"infinite": True}}


def load(name: str) -> Any:
    return json.loads((SPEC / name).read_text(encoding="utf-8"))


def run(test: Callable[[], Coroutine[None, None, T]], seconds: float = 10) -> T:
    """Run a test of the asyncio library, with a time limit."""

    async def limited() -> T:
        async with asyncio.timeout(seconds):
            return await test()

    return asyncio.run(limited())


def within(seconds: float, test: Callable[[], None]) -> None:
    """Run a test that blocks, with a time limit."""
    errors: list[BaseException] = []

    def running() -> None:
        try:
            test()
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=running, daemon=True)
    thread.start()
    thread.join(seconds)
    if errors:
        raise errors[0]
    assert not thread.is_alive(), f"not done after {seconds} seconds"


class Programs:
    """The programs that the library has started. For them a test takes the fixture `programs`."""

    def __init__(self) -> None:
        self.started: list[subprocess.Popen[bytes]] = []

    def exit_codes(self) -> list[int | None]:
        return [program.returncode for program in self.started]


def runs(pid: int) -> bool:
    """Say whether there is still such a process."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415

        synchronize, timed_out = 0x0010_0000, 0x102
        kernel = ctypes.windll.kernel32
        process = kernel.OpenProcess(synchronize, False, pid)
        if not process:
            return False
        try:
            return bool(kernel.WaitForSingleObject(process, 0) == timed_out)
        finally:
            kernel.CloseHandle(process)
    else:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True


def wait_until(happened: Callable[[], bool], what: str, seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not happened():
        assert time.monotonic() < end, f"waited in vain for {what}"
        time.sleep(0.01)


def wait_until_gone(pid: int, seconds: float = 5) -> None:
    wait_until(lambda: not runs(pid), f"the end of process {pid}", seconds)
