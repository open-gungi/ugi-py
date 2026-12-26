"""The two ways to an engine: a program that is started here, or streams that somebody opened."""

from __future__ import annotations

import asyncio
import codecs
import subprocess
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_READ_SIZE = 1 << 20

# Seconds for which the pipes of a program that has ended are still read, at most one. They close by
# themselves unless the program has left behind another one that holds them open.
_AFTER_EXIT = 0.5

# Seconds that a killed program gets to disappear, so that nothing waits forever for one that is
# stuck in the operating system.
_AFTER_KILL = 1.0


class Link(Protocol):
    """What a connection needs to know of the engine's end."""

    async def read(self) -> bytes:
        """Wait for output, `b""` being its end."""
        ...

    def write(self, data: bytes) -> None:
        """Put this in line to be written, if the engine still reads."""
        ...

    def end_input(self) -> None:
        """Close the engine's input behind what is in line."""
        ...

    async def exit_code(self) -> int | None:
        """Wait until the engine is gone. `None` if it is no program of ours."""
        ...

    async def kill(self) -> None:
        """Drop what is in line, and end the engine if it still runs."""
        ...


class StreamLink:
    """Streams that somebody else has opened."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer

    async def read(self) -> bytes:
        return await self._reader.read(_READ_SIZE)

    def write(self, data: bytes) -> None:
        if not self._writer.is_closing():
            self._writer.write(data)

    def end_input(self) -> None:
        if self._writer.is_closing():
            return
        if self._writer.can_write_eof():
            with suppress(OSError):  # a socket may be gone already
                self._writer.write_eof()
        else:
            self._writer.close()

    async def exit_code(self) -> None:
        return None

    async def kill(self) -> None:
        self._writer.transport.abort()


def is_batch_file(program: str) -> bool:
    """Say whether Windows would run this through a shell. It ignores dots and blanks at the end."""
    return program.rstrip(". ").lower().endswith((".bat", ".cmd"))


class ProcessLink(asyncio.SubprocessProtocol):
    """A program that was started here."""

    _transport: asyncio.SubprocessTransport
    _input: asyncio.WriteTransport | None

    def __init__(self, stderr: Callable[[str], object] | None) -> None:
        self._loop = asyncio.get_running_loop()
        self._output = asyncio.StreamReader()
        self._gone: asyncio.Future[int | None] = self._loop.create_future()
        self._stderr = stderr
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

    @classmethod
    async def start(
        cls,
        command: list[str],
        *,
        cwd: str | None,
        env: Mapping[str, str] | None,
        stderr: Callable[[str], object] | None,
    ) -> ProcessLink:
        """Start a program from a list of arguments, never through a shell."""
        flags = 0
        if sys.platform == "win32":
            if is_batch_file(command[0]):
                raise ValueError(f"Windows would run {command[0]} through a shell")
            flags = subprocess.CREATE_NO_WINDOW
        try:
            _, link = await asyncio.get_running_loop().subprocess_exec(
                lambda: cls(stderr),
                *command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if stderr is None else subprocess.PIPE,
                cwd=cwd,
                env=env,
                creationflags=flags,
            )
        except OSError as error:
            if error.filename is None:  # Windows does not name it
                error.filename = command[0]
            raise
        return link

    async def read(self) -> bytes:
        return await self._output.read(_READ_SIZE)

    def write(self, data: bytes) -> None:
        if self._input is not None and not self._input.is_closing():
            self._input.write(data)

    def end_input(self) -> None:
        if self._input is not None:
            self._input.close()

    async def exit_code(self) -> int | None:
        return await asyncio.shield(self._gone)

    async def kill(self) -> None:
        if self._input is not None:
            self._input.abort()
        self._transport.close()
        await asyncio.wait({self._gone}, timeout=_AFTER_KILL)

    # What asyncio tells of the program.

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = cast("asyncio.SubprocessTransport", transport)
        self._input = cast("asyncio.WriteTransport", self._transport.get_pipe_transport(0))

    def pipe_data_received(self, fd: int, data: bytes) -> None:
        if fd == 1:
            self._output.feed_data(data)
        elif self._stderr is not None:
            self._stderr(self._decoder.decode(data))

    def pipe_connection_lost(self, fd: int, exc: Exception | None) -> None:
        if fd == 0:
            self._input = None
        elif fd == 1:
            self._output.feed_eof()

    def process_exited(self) -> None:
        self._loop.call_later(_AFTER_EXIT, self._transport.close)

    def connection_lost(self, exc: Exception | None) -> None:
        """Learn that the program has ended and all its pipes are closed."""
        self._gone.set_result(self._transport.get_returncode())
        # It may well belong to the owner of the session, whom nothing should keep any longer.
        self._stderr = None
