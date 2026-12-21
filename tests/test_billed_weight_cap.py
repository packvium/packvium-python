"""`max_containers` caps the boxes the billed-weight ceiling charges.

Three 1,000 mm boxes bill past 2^63 - 1 weight ticks together (divisor 1, in mm and lb). Only
as many boxes as `max_containers` can open, so the charge is that many of the dearest boxes.
Every case is the same request as objects and as JSON, and both paths must agree.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from packvium import (Container, Dimensions, InvalidRequestError, Item, Packer, PackingConfig,
                      pack_from_dict, validate)
from packvium.pallet_overhang import OverhangLimit
from packvium.request_errors import MAX_WEIGHT_TICKS, check_request, total_billed_weight
from packvium.units import Length

Json = dict[str, Any]
ONE_BOX_TICKS = 3_628_738_960_000_000_000
BILLED = ("above_maximum", "/containers",
          "invalid_request: /containers: must bill at most 9223372036854775807 weight ticks in all "
          "across the containers the items can open")
UNLIMITED = object()


def _config(objective: str, limit: Optional[int]) -> PackingConfig:
    return PackingConfig.fast(objective=objective, dimensional_weight_divisor=1,
                              dimensional_weight_length_unit="mm", dimensional_weight_weight_unit="lb",
                              max_containers=limit)


def _objects(boxes: list[tuple[int, Any]], objective: str = "shipping_cost", limit: Optional[int] = None,
             **fields: Any):
    containers = [Container.create(f"box-{index}", Dimensions.mm(side, side, side),
                                   quantity=None if stock is UNLIMITED else stock, **fields)
                  for index, (side, stock) in enumerate(boxes)]
    return lambda: Packer(_config(objective, limit)).pack(
        [Item.create("cube", Dimensions.mm(100, 100, 100), quantity=3, weight="1000")], containers)


def _json(boxes: list[tuple[int, Any]], objective: str = "shipping_cost", limit: Optional[int] = None,
          **fields: Any) -> Json:
    containers = []
    for index, (side, stock) in enumerate(boxes):
        entry: Json = {"id": f"box-{index}", "inner_dimensions": dict.fromkeys(("length", "width", "height"), str(side))}
        if stock is not UNLIMITED:
            entry["quantity"] = stock
        containers.append(entry)
    configuration: Json = {"solver_profile": "fast", "objective": objective, "dimensional_weight_divisor": 1,
                           "dimensional_weight_length_unit": "mm", "dimensional_weight_weight_unit": "lb",
                           "max_containers": limit}
    return {"items": [{"id": "cube", "quantity": 3, "weight": "1000",
                       "dimensions": dict.fromkeys(("length", "width", "height"), "100")}],
            "containers": containers, "configuration": configuration}


def _refusals(boxes: list[tuple[int, Any]], objective: str, limit: Optional[int]):
    with pytest.raises(InvalidRequestError) as from_json:
        check_request(_json(boxes, objective, limit))
    with pytest.raises(InvalidRequestError) as from_objects:
        _objects(boxes, objective, limit)()
    return from_json.value, from_objects.value


def _landed(document: Json) -> Json:
    for entry in document["containers"]:
        entry["rate_table"] = {"weight_brackets_g": [1000, 500_000_000_000], "prices_minor": [500, 900]}
    return document


@pytest.mark.parametrize("limit", [1, 2])
def test_a_limit_below_the_boxes_the_stock_could_open_is_admitted_and_its_answer_validates(limit: int) -> None:
    """Before this was refused, though only `limit` boxes can ever open."""
    document = _json([(1000, 3)], limit=limit)
    check_request(document)
    result = pack_from_dict(document)
    assert validate(document, result) == []
    assert (len(result["containers"]), result["score"][1]) == (1, ONE_BOX_TICKS)


def test_the_object_path_admits_the_same_limits() -> None:
    for limit in (1, 2):
        _objects([(1000, 3)], limit=limit)()


@pytest.mark.parametrize("limit", [1, 2])
def test_lowest_landed_cost_admits_the_same_limits(limit: int) -> None:
    document = _landed(_json([(1000, 3)], "lowest_landed_cost", limit))
    check_request(document)
    assert validate(document, pack_from_dict(document)) == []


@pytest.mark.parametrize("objective", ["shipping_cost", "lowest_landed_cost"])
@pytest.mark.parametrize("limit", [3, 5, None], ids=["equal", "above-the-stock", "null"])
def test_a_limit_that_lets_three_boxes_open_is_still_refused_on_both_paths(objective: str, limit: Optional[int]) -> None:
    from_json, from_objects = _refusals([(1000, 3)], objective, limit)
    for error in (from_json, from_objects):
        assert (error.reason, error.field, str(error)) == BILLED


def test_unlimited_stock_is_charged_only_up_to_the_limit() -> None:
    check_request(_json([(1000, UNLIMITED)], limit=1))
    _objects([(1000, UNLIMITED)], limit=1)()
    for limit in (3, None):
        for error in _refusals([(1000, UNLIMITED)], "shipping_cost", limit):
            assert (error.field, str(error)) == BILLED[1:]


def test_the_dearest_types_are_charged_first_whatever_the_catalogue_order() -> None:
    # A 1,300 mm box bills about 7.97e18 ticks, a 1,000 mm box 3.63e18, a 2,000 mm box past the ceiling.
    for order in ([(1300, 1), (1000, 3)], [(1000, 3), (1300, 1)]):
        check_request(_json(order, limit=1))
        _objects(order, limit=1)()
        for error in _refusals(order, "shipping_cost", 2):
            assert (error.field, str(error)) == BILLED[1:]
    for error in _refusals([(1000, 3), (2000, 1)], "shipping_cost", 1):
        assert (error.field, str(error)) == BILLED[1:]


def test_a_single_box_over_the_ceiling_is_refused_whatever_the_limit() -> None:
    for error in _refusals([(2000, 3)], "shipping_cost", 1):
        assert (error.field, str(error)) == BILLED[1:]


def test_item_weight_outer_size_and_overhang_still_count_under_a_limit() -> None:
    document = _json([(1300, 1)], limit=1)
    document["items"][0]["weight"] = {"value": str(5 * 10**17), "unit": "ticks"}
    with pytest.raises(InvalidRequestError) as heavy:
        check_request(document)
    assert (heavy.value.field, str(heavy.value)) == BILLED[1:]
    document = _json([(1000, 3)], limit=1)
    document["containers"][0]["outer_dimensions"] = dict.fromkeys(("length", "width", "height"), "1400")
    with pytest.raises(InvalidRequestError):
        check_request(document)
    for fields in ({"outer_dimensions": Dimensions.mm(1400, 1400, 1400)},
                   {"pallet_overhang_limit": OverhangLimit(Length.mm(300), Length.mm(300))}):
        with pytest.raises(InvalidRequestError) as raised:
            _objects([(1000, 3)], limit=1, **fields)()
        assert (raised.value.field, str(raised.value)) == BILLED[1:]


def test_the_total_is_the_dearest_boxes_up_to_the_cap_at_the_exact_boundary() -> None:
    """The sum stops at the ceiling itself: one tick more is refused, the ceiling is admitted."""
    total_billed_weight(3, 0, [(3, MAX_WEIGHT_TICKS // 2)], 2)
    total_billed_weight(3, 0, [(None, MAX_WEIGHT_TICKS)], 1)
    with pytest.raises(InvalidRequestError):
        total_billed_weight(3, 1, [(None, MAX_WEIGHT_TICKS)], 1)
    with pytest.raises(InvalidRequestError):
        total_billed_weight(3, 0, [(3, MAX_WEIGHT_TICKS // 2 + 1)], 2)
    with pytest.raises(InvalidRequestError):
        total_billed_weight(3, 0, [(3, MAX_WEIGHT_TICKS // 2 + 1)], None)
