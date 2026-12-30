"""The request schema's rules, applied to a request built from objects.

`check_request` walks a JSON request; `Packer.pack` takes objects, whose own constructors already
refuse most of the same values but cannot know where in a request they will sit. This walks the
objects in the JSON rules' order -- currency, configuration, items, item ids, containers,
container ids, fixed placements -- with the same primitives, so a value the JSON path refuses is refused here with the same reason
and the same RFC 6901 field. Only rules `check_request` also applies are checked, so on the JSON
path, which runs `check_request` first, this never refuses anything.

Unordered sets (accepted stacking groups, tag limits) are walked in code-point order: a set has
no order of its own, and hash order must not decide which value an error names. O(size of the
request).
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from ._canonical_json import MAX_EXACT_MAGNITUDE, json_integer, json_spelling
from .config import PackingConfig
from .fixed_placements import FixedPlacementError, orientation_rule, require_orientation, require_placement_id
from .flat_bag import DEFORMABLE_BOUNDARY_KINDS
from .geometry import Point, Rotation, ShapeType
from .made_to_measure import MadeToMeasure, as_triple, box_cost_minor_for, box_tare_ticks
from .models import Container, FixedPlacement, Item, RateTable
from .request_errors import (BAG_EXCLUSIONS, BILLING_OBJECTIVES, billable_box, dimensional_weight_ticks, ITEM_TAG_LISTS, InvalidRequestError, _integer, _one_of,
                             _ratio, _set_beside_a_bag, _stacking_group_name, box_ticks,
                             currency_code, length_ticks, pallet_frame, pointer, pointer_join,
                             rate_table_currency, top_bracket_landed, top_bracket_landed_minor,
                             total_billed_weight, total_item_units, total_money_minor, total_weight_ticks,
                             weight_ticks)

#: (JSON name, PackingConfig attribute, floor), in `check_request`'s order.
_CONFIGURATION_INTEGERS = (("time_limit_ms", "time_limit_ms", 1), ("alternatives", "top_k", 1),
                           ("max_containers", "max_containers", 1),
                           ("exact_item_limit", "exact_item_limit", 1),
                           ("multi_start_orders", "multi_start_orders", 1),
                           ("max_candidates_per_item", "max_candidates_per_item", 1),
                           ("max_candidate_points", "max_candidate_points", 16),
                           ("container_plan_beam_width", "container_plan_beam_width", 1),
                           ("container_plan_node_limit", "container_plan_node_limit", 1),
                           ("dimensional_weight_divisor", "dimensional_weight_divisor", 1),
                           ("seed", "seed", -MAX_EXACT_MAGNITUDE))
_EFFORT_LIMITS = ("max_candidates_evaluated", "max_placement_attempts", "max_search_nodes",
                  "max_restarts")


def check_objects(items: Sequence[Item], containers: Sequence[Container], config: PackingConfig,
                  fixed_placements: Sequence[FixedPlacement] = (), currency: Optional[str] = None) -> None:
    """Refuse the request with its first violation, or return."""
    if currency is not None:
        currency_code(currency, "/currency")
    _check_configuration(config)
    for index, item in enumerate(items):
        _check_item(item, pointer("items", index))
    _require_unique_ids(items, "items")
    for index, container in enumerate(containers):
        _check_container(container, pointer("containers", index), currency)
    _require_unique_ids(containers, "containers")
    _check_routes_beside_pallets(items, containers)
    total_weight_ticks(((item.weight.ticks, item.quantity) for item in items),
                       (_heaviest_tare(container) for container in containers))
    total_money_minor(sum(item.quantity for item in items),
                      (_container_money(container) for container in containers))
    total_item_units(item.quantity for item in items)
    _check_billed_weight(items, containers, config)
    hull_types = frozenset(item.id for item in items if item.shape_type is ShapeType.CONVEX_HULL)
    for index, placement in enumerate(fixed_placements):
        _check_fixed_placement(placement, f"fixed_placements[{index}]", pointer("fixed_placements", index),
                               hull_types)


def _check_billed_weight(items: Sequence[Item], containers: Sequence[Container], config: PackingConfig) -> None:
    divisor = config.dimensional_weight_divisor
    if config.objective not in BILLING_OBJECTIVES or divisor is None:
        return

    def billed(container: Container) -> tuple[Optional[int], int]:
        limit = container.pallet_overhang_limit
        overhang = (0, 0) if limit is None else (limit.length.ticks, limit.width.ticks)
        outer = container.outer_dimensions
        box = billable_box(as_triple(container.inner_dimensions), None if outer is None else as_triple(outer),
                           overhang)
        return (container.quantity,
                dimensional_weight_ticks(box, divisor, config.dimensional_weight_length_unit,
                                         config.dimensional_weight_weight_unit)
                + _heaviest_tare(container))

    total_billed_weight(sum(item.quantity for item in items),
                        sum(item.weight.ticks * item.quantity for item in items),
                        (billed(container) for container in containers),
                        config.max_containers)


def _heaviest_tare(container: Container) -> int:
    """The declared tare, or with a machine its largest box's, as the JSON rules read it."""
    declared, machine = container.tare_weight.ticks, container.made_to_measure
    return declared if machine is None else box_tare_ticks(machine, declared, as_triple(container.inner_dimensions))


