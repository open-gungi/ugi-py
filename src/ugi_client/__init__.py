"""Use Gungi engines that speak the Universal Gungi Interface (UGI), version 0.1.

`start` runs an engine and gives a `Session` for asyncio; `ugi_client.sync.start` gives one whose
methods block. `ugi_client.types` has the types of what is sent and received: they are dicts.
"""

from ._session import Search, Session, connect, start
from .errors import (
    CallTimeoutError,
    EngineError,
    MessageTooLongError,
    SessionError,
    UgiError,
)
from .notation import (
    BoardMove,
    Done,
    Drop,
    ParsedMove,
    format_board,
    format_move,
    parse_board,
    parse_move,
)

__version__ = "0.1.0"

__all__ = [
    "BoardMove",
    "CallTimeoutError",
    "Done",
    "Drop",
    "EngineError",
    "MessageTooLongError",
    "ParsedMove",
    "Search",
    "Session",
    "SessionError",
    "UgiError",
    "connect",
    "format_board",
    "format_move",
    "parse_board",
    "parse_move",
    "start",
]
