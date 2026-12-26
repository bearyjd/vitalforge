"""Every dashboard and connector requirement is exact-pinned.

An unbounded range (``anthropic>=0.40.0``) lets the resolution baked into the
image drift from the one pip-audit checked, so a green audit says nothing about
what ships.
"""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SERVICES = ("vitalforge_dashboard", "vitalforge_connector")
EXACT_PIN = re.compile(r"^[A-Za-z0-9_.-]+(\[[A-Za-z0-9_,.-]+\])?==[0-9][^\s;,<>=!~]*$")


def _requirement_lines(service):
    for raw in (REPO / service / "requirements.txt").read_text().splitlines():
        line = raw.split(" #")[0].strip()
        if line and not line.startswith("#"):
            yield line


@pytest.mark.parametrize("service", SERVICES)
def test_every_requirement_is_an_exact_pin(service):
    lines = list(_requirement_lines(service))
    assert lines
    unpinned = [line for line in lines if not EXACT_PIN.match(line)]
    assert unpinned == []
