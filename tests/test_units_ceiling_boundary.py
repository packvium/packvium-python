"""The 1,000,000-unit ceiling, checked at admission and never by expanding units.

The units rule reads quantities only: O(i) for i item rows, one running total. Nothing here packs
a million units; the tests that admit a request stop at `check_request` / `check_objects`, and the
tests that refuse prove the refusal comes before any `Item.instances()` call.
"""

from __future__ import annotations

from typing import Any

import pytest

from packvium import Container, Dimensions, InvalidRequestError, Item, Packer, PackingConfig, pack_from_dict
from packvium.models import Item as ModelItem
from packvium.request_errors import MAX_ITEM_UNITS, check_request, total_item_units
from packvium.request_objects import check_objects

Json = dict[str, Any]
REFUSED = ("above_maximum", "/items", "invalid_request: /items: must hold at most 1000000 units in all")


def _document(*quantities: int) -> Json:
    return {
        "items": [{"id": f"cube-{index}", "quantity": quantity, "weight": "1000",
                   "dimensions": dict.fromkeys(("length", "width", "height"), "100")}
                  for index, quantity in enumerate(quantities)],
        "containers": [{"id": "box", "inner_dimensions": dict.fromkeys(("length", "width", "height"), "200")}],
        "configuration": {"solver_profile": "fast"},
    }


def _lines(total: int, count: int) -> tuple[int, ...]:
    first, rest = divmod(total, count)
    return tuple(first + (1 if index < rest else 0) for index in range(count))


def _objects(*quantities: int) -> tuple[list[Item], list[Container]]:
    return ([Item.create(f"cube-{index}", Dimensions.mm(100, 100, 100), quantity=quantity)
             for index, quantity in enumerate(quantities)],
            [Container.create("box", Dimensions.mm(200, 200, 200))])


@pytest.fixture
def no_expansion(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Fails the test if any item is expanded into instances, and counts the attempts."""
    calls: list[int] = []

    def forbidden(self: ModelItem) -> Any:
        calls.append(self.quantity)
        raise AssertionError("an item was expanded into instances")

    monkeypatch.setattr(ModelItem, "instances", forbidden)
    return calls


@pytest.mark.parametrize("lines", [1, 2, 3])
@pytest.mark.parametrize("total", [MAX_ITEM_UNITS - 1, MAX_ITEM_UNITS])
def test_a_total_at_or_below_the_ceiling_is_admitted_on_both_paths(total: int, lines: int, no_expansion: list[int]) -> None:
    quantities = _lines(total, lines)
    check_request(_document(*quantities))
    items, containers = _objects(*quantities)
    check_objects(items, containers, PackingConfig.fast(), (), None)
    assert no_expansion == []


@pytest.mark.parametrize("lines", [1, 2, 3])
def test_a_total_one_past_the_ceiling_is_refused_on_both_paths_before_expansion(lines: int, no_expansion: list[int]) -> None:
    quantities = _lines(MAX_ITEM_UNITS + 1, lines)
    with pytest.raises(InvalidRequestError) as from_json:
        pack_from_dict(_document(*quantities))
    items, containers = _objects(*quantities)
    with pytest.raises(InvalidRequestError) as from_objects:
        Packer(PackingConfig.fast()).pack(items, containers)
    for error in (from_json.value, from_objects.value):
        assert (error.code, error.reason, error.field, str(error)) == ("invalid_request", *REFUSED)
    assert no_expansion == []


def test_the_v1_13_0_pair_that_was_admitted_is_refused_at_items() -> None:
    """600,000 + 400,001 units passed admission in 1.13.0 and is refused from 1.14.0."""
    with pytest.raises(InvalidRequestError) as raised:
        check_request(_document(600_000, 400_001))
    assert (raised.value.reason, raised.value.field) == REFUSED[:2]


def test_the_scan_stops_at_the_first_row_that_passes_the_ceiling() -> None:
    """O(i) time and one accumulator: the rows after the one that tips it are never read."""
    seen: list[int] = []

    def rows():
        for quantity in (600_000, 400_001, 1, 1):
            seen.append(quantity)
            yield quantity

    with pytest.raises(InvalidRequestError):
        total_item_units(rows())
    assert seen == [600_000, 400_001]


def test_the_units_ceiling_follows_the_total_weight_and_precedes_the_billed_weight() -> None:
    """The documented order: the total weight and the money (/items, /containers) come before the
    units ceiling, which comes before the billed weight (/containers)."""
    heavy = _document(600_000, 400_001)
    heavy["items"][0]["weight"] = {"value": str(2**62), "unit": "ticks"}
    heavy["items"][1]["weight"] = {"value": str(2**62), "unit": "ticks"}
    with pytest.raises(InvalidRequestError) as raised:
        check_request(heavy)
    assert (raised.value.field, str(raised.value).split(": ", 2)[2]) == (
        "/items", "must weigh at most 9223372036854775807 ticks in all, with the heaviest tare")
    over_units = _document(600_000, 400_001)
    over_units["containers"][0].update(quantity=1, inner_dimensions=dict.fromkeys(("length", "width", "height"), "2000"))
    over_units["configuration"].update(objective="shipping_cost", dimensional_weight_divisor=1,
                                       dimensional_weight_length_unit="mm", dimensional_weight_weight_unit="lb")
    with pytest.raises(InvalidRequestError) as raised:
        check_request(over_units)
    assert (raised.value.field, str(raised.value)) == REFUSED[1:]