def _container_money(container: Container) -> tuple[Optional[int], int, int]:
    cost = (container.cost_minor if container.made_to_measure is None
            else box_cost_minor_for(container.made_to_measure.cost_per_square_metre_minor,
                                    container.cost_minor, as_triple(container.inner_dimensions)))
    table = container.rate_table
    landed = 0 if table is None else top_bracket_landed_minor(
        table.prices_minor, table.minimum_charge_minor, table.fuel_surcharge_permille)
    return (container.quantity, cost, landed)


def _check_routes_beside_pallets(items: Sequence[Item], containers: Sequence[Container]) -> None:
    """A routed item beside a pallet that allows overhang: the JSON path refuses it
    as `container.pallet_overhang_limit+item.stop_index`, this one at the first routed item."""
    if not any(container.pallet_overhang_limit is not None for container in containers):
        return
    for index, item in enumerate(items):
        if item.stop_index is not None:
            raise InvalidRequestError("not_allowed", pointer_join(pointer("items", index), "stop_index"),
                                      "cannot be combined with pallet_overhang_limit")


def _check_configuration(config: PackingConfig) -> None:
    # `objective` is not checked here: an unknown one keeps its own, older error on this path,
    # `UnknownObjectiveError`, raised when the objective is resolved.
    where = "/configuration"
    for name, attribute, minimum in _CONFIGURATION_INTEGERS:
        _optional(getattr(config, attribute), pointer_join(where, name), minimum)
    length_ticks(config.clearance.ticks, pointer_join(where, "clearance"))
    _ratio(config.minimum_support_ratio, pointer_join(where, "minimum_support_ratio"))
    if config.effort_budget is not None:
        budget = pointer_join(where, "effort_budget")
        for name in _EFFORT_LIMITS:
            _optional(getattr(config.effort_budget, name), pointer_join(budget, name), 1)


def _check_item(item: Item, where: str) -> None:
    _string_id(item.id, where)
    _integer(item.quantity, pointer_join(where, "quantity"), 1)
    box_ticks(as_triple(item.dimensions), pointer_join(where, "dimensions"))
    if item.nesting_height is not None:
        length_ticks(item.nesting_height.ticks, pointer_join(where, "nesting_height"))
    _weights(item, where, ("weight", "max_top_load"))
    _optional(item.max_stacked_items, pointer_join(where, "max_stacked_items"), 1)
    _optional(item.stop_index, pointer_join(where, "stop_index"), 0)
    _optional(item.value, pointer_join(where, "value"), 0)
    _optional(item.max_compression_pressure_kpa, pointer_join(where, "max_compression_pressure_kpa"), 0)
    _ratio(item.minimum_support_ratio, pointer_join(where, "minimum_support_ratio"))
    if item.stacking_group is not None:
        _stacking_group_name(item.stacking_group, pointer_join(where, "stacking_group"))
    accepted = pointer_join(where, "accepts_stacking_groups")
    for index, name in enumerate(_code_point_order(item.accepts_stacking_groups)):
        _stacking_group_name(name, pointer_join(accepted, index))
    for name in ITEM_TAG_LISTS:
        _tag_set(getattr(item, name), pointer_join(where, name))


