"""What can go wrong.

An engine that refuses a request raises `EngineError`, and the session goes on. A session that is
over raises `SessionError` from every call. `CallTimeoutError` and `MessageTooLongError` concern
one call alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .types import Error, ErrorData


class UgiError(Exception):
    """The base of all errors of this library."""


class EngineError(UgiError):
    """The engine answered a request with an error (section 9 of the protocol)."""

    def __init__(self, error: Error) -> None:
        super().__init__(error)
        self.code: int = error["code"]
        self.message: str = error["message"]
        self.data: ErrorData = error["data"]
        self.kind = self.data["kind"]

    def __str__(self) -> str:
        return f"{self.kind}: {self.message}"


class SessionError(UgiError):
    """The session is over.

    `reason` is `broken` if the engine broke the rules of the protocol, `ended` if it ended by
    itself, and `closed` if the program closed the session. `exit_code` is that of an engine that
    has ended: `-9` for one that a signal 9 has ended, as in `subprocess`, and `None` for one that
    this library had to kill or did not start.
    """

    def __init__(
        self,
        reason: Literal["broken", "ended", "closed"],
        message: str,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(reason, message, exit_code)
        self.reason = reason
        self.message = message
        self.exit_code = exit_code

    def __str__(self) -> str:
        return self.message


class CallTimeoutError(UgiError, TimeoutError):
    """The time limit of a call has passed."""


class MessageTooLongError(UgiError, ValueError):
    """The request would be longer than the 1 MiB that the protocol allows. It was not sent."""
