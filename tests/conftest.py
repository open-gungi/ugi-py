"""Rules for every test."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _asyncio_has_no_complaints(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Asyncio only logs what goes wrong where nobody waits, as a forgotten error."""
    yield
    complaints = [each.getMessage() for each in caplog.records if each.name == "asyncio"]
    assert complaints == []
