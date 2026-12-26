"""Makes the types of the protocol from `spec/ugi.types.schema.json`.

Run it after the schema has changed: `python tools/generate_types.py [file]`. It needs
`datamodel-codegen` and `ruff`, which are in the `dev` group of pyproject.toml.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "spec" / "ugi.types.schema.json"
TYPES = ROOT / "src" / "ugi_client" / "types" / "__init__.py"

HEADER = '''\
"""The params, results and errors of UGI, as they stand in its messages.

Generated from spec/ugi.types.schema.json by tools/generate_types.py. Do not edit.
"""
'''


def generate(output: Path) -> None:
    """Write the types to `output`."""
    options = [
        *("--input", str(SCHEMA), "--input-file-type", "jsonschema"),
        *("--output", str(output), "--output-model-type", "typing.TypedDict"),
        *("--target-python-version", "3.11", "--no-use-closed-typed-dict"),
        *("--enum-field-as-literal", "all", "--use-title-as-name", "--skip-root-model"),
        *("--use-standard-collections", "--use-union-operator"),
        *("--use-schema-description", "--use-field-description", "--use-single-line-docstring"),
        *("--custom-file-header", HEADER, "--formatters", "builtin", "--use-double-quotes"),
    ]
    subprocess.run(["datamodel-codegen", *options], check=True)
    config = str(ROOT / "pyproject.toml")
    subprocess.run(["ruff", "format", "--quiet", "--config", config, str(output)], check=True)


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else TYPES)
