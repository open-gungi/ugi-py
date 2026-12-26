# ugi-client

Use Gungi engines from Python. An engine that speaks the
[Universal Gungi Interface](https://github.com/open-gungi/ugi/blob/main/ugi.md) (UGI) is a program
that is asked for moves; this library starts it, asks it and stops it. It knows nothing of the rules
of Gungi itself.

This is a draft, version 0.1, like the protocol: both may still change. The name is not final, and
the package is not published yet.

- Python 3.11 or later, and nothing else.
- Built on asyncio, with a [blocking face](https://github.com/open-gungi/ugi-py#without-asyncio) for
  scripts and notebooks.
- Typed throughout. Params and results are plain dicts, with types from the protocol's schema.

## Adding it

From a copy of [the repository](https://github.com/open-gungi/ugi-py):

    pip install .

With nix, `packages.default` of the flake is the library for the Python of its nixpkgs.

## Example

Run it with an engine: `python example.py ./engine`

```python
import asyncio
import sys

from ugi_client import EngineError, start
from ugi_client.types import Position, Rules, SearchParams


async def main() -> None:
    rules: Rules = {"format": "advanced", "ruleset": "ligungi-0.26"}
    position: Position = {"moves": ["M*e1", "M*e9"]}

    async with await start(*sys.argv[1:], timeout=60) as session:
        print("This is", session.info["engine"]["name"])

        params: SearchParams = {"rules": rules, "position": position, "limits": {"timeMs": 2000}}
        async with session.search(params) as search:
            async for progress in search.progress:
                print("...", progress.get("stats"))
            try:
                result = await search.result()
                print("It plays", result["move"])
            except EngineError as error:
                print("It does not want to:", error)


asyncio.run(main())
```

## What there is

`start(program, *args)` runs an engine, and `connect(reader, writer)` uses streams that are open
already. Both give a `Session`:

| | |
|---|---|
| `info` | what the engine said of itself |
| `ping()`, `set_options(options)`, `legal_moves(rules, position)` | give something to wait for |
| `search(params)` | gives a `Search` at once: `result()`, `progress`, `stop(discard)`, `ponder_hit(clock)` |
| `close()` | ends the session and the engine, whose exit code it gives; `async with` does it for you |

- A message is in line to be sent as soon as the method returns, whether it is awaited or not.
- **A search goes on until it ends or is stopped**, also when the program has left the loop over its
  progress and has forgotten the search. An engine runs one at a time, so the next one is then
  refused as `busy`. In a block, `async with session.search(params) as search:`, it is stopped
  however the block is left: at its end, by `break` or `return`, or by an error.
- A task that is cancelled while it waits for a search, for its result or its progress, stops it.
- Every call takes a `timeout` in seconds, which counts from the call and not from the `await`. When
  it passes, the call fails there and then, and a search is stopped. If the engine has not greeted
  back by then, it is ended; it gets two seconds for that, as long as the event loop still runs.
- If the program is slower than the progress, the oldest is left out: no more than 256 messages or
  16 MiB wait for one search.
- An `EngineError` is the engine's answer to one call, with its `kind`, `code`, `message` and `data`.
  A `SessionError` says that the session is over and why: `broken`, `ended` or `closed`.
  `CallTimeoutError` and `MessageTooLongError` concern one call. All are `UgiError`s.
- What does not fit the protocol, such as `{"timeMs": 2000.0}`, is a `ValueError` and is not sent.
- `close()` and a `SessionError` that is `ended` give the exit code of the engine. It is `-9` if a
  signal 9 from elsewhere has ended it, and `None` if this library had to kill it.
- The engine's standard error is thrown away unless `start` is told where to put it, as in
  `stderr=sys.stderr.write`. An error in such a function goes to the exception handler of the event
  loop, which logs it, and the reading goes on.

`parse_move`, `format_move`, `parse_board` and `format_board` turn the notation of the protocol into
values and back: `parse_move("e3e4x")` is `BoardMove(from_="e3", to="e4", action="capture")`.

## Without asyncio

`ugi_client.sync` has the same methods, but they block. They may be called from several threads.

```python
import sys

from ugi_client import sync

with sync.start(*sys.argv[1:]) as session:
    with session.search(
        {
            "rules": {"format": "advanced", "ruleset": "ligungi-0.26"},
            "position": {"moves": ["M*e1", "M*e9"]},
            "limits": {"infinite": True},
        }
    ) as search:
        print("So far:", next(search.progress).get("lines"))
        search.stop()
        print("It plays", search.result()["move"])
```

A function for the standard error is called in the thread of the session here, and must not call the
session.

## Working on it

    pip install --editable . --group dev      # with pip 25.1 or later
    pytest
    ruff check && ruff format --check && mypy

or, with nix, `nix develop` and `nix flake check`. `tools/generate_types.py` makes
`src/ugi_client/types/` from the schema in `spec/`, as does `nix run .#generate`. `spec/` is a copy
of [the protocol](https://github.com/open-gungi/ugi) and is not edited here.

What is tested:

- the conversations and values that all UGI libraries share (`spec/client/`), the conversations also
  through the blocking face;
- the library against real programs that behave well or badly: `tests/test_programs.py`;
- its checks of messages against the protocol's schema, with more than 20,000 changed messages;
- the examples above.

GitHub runs the tests on Linux, macOS and Windows with Python 3.11 and 3.14, and on Linux also with
3.12 and 3.13.

On Windows, `start` needs the proactor event loop, asyncio's default there; `ugi_client.sync` brings
its own. Batch files (`.bat`, `.cmd`) are refused, because Windows runs them through a shell; name the
program that they start.

What the engine itself has started is its own affair: this library does not end it.

## License

MIT, see [LICENSE](https://github.com/open-gungi/ugi-py/blob/main/LICENSE).