def _check_container(container: Container, where: str, currency: Optional[str]) -> None:
    _string_id(container.id, where)
    _optional(container.quantity, pointer_join(where, "quantity"), 1)
    box_ticks(as_triple(container.inner_dimensions), pointer_join(where, "inner_dimensions"))
    if container.outer_dimensions is not None:
        box_ticks(as_triple(container.outer_dimensions), pointer_join(where, "outer_dimensions"))
    _weights(container, where, ("tare_weight", "max_payload", "max_stack_density"))
    _optional(container.max_items, pointer_join(where, "max_items"), 1)
    _integer(container.cost_minor, pointer_join(where, "cost_minor"), 0)
    _ratio(container.void_fill_reserve_ratio, pointer_join(where, "void_fill_reserve_ratio"))
    limits = pointer_join(where, "tag_limits")
    for tag in _code_point_order(container.tag_limits):
        _integer(container.tag_limits[tag], pointer_join(limits, tag), 1)
    _tag_set(container.tags, pointer_join(where, "tags"))
    if container.rate_table is not None:
        _check_rate_table(container.rate_table, pointer_join(where, "rate_table"), currency)
    if container.deformable_boundary is not None:
        _check_flat_bag(container, where)
    if container.made_to_measure is not None:
        _check_made_to_measure(container, container.made_to_measure, where)
    if container.pallet_overhang_limit is not None:
        limit = container.pallet_overhang_limit
        field = pointer_join(where, "pallet_overhang_limit")
        for axis in ("length", "width"):
            length_ticks(getattr(limit, axis).ticks, pointer_join(field, axis))
        pallet_frame(as_triple(container.inner_dimensions), limit.length.ticks, limit.width.ticks, field)


def _weights(holder: object, where: str, names: Sequence[str]) -> None:
    for name in names:
        weight = getattr(holder, name)
        if weight is not None:
            weight_ticks(weight.ticks, pointer_join(where, name))


def _check_rate_table(table: RateTable, where: str, currency: Optional[str]) -> None:
    for name, minimum in (("weight_brackets_g", 1), ("prices_minor", 0)):
        for index, value in enumerate(getattr(table, name)):
            _integer(value, pointer_join(where, name, index), minimum)
    _integer(table.minimum_charge_minor, pointer_join(where, "minimum_charge_minor"), 0)
    _integer(table.fuel_surcharge_permille, pointer_join(where, "fuel_surcharge_permille"), 0)
    if table.currency is not None:
        rate_table_currency(table.currency, pointer_join(where, "currency"), currency)
    top_bracket_landed(table.prices_minor, table.minimum_charge_minor, table.fuel_surcharge_permille, where)


def _check_flat_bag(container: Container, where: str) -> None:
    _one_of(container.deformable_boundary, pointer_join(where, "deformable_boundary", "kind"),
            DEFORMABLE_BOUNDARY_KINDS)
    for name in BAG_EXCLUSIONS:
        if _set_beside_a_bag(name, _as_json_value(getattr(container, name))):
            raise InvalidRequestError("not_allowed", pointer_join(where, name),
                                      "cannot be combined with deformable_boundary")


