"""Rules for every test."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from support import Programs

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _asyncio_has_no_complaints(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Asyncio only logs what goes wrong where nobody waits, as a forgotten error."""
    yield
    if not sys.flags.dev_mode:  # in which it talks a lot
        records = caplog.get_records("call")
        assert [each.getMessage() for each in records if each.name == "asyncio"] == []


@pytest.fixture
def programs(monkeypatch: pytest.MonkeyPatch) -> Programs:
    programs = Programs()
    original = subprocess.Popen.__init__

    def init(program: subprocess.Popen[bytes], *args: object, **options: object) -> None:
        programs.started.append(program)
        original(program, *args, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess.Popen, "__init__", init)
    return programs
