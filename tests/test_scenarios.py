"""The conversations of `spec/client/scenarios.json`."""

from __future__ import annotations

from typing import Any

import pytest

from scripted import AsyncProgram, Script, SyncProgram
from support import load, run

SCENARIOS = load("client/scenarios.json")


@pytest.mark.parametrize("program", [AsyncProgram, SyncProgram])
@pytest.mark.parametrize("scenario", SCENARIOS["scenarios"], ids=lambda scenario: scenario["id"])
def test_scenario(scenario: dict[str, Any], program: type[AsyncProgram | SyncProgram]) -> None:
    async def play() -> None:
        await Script(program, SCENARIOS["setups"]).play(scenario["steps"])

    run(play, 60)