def _check_made_to_measure(container: Container, machine: MadeToMeasure, where: str) -> None:
    field = pointer_join(where, "made_to_measure")
    price = pointer_join(field, "cost_per_square_metre_minor")
    for name in ("minimum", "increment", "outer_allowance"):
        box_ticks(getattr(machine, name), pointer_join(field, name))
    _integer(machine.cost_per_square_metre_minor, price, 0)
    weight_ticks(machine.tare_per_square_metre, pointer_join(field, "tare_per_square_metre"))
    if container.outer_dimensions is not None:
        raise InvalidRequestError("not_allowed", pointer_join(where, "outer_dimensions"),
                                  "cannot be combined with made_to_measure")
    largest = box_cost_minor_for(machine.cost_per_square_metre_minor, container.cost_minor,
                                 as_triple(container.inner_dimensions))
    if largest > MAX_EXACT_MAGNITUDE:
        raise InvalidRequestError("invalid_value", price, f"prices the largest box above {MAX_EXACT_MAGNITUDE}")


def _check_fixed_placement(placement: FixedPlacement, where: str, field: str,
                           hull_types: frozenset[str]) -> None:
    """`fixed_placements.require_fixed_placement_shapes`' rules that an object can break, in its
    order and with its refusal; whether the set can hold is `admit_fixed_placements`' to say."""
    for name, value in (("item_type", placement.item_id), ("container_type", placement.container_id)):
        if not isinstance(value, str) or not value:
            raise _malformed_placement(f"{where}.{name} is a non-empty string", pointer_join(field, name))
    if not isinstance(placement.rotation, Rotation):
        raise _malformed_placement(f"{where}.orientation {orientation_rule()}", pointer_join(field, "orientation"))
    require_orientation(placement.rotation.value, placement.item_id in hull_types, where,
                        pointer_join(field, "orientation"))
    instance = json_integer(placement.container_instance)
    if instance is None or instance < 1:
        raise _malformed_placement(f"{where}.container_instance counts from 1",
                                   pointer_join(field, "container_instance"))
    position = pointer_join(field, "position")
    if not isinstance(placement.position, Point):
        raise _malformed_placement(f"{where}.position is a point object", position)
    for axis in ("x", "y", "z"):
        # A point holds ticks, so its coordinate is a measure only as an integer; `Point`
        # itself already refuses a negative one.
        value = getattr(placement.position, axis)
        if isinstance(value, bool) or not isinstance(value, int):
            raise _malformed_placement(f"{where}.position.{axis} is a measure", pointer_join(position, axis))
    require_placement_id(placement.placement_id, f"{placement.container_id}#{instance}", placement.position,
                         placement.item_id, placement.rotation.value, where, field)


def _malformed_placement(detail: str, field: str) -> FixedPlacementError:
    return FixedPlacementError(detail, "malformed", field)


def _string_id(identifier: Any, where: str) -> None:
    if not isinstance(identifier, str):
        raise InvalidRequestError("wrong_type", pointer_join(where, "id"), "must be a string")


def _require_unique_ids(entries: Sequence[Item] | Sequence[Container], key: str) -> None:
    """The later of two equal ids is named, as on the JSON path."""
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if entry.id in seen:
            raise InvalidRequestError("duplicate_id", pointer(key, index, "id"),
                                      f"repeats the id {json_spelling(entry.id)}")
        seen.add(entry.id)


def _tag_set(tags: Iterable[Any], field: str) -> None:
    """Each tag a string, as the JSON rule holds a tag list (F-2); walked in code-point order."""
    for index, tag in enumerate(_code_point_order(tags)):
        if not isinstance(tag, str):
            raise InvalidRequestError("wrong_type", pointer_join(field, index), "must be a string")


def _optional(value: Optional[int], field: str, minimum: int) -> None:
    if value is not None:
        _integer(value, field, minimum)


def _code_point_order(values: Iterable[Any]) -> list[Any]:
    """Strings in code-point order; anything mistyped after them, so it is still checked and
    sorting a mixed set cannot fail."""
    return sorted(values, key=lambda value: (not isinstance(value, str), value if isinstance(value, str) else repr(value)))


def _as_json_value(value: Any) -> Any:
    """An empty tuple is how an object leaves a list field out; JSON leaves it absent."""
    return None if value == () else value
