"""A small engine for the tests, started as a real program. Its first argument says how it behaves.

It knows nothing of Gungi: it always finds the same move.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NoReturn

MIB = 1 << 20
RESULT = {
    "move": "P*e3",
    "lines": [{"moves": ["P*e3", "P*e7"], "score": {"wdl": [0.5, 0.2, 0.3]}}],
    "stats": {"nodes": 830, "timeMs": 90},
}


def send(**message: object) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def progress(search: object, nodes: int) -> dict[str, object]:
    return {"method": "progress", "params": {"search": search, "stats": {"nodes": nodes}}}


def leave_a_child() -> None:
    """Start a program that holds the pipes of this one for five seconds."""
    command = [sys.executable, "-c", "import time; time.sleep(5)"]
    subprocess.Popen(command, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)


def introduction() -> dict[str, object]:
    return {
        "version": "0.1",
        # The tests need the process, to see it end, and the arguments.
        "engine": {
            "name": "Test",
            "version": str(os.getpid()),
            "author": json.dumps(sys.argv[2:]),
        },
        "rules": [{"format": "advanced", "ruleset": "ligungi-0.26"}],
        "limits": ["timeMs"],
        "features": [],
        "options": [],
    }


def sleep_forever() -> NoReturn:
    while True:
        time.sleep(3600)


def read_late() -> NoReturn:
    """Read nothing for a while, and then all. The exit code says whether it was all in order."""
    time.sleep(0.3)
    read = [json.loads(line) for line in sys.stdin]
    searches = [("search", seed) for seed in range(1, 201)]
    got = [(message["method"], message.get("params", {}).get("seed")) for message in read]
    sys.exit(0 if got == [*searches, ("quit", None)] else 1)


def search(behaviour: str, id_: object, limits: dict[str, Any]) -> bool:
    """Begin a search. Says whether it goes on until it is stopped."""
    if behaviour == "flood":
        one = json.dumps({"jsonrpc": "2.0", **progress(id_, 0)}) + "\n"
        zero = '"nodes": 0'
        sys.stdout.write("".join(one.replace(zero, f'"nodes": {n}') for n in range(1, 20_001)))
    elif behaviour == "crash":
        send(**progress(id_, 1))
        sys.stderr.write("out of luck\n")
        sys.stderr.flush()
        os._exit(3)
    elif behaviour == "crash-with-a-child":
        send(**progress(id_, 1))
        os._exit(3)
    elif behaviour == "signal" and sys.platform != "win32":
        os.kill(os.getpid(), signal.SIGKILL)
    elif behaviour == "stubborn-nonsense":
        print("thinking...", flush=True)
        return True
    else:
        for nodes in (100, 200, 300):
            send(**progress(id_, nodes))
    if "infinite" in limits:
        return True
    send(id=id_, result=RESULT)
    if behaviour == "last-words":
        os._exit(0)
    return False


def answer(behaviour: str, request: dict[str, Any], running: object) -> object:
    """Deal with one message, and give back the id of the search that runs, if any."""
    id_ = request.get("id")
    params = request.get("params", {})
    match request["method"]:
        case "initialize":
            if behaviour == "crash-with-a-child":
                leave_a_child()
            send(id=id_, result=introduction())
            if behaviour == "deaf":
                sleep_forever()
            if behaviour == "late-reader":
                read_late()
            if behaviour == "leave":
                os._exit(4)
            if behaviour == "slow-reader":
                send(method="x-noise", params={"text": "a" * (MIB - 100)})
                time.sleep(0.3)
        case "ping" | "setOptions":
            if behaviour == "noisy":
                # As bytes, because Windows would write each end of a line as two characters.
                for _ in range(10):
                    sys.stderr.buffer.write(b"m" * (MIB - 1) + b"\n")
                sys.stderr.flush()
            send(id=id_, result={})
        case "search" if running is not None:
            send(id=id_, error={"code": 7, "message": "one at a time", "data": {"kind": "busy"}})
        case "search":
            return id_ if search(behaviour, id_, params["limits"]) else None
        case "stop":
            runs = running is not None and running == params["search"]
            if runs and params.get("discard"):
                cancelled = {"code": 8, "message": "stopped", "data": {"kind": "cancelled"}}
                send(id=running, error=cancelled)
            elif runs:
                send(id=running, result=RESULT)
            send(id=id_, result={"stopped": runs})
            return None if runs else running
        case "quit":
            if behaviour not in {"stubborn", "stubborn-nonsense", "waits-for-the-end-of-its-input"}:
                sys.exit(0)
    return running


def say_nothing(farewell: str | None) -> None:
    """Never answer. With `farewell`, end a second after the input, and make this file."""
    print(os.getpid(), file=sys.stderr, flush=True)
    sys.stdin.read()
    if farewell is None:
        sleep_forever()
    time.sleep(1)
    Path(farewell).touch()


def main() -> None:
    behaviour = sys.argv[1]
    if behaviour == "silent":
        say_nothing(sys.argv[2])
        return
    if behaviour == "silent-stubborn":
        say_nothing(None)
    sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    running: object = None
    for line in sys.stdin:
        running = answer(behaviour, json.loads(line), running)
    if behaviour.startswith("stubborn"):
        sleep_forever()


main()
