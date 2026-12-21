"""The worked examples in docs/CARRIER-RATE-INGESTION.md charge what the document states.

Each example is marked `<!-- worked-example: <name> charge=<minor units> -->` and followed by a
JSON request, packed under `lowest_landed_cost`, whose landed charge is the score's second
component, or by Python that sets `charge`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from packvium.serialization import pack_from_dict

DOCUMENT = Path(__file__).resolve().parents[2] / "docs" / "CARRIER-RATE-INGESTION.md"
EXAMPLE = re.compile(r"<!-- worked-example: (?P<name>[a-z0-9-]+) charge=(?P<charge>\d+) -->\s*"
                     r"```(?P<language>json|python)\n(?P<body>.*?)```", re.DOTALL)
EXAMPLES = list(EXAMPLE.finditer(DOCUMENT.read_text(encoding="utf-8"))) if DOCUMENT.is_file() else []

pytestmark = pytest.mark.skipif(not DOCUMENT.is_file(), reason="the document lives in the workspace only")


def test_the_document_carries_its_three_worked_examples() -> None:
    assert [example["name"] for example in EXAMPLES] == [
        "additional-handling-minimum", "usps-one-cubic-foot", "tariff-additional-handling-minimum"]


@pytest.mark.parametrize("example", EXAMPLES, ids=[example["name"] for example in EXAMPLES])
def test_a_worked_example_charges_what_the_document_states(example: re.Match[str]) -> None:
    if example["language"] == "json":
        result = pack_from_dict(json.loads(example["body"]))
        assert result["unpacked_items"] == []
        charge = result["score"][1]
    else:
        scope: dict[str, Any] = {}
        exec(compile(example["body"], str(DOCUMENT), "exec"), scope)  # noqa: S102 - the repository's own document
        charge = scope["charge"]
    assert charge == int(example["charge"])
