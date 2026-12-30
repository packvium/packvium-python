"""An order the effort budget cut while choosing among boxes is finished.

The search spends its budget comparing container types, so units used to be left behind that a
few more placements would ship. The finishing step gets the budget once more, never touches an
answer that is whole, and never lifts a reported counter past its limit.
"""
from __future__ import annotations

import pytest

from packvium.result_validation import validate
from packvium.serialization import pack_from_dict

BUDGET = 200


def request(profile: str = "fast", budget: int = BUDGET, **configuration: object) -> dict:
    sizes = {"book": (3, "180", "130", "40"), "mug": (3, "110", "100", "90"), "lamp": (2, "190", "110", "100")}
    return {
        "units": {"length": "mm"},
        "configuration": {"solver_profile": profile, "time_limit_ms": 60_000,
                          "effort_budget": {"max_search_nodes": budget}, **configuration},
        "items": [{"id": name, "quantity": quantity,
                   "dimensions": {"length": length, "width": width, "height": height}}
                  for name, (quantity, length, width, height) in sizes.items()],
        "containers": [{"id": f"box-{index:02d}", "quantity": 4,
                        "inner_dimensions": {"length": str(200 + 6 * index), "width": str(160 + 4 * index),
                                             "height": str(120 + 3 * index)}} for index in range(40)],
    }


def placed(result: dict) -> list[int]:
    return [len(container["placements"]) for container in result["containers"]]


@pytest.mark.parametrize("profile", ["fast", "balanced", "quality"])
def test_a_budget_spent_choosing_a_box_leaves_no_unit_behind(profile):
    payload = request(profile)
    result = pack_from_dict(payload)

    assert result["unpacked_items"] == []
    assert sum(placed(result)) == 8
    assert validate(payload, result) == []


@pytest.mark.parametrize("profile", ["fast", "quality"])
def test_the_answer_still_says_the_budget_stopped_it_and_no_counter_passes_its_limit(profile):
    algorithm = pack_from_dict(request(profile))["algorithm"]

    assert algorithm["effort_limit_reached"] is True
    assert algorithm["metrics"]["search_nodes_expanded"] <= BUDGET


def test_two_runs_finish_the_order_the_same_way():
    first, second = (pack_from_dict(request("quality")) for _ in range(2))
    assert first["containers"] == second["containers"]


def test_a_box_count_limit_stops_the_finishing_step():
    result = pack_from_dict(request(max_containers=1))

    assert len(result["containers"]) == 1
    assert {unit["reason"] for unit in result["unpacked_items"]} == {"effort_limit"}


def test_no_box_is_opened_past_its_stock():
    payload = request()
    for container in payload["containers"]:
        container["quantity"] = 1
    result = pack_from_dict(payload)
    opened = [container["container_type"] for container in result["containers"]]

    assert result["unpacked_items"] == []
    assert len(set(opened)) == len(opened)


def test_a_budget_that_stops_mid_box_does_not_open_a_second_one():
    payload = request(budget=5)
    payload["containers"] = [{"id": "crate", "inner_dimensions": {"length": "900", "width": "900", "height": "900"}}]
    result = pack_from_dict(payload)

    # The crate still has room. The step refills it first, and its own five nodes end there.
    assert len(result["containers"]) == 1
    assert result["unpacked_items"] != []


def test_a_box_its_rate_table_cannot_price_is_not_opened():
    # Opening it would end in a refusal where the cut answer was shippable.
    result = pack_from_dict({
        "units": {"length": "mm"},
        "configuration": {"solver_profile": "fast", "time_limit_ms": 60_000,
                          "effort_budget": {"max_search_nodes": 3},
                          "objective": "lowest_landed_cost", "dimensional_weight_divisor": 139},
        "items": [
            {"id": "sleeve", "quantity": 5, "dimensions": {"length": "37", "width": "99", "height": "44"},
             "weight": {"value": "200", "unit": "g"}},
            {"id": "case", "quantity": 3, "dimensions": {"length": "163", "width": "210", "height": "90"},
             "weight": {"value": "200", "unit": "g"}, "allowed_rotations": ["LWH", "WLH"]},
        ],
        "containers": [
            {"id": "low-tariff", "quantity": 4,
             "inner_dimensions": {"length": "380", "width": "254", "height": "313"},
             "rate_table": {"weight_brackets_g": [1500, 3000], "prices_minor": [386, 1039]}},
            {"id": "small", "inner_dimensions": {"length": "166", "width": "177", "height": "195"},
             "rate_table": {"weight_brackets_g": [3000, 6000], "prices_minor": [620, 1455]}},
        ],
    })

    assert "low-tariff" not in {container["container_type"] for container in result["containers"]}
    assert result["unpacked_items"]


def test_an_item_that_fits_no_box_stays_explained_and_the_rest_ship():
    payload = request()
    payload["items"].append({"id": "mast", "quantity": 1,
                             "dimensions": {"length": "5000", "width": "10", "height": "10"}})
    result = pack_from_dict(payload)

    assert [(unit["item_id"], unit["reason"]) for unit in result["unpacked_items"]] == [
        ("mast#1", "no_compatible_container_dimensions")]
