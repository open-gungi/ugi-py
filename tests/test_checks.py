"""The checks of the library say the same as `spec/ugi.schema.json`.

Good values are changed in every place, one at a time, and both have to agree on each.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from jsonschema import Draft202012Validator
from jsonschema.validators import extend

from support import load
from ugi_client import _checks

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SCHEMA = load("ugi.schema.json")
DEFINITIONS = SCHEMA["$defs"]
VECTORS = load("client/vectors.json")

# To JSON Schema 4.0 is an integer, but not to the protocol (section 3).
STRICT = extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda _, value: isinstance(value, int) and not isinstance(value, bool)
    ),
)


def params_of(message: str) -> dict[str, Any]:
    params: dict[str, Any] = DEFINITIONS[message]["properties"]["params"]
    return params


def with_limits(params: dict[str, Any]) -> dict[str, Any]:
    """Add what the schema cannot say (rule 3 of the libraries): no integer beyond 2^53 - 1."""
    options = params["properties"]["options"]
    integers = {"if": {"type": "integer"}, "then": DEFINITIONS["Id"]}
    limited = {"allOf": [options["additionalProperties"], integers]}
    properties = {"options": {**options, "additionalProperties": limited}}
    return {**params, "properties": properties}


PAIRS: dict[str, tuple[Callable[[object], object], dict[str, Any]]] = {
    "InitializeResult": (_checks.initialize_result, DEFINITIONS["InitializeResult"]),
    "PingResult": (_checks.ping_result, DEFINITIONS["PingResult"]),
    "LegalMovesResult": (_checks.legal_moves_result, DEFINITIONS["LegalMovesResult"]),
    "SearchResult": (_checks.search_result, DEFINITIONS["SearchResult"]),
    "StopResult": (_checks.stop_result, DEFINITIONS["StopResult"]),
    "Error": (_checks.error, DEFINITIONS["Error"]),
    "Progress": (_checks.progress_params, params_of("ProgressNotification")),
    "SearchParams": (_checks.search_params, params_of("SearchRequest")),
    "LegalMovesParams": (_checks.legal_moves_params, params_of("LegalMovesRequest")),
    "SetOptionsParams": (_checks.set_options_params, with_limits(params_of("SetOptionsRequest"))),
    "PonderHitParams": (_checks.ponder_hit_params, params_of("PonderHitRequest")),
    "StopParams": (_checks.stop_params, params_of("StopRequest")),
}

JUNK: list[Any] = [
    *(None, True, False, 0, 1, -1, 2, 1.0, 0.5, -0.5, 2**53 - 1, 2**53, -(2**53) + 1, -(2**53)),
    *(
        "",
        "a",
        "white",
        "done",
        "e3e4=^12",
        "only",
        "9/9/9/9/9/9/9/9/9",
        "9/9",
        "timeMs",
        "integer",
    ),
    *([], {}, [1], ["done"], ["done", "done"], ["a"], [0.5, 0.2, 0.3], [0.5, 0.2, 0.3, 0]),
    *({"over": True}, {"over": False}, {"mate": 1}, {"infinite": True}, {"white": 1}, {"P": 0}),
]
MORE_FIELDS: list[tuple[str, Any]] = [
    ("later", 1),
    ("x-later", None),
    ("infinite", True),
    ("turn", "white"),
    ("choices", []),
    ("default", "a"),
    ("type", "choice"),
    ("P", 1),
    ("Q", 1),
]


def variants(value: Any) -> Iterator[Any]:
    """Give the value with one change, in every place and in every way."""
    yield from JUNK
    if isinstance(value, dict):
        for name, each in value.items():
            yield {other: value[other] for other in value if other != name}
            yield from ({**value, name: variant} for variant in variants(each))
        yield from ({**value, name: each} for name, each in MORE_FIELDS)
    if isinstance(value, list):
        yield [*value, *value]
        for index, each in enumerate(value):
            yield value[:index] + value[index + 1 :]
            yield from (
                [*value[:index], variant, *value[index + 1 :]] for variant in variants(each)
            )


@pytest.mark.parametrize("name", PAIRS)
def test_the_checks_agree_with_the_schema(name: str) -> None:
    check, definition = PAIRS[name]
    validator = STRICT({"$defs": DEFINITIONS, **definition})
    good = [
        vector["value"]
        for vector in [*VECTORS["results"], *VECTORS["params"]]
        if vector["type"] == name and vector.get("ok", True)
    ]
    if name == "Progress":
        good = [{"search": 1, **value} for value in good]
    assert good
    seen = set()
    found = {True: 0, False: 0}
    for value in good:
        for variant in [value, *variants(value)]:
            text = json.dumps(variant, sort_keys=True)
            if text in seen:
                continue
            seen.add(text)
            fits = validator.is_valid(variant)
            assert accepts(check, variant) == fits, text
            found[fits] += 1
    assert min(found.values()) > 0


def accepts(check: Callable[[object], object], value: object) -> bool:
    try:
        check(value)
    except ValueError:
        return False
    return True
