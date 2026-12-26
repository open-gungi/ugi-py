"""The repository itself: the copy of the protocol, the generated types, the README."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from support import ENGINE, ROOT, SPEC

if TYPE_CHECKING:
    from pathlib import Path

TYPES = ROOT / "src" / "ugi_client" / "types" / "__init__.py"
EXAMPLES = re.findall(r"```python\n(.*?)```", (ROOT / "README.md").read_text("utf-8"), re.DOTALL)


def test_the_protocol_is_unchanged() -> None:
    sums = {}
    for line in (SPEC / "SHA256SUMS").read_text("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        sums[SPEC / name] = digest
    files = {path for path in SPEC.rglob("*") if path.is_file()} - {SPEC / "SHA256SUMS"}
    assert files == sums.keys()
    for path, digest in sums.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, path


@pytest.mark.skipif(
    not (shutil.which("datamodel-codegen") and shutil.which("ruff")),
    reason="the generator is not installed",
)
def test_the_types_are_fresh(tmp_path: Path) -> None:
    made = tmp_path / "types.py"
    subprocess.run([sys.executable, ROOT / "tools" / "generate_types.py", made], check=True)
    assert made.read_text("utf-8") == TYPES.read_text("utf-8")


def test_the_links_of_the_readme_lead_somewhere_elsewhere_too() -> None:
    """It is also the page of the package, beside which there are no files."""
    readme = (ROOT / "README.md").read_text("utf-8")
    links = re.findall(r"\]\(([^)]*)\)", readme)
    assert links
    for link in links:
        assert link.startswith("https://github.com/open-gungi/"), link
        name = link.removeprefix("https://github.com/open-gungi/ugi-py/blob/main/")
        assert name == link or (ROOT / name).exists(), link


@pytest.mark.parametrize("example", EXAMPLES, ids=["asyncio", "blocking"])
def test_the_example(example: str, tmp_path: Path) -> None:
    program = tmp_path / "example.py"
    program.write_text(example, "utf-8")
    done = subprocess.run(
        [sys.executable, "-W", "error", program, sys.executable, ENGINE, "good"],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert done.stdout.endswith("It plays P*e3\n")
    assert done.stderr == ""
