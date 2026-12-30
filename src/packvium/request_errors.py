"""Structured request errors: one type, a closed reason, and the JSON Pointer of the bad value.

A caller who sends a malformed request needs to know which value is wrong and why, in a form a
program can branch on. A bare `ValueError("item quantity must be positive")` answers neither
question without parsing prose, and four engines phrase the prose four ways. So every request
error is an `InvalidRequestError` with:

- `code`: `invalid_request` (subclasses such as `FixedPlacementError` name their own);
- `reason`: one of `REASONS`, a closed set shared by all four engines;
- `field`: an RFC 6901 JSON Pointer to the offending value (`/items/0/quantity`), or `""` for the
  request as a whole;
- `detail`: the fixed text for the reason, so the message is identical in every engine.

`check_request` walks the schema's rules over the raw JSON before any model is built, and the
first violation wins, in a fixed order every engine follows: units, output, currency,
configuration, items, containers. The floors are the ones the request schema declares, and a cross-engine suite
holds all four engines to the same reason, field and message.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, Set, Tuple, Type

from ._canonical_json import MAX_EXACT_MAGNITUDE, json_field, json_integer, json_spelling
from ._request_error import InvalidRequestError
from .flat_bag import BAG_ORIENTATIONS, DEFORMABLE_BOUNDARY_KINDS, GUSSETED_BAG, STANDING
from .units import LENGTH_UNIT_CODES, WEIGHT_UNIT_CODES, Length, ParsedMeasures, Weight, _unit_key
from .made_to_measure import box_cost_minor_for, box_tare_ticks_for
from .orientations import CODES, UPRIGHT_CODES, SIGNED_CODE_NEEDS_A_HULL, refusal_reason, vocabulary
from .bounds import MAX_BOUND_SUM
from .hull import MAXIMUM_HULL_VERTICES

REASONS = ("missing_field", "wrong_type", "below_minimum", "above_maximum", "negative_measure",
           "invalid_unit", "duplicate_id", "not_allowed", "invalid_value")

SOLVER_PROFILES = ("fast", "balanced", "quality", "exact_small")
OBJECTIVES = ("default", "lowest_cost", "shipping_cost", "lowest_landed_cost", "open_dimension_height", "maximum_value",
              "maximum_volume")
ACCESS_DIRECTIONS = ("+x", "-x", "+y", "-y", "+z", "-z")
#: The schema's closed vocabularies, each refused as `not_allowed` like the two above.
SOLVERS = ("grid", "extreme_points", "homogeneous_blocks", "layer", "maximal_spaces", "exact_small")
#: All 24 proper rotations in table order (1.10); the 18 signed ones need a `convex_hull`.
ROTATIONS = CODES
LENGTH_UNITS = LENGTH_UNIT_CODES
WEIGHT_UNITS = WEIGHT_UNIT_CODES
GROUND_CONTACT_RULES = ("free", "covered", "single", "multiple")
SHAPE_TYPES = ("rigid_cuboid", "convex_hull", "compressible")
#: The admission ceiling every engine refuses past. A length is a tick count
#: every engine holds exactly, JavaScript's `Number` included; a box encloses no more than the
#: bound path can sum, so `volume x 10^6` stays inside Rust's `i128`.
MAX_LENGTH_TICKS = MAX_EXACT_MAGNITUDE
MAX_VOLUME_TICKS3 = MAX_BOUND_SUM
#: A weight, and every item's weight times its quantity plus the heaviest tare, fit a signed
#: 64-bit integer, which is how Rust and PHP add a container's payload (R19-01).
MAX_WEIGHT_TICKS = 2**63 - 1
#: Every engine solves one instance per unit and lists each unpacked one, so the request's units
#: in all are capped where every engine can still answer (owner decision, 2026-12-16).
MAX_ITEM_UNITS = 1_000_000


def pointer(*parts: Any) -> str:
    """The RFC 6901 pointer to a value, escaping `~` and `/` in keys."""
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


# ------------------------------------------------------------------------------ primitives


def _integer(value: Any, field: str, minimum: int) -> None:
    number = json_integer(value)
    if number is None:
        _refuse_non_integer(value, field, minimum)
    if number < minimum:
        raise InvalidRequestError("below_minimum", field, f"must be at least {minimum}")


def _refuse_non_integer(value: Any, field: str, minimum: int) -> None:
    """A whole number past 2^53 - 1 is out of range, not mistyped: say which way."""
    whole = not isinstance(value, bool) and (
        isinstance(value, int) or (isinstance(value, float) and value.is_integer()))
    if whole and value < minimum:
        raise InvalidRequestError("below_minimum", field, f"must be at least {minimum}")
    if whole:
        raise InvalidRequestError("above_maximum", field, f"must be at most {MAX_EXACT_MAGNITUDE}")
    raise InvalidRequestError("wrong_type", field, "must be an integer")


def _ratio(value: Any, field: str, maximum: Optional[int] = 1) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequestError("wrong_type", field, "must be a number")
    if value < 0:
        raise InvalidRequestError("below_minimum", field, "must be at least 0")
    if maximum is not None and value > maximum:
        raise InvalidRequestError("above_maximum", field, f"must be at most {maximum}")


def _boolean(value: Any, field: str) -> None:
    # Only JSON `true`/`false`: a truthiness reading would pack `"no"` as yes.
    if not isinstance(value, bool):
        raise InvalidRequestError("wrong_type", field, "must be a boolean")


def _one_of(value: Any, field: str, allowed: Sequence[str]) -> None:
    if value not in allowed:
        raise InvalidRequestError("not_allowed", field, f"must be one of {json_spelling(list(allowed))}")


def _known_fields(value: Mapping[str, Any], field: str, known: Iterable[str]) -> None:
    """The schema closes this object: a key it does not name is refused, never ignored. The
    first unknown key in code-point order is named, the order every engine can share."""
    unknown = sorted(set(value) - set(known))
    if unknown:
        raise InvalidRequestError("not_allowed", pointer_join(field, unknown[0]), "is not a known field")


def _object(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidRequestError("wrong_type", field, "must be an object")
    return value


def _list(value: Any, field: str) -> Sequence[Any]:
    if not isinstance(value, list):
        raise InvalidRequestError("wrong_type", field, "must be a list")
    return value


def _measure(value: Any, field: str, kind: Type[Length] | Type[Weight], unit: str,
             measures: ParsedMeasures) -> None:
    """A measure is an integer, a string or `{value, unit}`, and never negative; a length is
    at most `MAX_LENGTH_TICKS` and a weight at most `MAX_WEIGHT_TICKS`."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Mapping)) or (
            isinstance(value, float) and json_integer(value) is None
            and not _whole_beyond_exact(value)):
        raise InvalidRequestError("wrong_type", field, "must be a measure")
    if isinstance(value, Mapping):
        if "value" not in value:
            raise InvalidRequestError("wrong_type", field, "must be a measure")
        stated = value.get("unit", unit)
        if _unit_key(stated) not in kind._MULTIPLIERS:
            raise InvalidRequestError("invalid_unit", field, f"has an unknown unit {json_spelling(stated)}")
    amount = value["value"] if isinstance(value, Mapping) else value
    if kind is Length and _whole_beyond_exact(amount):
        # Past 2^53 - 1 a JSON number is the same whole number to every engine however its
        # parser stored it, and its ticks are past the ceiling in every unit.
        if amount < 0:
            raise InvalidRequestError("negative_measure", field, "cannot be negative")
        raise InvalidRequestError("above_maximum", field, f"must be at most {MAX_LENGTH_TICKS} ticks")
    if kind is Weight and _whole_beyond_exact(amount):
        # Past 2^53 - 1 JavaScript has already rounded a JSON number before it reads it, so a
        # weight that large is written as a string, which every engine reads exactly.
        if amount < 0:
            raise InvalidRequestError("negative_measure", field, "cannot be negative")
        raise InvalidRequestError("invalid_value", field,
                                  f"must be written as a string past {MAX_EXACT_MAGNITUDE}")
    try:
        ticks = measures.read(kind, value, unit).ticks
    except (ValueError, TypeError, ArithmeticError) as error:
        if "cannot be negative" in str(error):
            raise InvalidRequestError("negative_measure", field, "cannot be negative") from error
        raise InvalidRequestError("wrong_type", field, "must be a measure") from error
    if kind is Length:
        length_ticks(ticks, field)
    else:
        weight_ticks(ticks, field)


def _whole_beyond_exact(value: Any) -> bool:
    whole = not isinstance(value, bool) and (
        isinstance(value, int) or (isinstance(value, float) and value.is_integer()))
    return whole and abs(value) > MAX_EXACT_MAGNITUDE


# ------------------------------------------------------------------------------ the rules


_CONFIGURATION_INTEGERS = (("time_limit_ms", 1), ("alternatives", 1), ("max_containers", 1),
                           ("exact_item_limit", 1), ("multi_start_orders", 1),
                           ("max_candidates_per_item", 1), ("max_candidate_points", 16),
                           ("container_plan_beam_width", 1), ("container_plan_node_limit", 1),
                           ("dimensional_weight_divisor", 1),
                           # D-5: a seed is any exact integer, so its floor is the range's own.
                           ("seed", -MAX_EXACT_MAGNITUDE))
_EFFORT_LIMITS = ("max_candidates_evaluated", "max_placement_attempts", "max_search_nodes",
                  "max_restarts")
#: Every key the request schema's `configuration` declares; it sets `additionalProperties: false`.
CONFIGURATION_FIELDS = ("alternatives", "clearance", "container_plan_beam_width",
                        "container_plan_node_limit", "dimensional_weight_divisor",
                        "dimensional_weight_length_unit", "dimensional_weight_weight_unit",
                        "effort_budget", "exact_item_limit", "max_candidate_points",
                        "max_candidates_per_item", "max_containers", "minimum_support_ratio",
                        "multi_start_orders", "objective", "require_placement_coordinates", "seed",
                        "solver_profile", "solvers", "time_limit_ms")
_SIDES = ("length", "width", "height")
#: The item fields the request schema types `boolean`, in schema order.
ITEM_TAG_LISTS = ("tags", "incompatible_tags", "eligible_container_tags")
ITEM_BOOLEANS = ("keep_upright", "stackable", "must_be_on_floor")


def check_request(data: Any) -> ParsedMeasures:
    """Refuse the request with its first violation, or return the measures it parsed, for
    deserialisation to read instead of parsing them again. O(size of the request)."""
    measures = ParsedMeasures()
    request = _object(data, "")
    unit = _check_units(request.get("units"))
    _check_output(request.get("output"))
    currency = request.get("currency")
    _optional(request, "currency", "", currency_code)
    _check_configuration(request.get("configuration"), unit, measures)
    items = _required_list(request, "items", "")
    for index, raw in enumerate(items):
        _check_item(raw, pointer("items", index), unit, measures)
    _require_unique_ids(items, "items")
    containers = _required_list(request, "containers", "")
    for index, raw in enumerate(containers):
        _check_container(raw, pointer("containers", index), unit, measures, currency)
    _require_unique_ids(containers, "containers")
    _total_weight(items, containers, unit, measures)
    _total_money(items, containers, unit, measures)
    total_item_units(json_integer(json_field(item, "quantity", 1)) for item in items)
    _total_billed_weight(request.get("configuration") or {}, items, containers, unit, measures)
    return measures


def _check_units(raw: Any) -> str:
    if raw is None:
        return "mm"
    units = _object(raw, "/units")
    # `{"length": "cm", "weight": "kg"}` used to read every bare weight as grams.
    _known_fields(units, "/units", ("length",))
    length = units.get("length")
    if length is None:
        return "mm"
    if _unit_key(length) not in Length._MULTIPLIERS:
        raise InvalidRequestError("invalid_unit", "/units/length",
                                  f"has an unknown unit {json_spelling(length)}")
    return length


def _check_output(raw: Any) -> None:
    if raw is None:
        return
    output = _object(raw, "/output")
    _optional(output, "length_unit", "/output", lambda v, f: _one_of(v, f, LENGTH_UNITS))
    _optional(output, "weight_unit", "/output", lambda v, f: _one_of(v, f, WEIGHT_UNITS))


def _check_configuration(raw: Any, unit: str, measures: ParsedMeasures) -> None:
    if raw is None:
        return
    configuration = _object(raw, "/configuration")
    _known_fields(configuration, "/configuration", CONFIGURATION_FIELDS)
    _optional(configuration, "solver_profile", "/configuration",
              lambda v, f: _one_of(v, f, SOLVER_PROFILES))
    _optional(configuration, "objective", "/configuration",
              lambda v, f: _one_of(v, f, OBJECTIVES))
    _optional(configuration, "solvers", "/configuration", lambda v, f: _each_one_of(v, f, SOLVERS))
    _optional(configuration, "dimensional_weight_length_unit", "/configuration",
              lambda v, f: _one_of(v, f, LENGTH_UNITS))
    _optional(configuration, "dimensional_weight_weight_unit", "/configuration",
              lambda v, f: _one_of(v, f, WEIGHT_UNITS))
    for name, minimum in _CONFIGURATION_INTEGERS:
        _optional(configuration, name, "/configuration", lambda v, f, m=minimum: _integer(v, f, m))
    _optional(configuration, "minimum_support_ratio", "/configuration", _ratio)
    _optional(configuration, "clearance", "/configuration", lambda v, f: _measure(v, f, Length, unit, measures))
    _optional(configuration, "require_placement_coordinates", "/configuration", _boolean)
    effort = configuration.get("effort_budget")
    if effort is not None:
        budget = _object(effort, "/configuration/effort_budget")
        _known_fields(budget, "/configuration/effort_budget", _EFFORT_LIMITS)
        for name in _EFFORT_LIMITS:
            _optional(budget, name, "/configuration/effort_budget", lambda v, f: _integer(v, f, 1))


def _check_item(raw: Any, where: str, unit: str, measures: ParsedMeasures) -> None:
    item = _object(raw, where)
    _required_string(item, "id", where)
    _optional(item, "quantity", where, lambda v, f: _integer(v, f, 1))
    _dimensions(_required(item, "dimensions", where), where + "/dimensions", unit, measures)
    _optional(item, "weight", where, lambda v, f: _measure(v, f, Weight, "g", measures))
    _optional(item, "max_top_load", where, lambda v, f: _measure(v, f, Weight, "g", measures))
    _optional(item, "nesting_height", where, lambda v, f: _measure(v, f, Length, unit, measures))
    _optional(item, "nesting_height", where, lambda v, f: _nesting_below_height(v, f, item, unit, measures))
    _optional(item, "max_stacked_items", where, lambda v, f: _integer(v, f, 1))
    _optional(item, "stop_index", where, lambda v, f: _integer(v, f, 0))
    _optional(item, "value", where, lambda v, f: _integer(v, f, 0))
    _optional(item, "max_compression_pressure_kpa", where, lambda v, f: _integer(v, f, 0))
    _optional(item, "minimum_support_ratio", where, _ratio)
    _optional(item, "compression_ratio", where, lambda v, f: _ratio(v, f, None))
    _optional(item, "stacking_group", where, _stacking_group_name)
    _optional(item, "accepts_stacking_groups", where, _stacking_group_names)
    _optional(item, "allowed_rotations", where, lambda v, f: _allowed_rotations(v, f, item))
    _optional(item, "ground_contact_rule", where, lambda v, f: _one_of(v, f, GROUND_CONTACT_RULES))
    _optional(item, "shape_type", where, lambda v, f: _one_of(v, f, SHAPE_TYPES))
    _optional(item, "hull_vertices", where, _hull_vertex_count)
    for name in ITEM_TAG_LISTS:
        _optional(item, name, where, _tag_list)
    for name in ITEM_BOOLEANS:
        _optional(item, name, where, _boolean)
    listed = item.get("allowed_rotations")
    if listed is not None and not any(not item.get("keep_upright") or code in UPRIGHT_CODES for code in listed):
        raise InvalidRequestError("invalid_value", pointer_join(where, "allowed_rotations"),
                                  "must allow at least one rotation after keep_upright")


def _hull_vertex_count(raw: Any, field: str) -> None:
    """Only the count: the cap exists so no per-vertex work runs on an oversized hull. O(1)."""
    if len(_list(raw, field)) > MAXIMUM_HULL_VERTICES:
        raise InvalidRequestError("above_maximum", field,
                                  f"must have at most {MAXIMUM_HULL_VERTICES} vertices")


def _allowed_rotations(raw: Any, where: str, item: Mapping[str, Any]) -> None:
    """Each code from the item's vocabulary (1.10): all 24 for a hull, the six legacy codes
    for anything else, where a signed code is a rule broken rather than an unknown word. The
    shape is read as written, so a shape no engine knows is not a hull. O(len(raw))."""
    hull = item.get("shape_type") == "convex_hull"
    for index, value in enumerate(_list(raw, where)):
        refuse_orientation(value, hull, pointer_join(where, index), InvalidRequestError)


def refuse_orientation(value: Any, hull: bool, field: str,
                       error: Callable[[str, str, str], Exception], where: str = "") -> None:
    """Raise `error(reason, field, detail)` when `value` cannot orient an item of this shape
    (`orientations.refusal_reason`). `where` names the value inside the detail, the way a fixed
    placement or a revision event words its own refusals. Shared by every field that names a
    requested item's orientation. O(1)."""
    reason = refusal_reason(value, hull)
    if reason == "invalid_value":
        raise error(reason, field, f"{where}: {SIGNED_CODE_NEEDS_A_HULL}" if where else SIGNED_CODE_NEEDS_A_HULL)
    if reason is not None:
        rule = f"must be one of {json_spelling(list(vocabulary(hull)))}"
        raise error(reason, field, f"{where} {rule}" if where else rule)


def _nesting_below_height(value: Any, field: str, item: Mapping[str, Any], unit: str,
                          measures: ParsedMeasures) -> None:
    """A nested copy sinks by less than its own height, or it would vanish into the one below
. Both measures have passed their own rules already. O(1)."""
    height = measures.read(Length, item["dimensions"]["height"], unit)
    if measures.read(Length, value, unit).ticks >= height.ticks:
        raise InvalidRequestError("invalid_value", field, "must be less than the item's height")


def _check_container(raw: Any, where: str, unit: str, measures: ParsedMeasures,
                     currency: Optional[str]) -> None:
    container = _object(raw, where)
    _required_string(container, "id", where)
    _optional(container, "quantity", where, lambda v, f: _integer(v, f, 1))
    _dimensions(_required(container, "inner_dimensions", where), where + "/inner_dimensions", unit, measures)
    _optional(container, "outer_dimensions", where, lambda v, f: _dimensions(v, f, unit, measures))
    for name in ("tare_weight", "max_payload", "max_stack_density"):
        _optional(container, name, where, lambda v, f: _measure(v, f, Weight, "g", measures))
    _optional(container, "max_items", where, lambda v, f: _integer(v, f, 1))
    _optional(container, "cost_minor", where, lambda v, f: _integer(v, f, 0))
    _optional(container, "void_fill_reserve_ratio", where, _ratio)
    _optional(container, "access_directions", where, _access_directions)
    _optional(container, "tag_limits", where, _tag_limits)
    _optional(container, "tags", where, _tag_list)
    _optional(container, "rate_table", where, lambda v, f: _rate_table(v, f, currency))
    _optional(container, "obstacles", where, lambda v, f: _obstacles(
        v, f, unit, measures, _ticks(container["inner_dimensions"], unit, measures)))
    _optional(container, "deformable_boundary", where,
              lambda v, f: _deformable_boundary(container, v, f, where, unit, measures))
    _optional(container, "made_to_measure", where,
              lambda v, f: _made_to_measure(container, v, f, where, unit, measures))
    _optional(container, "pallet_overhang_limit", where,
              lambda v, f: _pallet_overhang_limit(container, v, f, unit, measures))
    _optional(container, "axles", where, lambda v, f: _axles(
        v, f, unit, measures, _ticks(container["inner_dimensions"], unit, measures)[0]))


def _axles(raw: Any, field: str, unit: str, measures: ParsedMeasures, length: int) -> None:
    """The front and the rear axle, in that order, on the container's own length. O(1).

    Run last of the container fields, so an existing error always wins."""
    axles = _list(raw, field)
    if len(axles) != 2:
        raise InvalidRequestError("invalid_value", field, "must list exactly the front and the rear axle")
    for index, entry in enumerate(axles):
        at = pointer_join(field, index)
        axle = _object(entry, at)
        _measure(_required(axle, "position", at), pointer_join(at, "position"), Length, unit, measures)
        _optional(axle, "max_load", at, lambda v, f: _measure(v, f, Weight, "g", measures))
    front, rear = (measures.read(Length, axle["position"], unit).ticks for axle in axles)
    if front >= rear:
        raise InvalidRequestError("invalid_value", field, "must place the front axle nearer the origin than the rear axle")
    if rear > length:
        raise InvalidRequestError("invalid_value", field, "must lie within inner_dimensions length")


def _pallet_overhang_limit(container: Mapping[str, Any], raw: Any, field: str, unit: str,
                           measures: ParsedMeasures) -> None:
    """Both axes, each a non-negative length, and a solving frame inside the admission
    ceiling. O(1)."""
    limit = _object(raw, field)
    _known_fields(limit, field, PALLET_OVERHANG_FIELDS)
    for axis in PALLET_OVERHANG_FIELDS:
        _measure(_required(limit, axis, field), pointer_join(field, axis), Length, unit, measures)
    inner = _ticks(container["inner_dimensions"], unit, measures)
    pallet_frame(inner, measures.read(Length, limit["length"], unit).ticks,
                 measures.read(Length, limit["width"], unit).ticks, field)


#: The two axes `pallet_overhang_limit` requires, in the order it is checked.
PALLET_OVERHANG_FIELDS = ("length", "width")


def pallet_frame(inner: Tuple[int, int, int], overhang_x: int, overhang_y: int, field: str) -> None:
    """The widened frame a pallet is packed in, held to the same ceiling as any box.
    Shared with `request_objects`."""
    box_ticks((inner[0] + 2 * overhang_x, inner[1] + 2 * overhang_y, inner[2]), field)


#: Container fields a flat bag refuses, in reporting order (docs/DEFORMABLE-CONTAINERS.md).
BAG_EXCLUSIONS = ("obstacles", "axles", "access_directions", "max_stack_density",
                  "outer_dimensions", "void_fill_reserve_ratio", "made_to_measure",
                  "pallet_overhang_limit")


def _deformable_boundary(container: Mapping[str, Any], raw: Any, field: str, where: str,
                         unit: str, measures: ParsedMeasures) -> None:
    """The boundary object top to bottom -- kind, unknown keys, the gussets, the orientation --
    then the container fields a bag refuses. O(1)."""
    boundary = _object(raw, field)
    kind = _required(boundary, "kind", field)
    _one_of(kind, pointer_join(field, "kind"), DEFORMABLE_BOUNDARY_KINDS)
    gusseted = kind == GUSSETED_BAG
    _known_fields(boundary, field, GUSSETED_BAG_FIELDS if gusseted else ("kind",))
    if gusseted:
        _gusseted_bag(container, boundary, field, unit, measures)
    for name in BAG_EXCLUSIONS:
        if _set_beside_a_bag(name, container.get(name)):
            raise InvalidRequestError("not_allowed", pointer_join(where, name),
                                      "cannot be combined with deformable_boundary")


#: The keys a gusseted bag's boundary may carry (1.10 side gusset; 1.11 bottom gusset and
#: orientation).
GUSSETED_BAG_FIELDS = ("bottom_gusset_depth", "kind", "orientation", "side_gusset_depth")


def _gusseted_bag(container: Mapping[str, Any], boundary: Mapping[str, Any], field: str, unit: str,
                  measures: ParsedMeasures) -> None:
    """The side gusset, then the bottom one, each a positive length within its fold; with
    neither, the side gusset is reported missing as in 1.10. Then the orientation, and a
    standing bag's bottom gusset. O(1)."""
    side, bottom = boundary.get("side_gusset_depth"), boundary.get("bottom_gusset_depth")
    if side is None and bottom is None:
        _required(boundary, "side_gusset_depth", field)
    inner = _ticks(container["inner_dimensions"], unit, measures)
    if side is not None:
        _gusset_depth(side, pointer_join(field, "side_gusset_depth"), inner[1],
                      "exceeds inner_dimensions width", unit, measures)
    if bottom is not None:
        _gusset_depth(bottom, pointer_join(field, "bottom_gusset_depth"), 2 * inner[0],
                      "exceeds twice inner_dimensions length", unit, measures)
    orientation = boundary.get("orientation")
    if orientation is None:
        return
    _one_of(orientation, pointer_join(field, "orientation"), BAG_ORIENTATIONS)
    if orientation == STANDING and bottom is None:
        raise InvalidRequestError("missing_field", pointer_join(field, "bottom_gusset_depth"),
                                  "is required when orientation is standing")


def _gusset_depth(value: Any, field: str, deepest: int, too_deep: str, unit: str,
                  measures: ParsedMeasures) -> None:
    """A length, positive once read in ticks, and no deeper than its fold allows."""
    _measure(value, field, Length, unit, measures)
    depth = measures.read(Length, value, unit).ticks
    if depth == 0:
        raise InvalidRequestError("invalid_value", field, "must be positive")
    if depth > deepest:
        raise InvalidRequestError("invalid_value", field, too_deep)


#: Every key the request schema's `made_to_measure` declares; it sets `additionalProperties: false`.
MADE_TO_MEASURE_FIELDS = ("cost_per_square_metre_minor", "increment", "minimum", "outer_allowance",
                          "tare_per_square_metre")


def _made_to_measure(container: Mapping[str, Any], raw: Any, field: str, where: str, unit: str,
                     measures: ParsedMeasures) -> None:
    """The made-to-measure rules: shape top to bottom, then each axis, then the price.

    Run after every other container field, so an existing error always wins. O(1)."""
    machine = _object(raw, field)
    _known_fields(machine, field, MADE_TO_MEASURE_FIELDS)
    for name in ("minimum", "increment"):
        _required(machine, name, field)
    for name in ("minimum", "increment", "outer_allowance"):
        _optional(machine, name, field, lambda v, f: _dimensions(v, f, unit, measures, positive=False))
    _optional(machine, "cost_per_square_metre_minor", field, lambda v, f: _integer(v, f, 0))
    _optional(machine, "tare_per_square_metre", field, lambda v, f: _measure(v, f, Weight, "g", measures))
    if container.get("outer_dimensions") is not None:
        raise InvalidRequestError("not_allowed", pointer_join(where, "outer_dimensions"),
                                  "cannot be combined with made_to_measure")
    inner = _ticks(container["inner_dimensions"], unit, measures)
    minimum = _ticks(machine["minimum"], unit, measures)
    increment = _ticks(machine["increment"], unit, measures)
    for axis, side in enumerate(_SIDES):
        if minimum[axis] == 0:
            raise InvalidRequestError("invalid_value", pointer_join(field, "minimum", side), "must be positive")
        if increment[axis] == 0:
            raise InvalidRequestError("invalid_value", pointer_join(field, "increment", side), "must be positive")
        if minimum[axis] > inner[axis]:
            raise InvalidRequestError("invalid_value", pointer_join(field, "minimum", side),
                                      "exceeds inner_dimensions")
        if (inner[axis] - minimum[axis]) % increment[axis]:
            raise InvalidRequestError("invalid_value", pointer_join(field, "increment", side),
                                      "does not divide inner_dimensions minus minimum")
    price = json_integer(machine.get("cost_per_square_metre_minor") or 0)
    fee = json_integer(container.get("cost_minor") or 0)
    if box_cost_minor_for(price, fee, inner) > MAX_EXACT_MAGNITUDE:
        raise InvalidRequestError("invalid_value", pointer_join(field, "cost_per_square_metre_minor"),
                                  f"prices the largest box above {MAX_EXACT_MAGNITUDE}")


def _ticks(sides: Mapping[str, Any], unit: str, measures: ParsedMeasures) -> Tuple[int, int, int]:
    length, width, height = (measures.read(Length, sides[side], unit).ticks for side in _SIDES)
    return (length, width, height)


def _set_beside_a_bag(name: str, value: Any) -> bool:
    """An empty obstacle list and a zero reserve change nothing, so only they are let through."""
    if name == "obstacles":
        return bool(value)
    if name == "void_fill_reserve_ratio":
        return value is not None and value > 0
    return value is not None


def _each_one_of(raw: Any, where: str, allowed: Sequence[str]) -> None:
    for index, value in enumerate(_list(raw, where)):
        _one_of(value, pointer_join(where, index), allowed)


def _access_directions(raw: Any, where: str) -> None:
    _each_one_of(raw, where, ACCESS_DIRECTIONS)


def _dimensions(raw: Any, where: str, unit: str, measures: ParsedMeasures, positive: bool = True) -> None:
    """A box's three sides, each a measure; a box that holds or is something has no empty side
, while a made-to-measure step states its own rule for zero."""
    sides = _object(raw, where)
    for side in _SIDES:
        field = pointer_join(where, side)
        value = _required(sides, side, where)
        _measure(value, field, Length, unit, measures)
        if positive and measures.read(Length, value, unit).ticks == 0:
            raise InvalidRequestError("invalid_value", field, "must be positive")
    _enclosure(_ticks(sides, unit, measures), where)


def box_ticks(sides: Tuple[int, int, int], where: str) -> None:
    """A box's sides in ticks, held to the admission ceiling as the request spells them: each
    side, then what they enclose. Shared with `request_objects`. O(1)."""
    for side, ticks in zip(_SIDES, sides):
        length_ticks(ticks, pointer_join(where, side))
    _enclosure(sides, where)


def length_ticks(ticks: int, field: str) -> None:
    """A length the object path holds as ticks, against `MAX_LENGTH_TICKS`."""
    if ticks > MAX_LENGTH_TICKS:
        raise InvalidRequestError("above_maximum", field, f"must be at most {MAX_LENGTH_TICKS} ticks")


def weight_ticks(ticks: int, field: str) -> None:
    """A weight the object path holds as ticks, against `MAX_WEIGHT_TICKS`."""
    if ticks > MAX_WEIGHT_TICKS:
        raise InvalidRequestError("above_maximum", field, f"must be at most {MAX_WEIGHT_TICKS} ticks")


def total_weight_ticks(item_weights: Iterable[Tuple[int, int]], tares: Iterable[int]) -> None:
    """Every item's weight times its quantity, plus the heaviest tare, against
    `MAX_WEIGHT_TICKS`: no container's gross weight can pass it. A made-to-measure container's
    tare is its largest box's. Shared with
    `request_objects`. O(items + containers)."""
    total = sum(weight * quantity for weight, quantity in item_weights) + max(tares, default=0)
    if total > MAX_WEIGHT_TICKS:
        raise InvalidRequestError("above_maximum", "/items",
                                  f"must weigh at most {MAX_WEIGHT_TICKS} ticks in all, with the heaviest tare")


def total_item_units(quantities: Iterable[int]) -> None:
    """The items' quantities in all against `MAX_ITEM_UNITS`, checked before any engine makes one
    instance per unit. Stops at the first quantity that passes it, so no total is larger than
    the ceiling plus one quantity. Shared with `request_objects`. O(items)."""
    total = 0
    for quantity in quantities:
        total += quantity
        if total > MAX_ITEM_UNITS:
            raise InvalidRequestError("above_maximum", "/items",
                                      f"must hold at most {MAX_ITEM_UNITS} units in all")


#: The objectives whose score bills a container at its dimensional weight.
BILLING_OBJECTIVES = ("shipping_cost", "lowest_landed_cost")


def billable_box(inner: Tuple[int, int, int], outer: Optional[Tuple[int, int, int]],
                 overhang: Tuple[int, int]) -> Tuple[int, int, int]:
    """The largest box a carrier can measure for one container, in ticks: per axis the larger
    of its declared outer size and its inner size, a pallet's footprint widened by twice its
    overhang limit. A bag or a made-to-measure box never bills past it. Shared with
    `request_objects`. O(1)."""
    frame = (inner[0] + 2 * overhang[0], inner[1] + 2 * overhang[1], inner[2])
    if outer is None:
        return frame
    return (max(outer[0], frame[0]), max(outer[1], frame[1]), max(outer[2], frame[2]))


def dimensional_weight_ticks(box: Tuple[int, int, int], divisor: int, length_unit: str,
                             weight_unit: str) -> int:
    """`geometry.dimensional_weight` of a box held as ticks, rounded down the same way. O(1)."""
    numerator = box[0] * box[1] * box[2] * Weight._MULTIPLIERS[weight_unit]
    return numerator // (Length._MULTIPLIERS[length_unit] ** 3 * divisor)


def total_billed_weight(item_count: int, item_weight: int,
                        containers: Iterable[Tuple[Optional[int], int]],
                        max_containers: Optional[int] = None) -> None:
    """The most weight a billing score can sum, against `MAX_WEIGHT_TICKS`. Each container is
    `(quantity or None, its billable box's dimensional weight plus its tare)`; an opened
    container bills at most that or its tare plus what it carries, so every item's weight is
    added once. An opened container holds at least one item, so at most `item_count` open, and
    at most `max_containers` when the request sets one, the dearest types first, up to
    their quantity. The bound reads only the request, so whether a request is refused never
    depends on which packing an engine found. Shared with `request_objects`.
    O(c log c) for c containers, O(1) extra space for the cap."""
    remaining, total = item_count if max_containers is None else min(item_count, max_containers), item_weight
    for quantity, billed in sorted(containers, key=lambda container: -container[1]):
        if remaining == 0:
            break
        opened = remaining if quantity is None else min(quantity, remaining)
        total += opened * billed
        remaining -= opened
    if total > MAX_WEIGHT_TICKS:
        raise InvalidRequestError(
            "above_maximum", "/containers",
            f"must bill at most {MAX_WEIGHT_TICKS} weight ticks in all across the containers the "
            f"items can open")


def _total_billed_weight(configuration: Mapping[str, Any], items: list, containers: list, unit: str,
                         measures: ParsedMeasures) -> None:
    divisor = json_field(configuration, "dimensional_weight_divisor", None)
    if json_field(configuration, "objective", "default") not in BILLING_OBJECTIVES or divisor is None:
        return
    length_unit = json_field(configuration, "dimensional_weight_length_unit", "in")
    weight_unit = json_field(configuration, "dimensional_weight_weight_unit", "lb")

    def weight(holder: Mapping[str, Any], name: str) -> int:
        value = holder.get(name)
        return 0 if value is None else measures.read(Weight, value, "g").ticks

    def billed(container: Mapping[str, Any]) -> Tuple[Optional[int], int]:
        outer = container.get("outer_dimensions")
        limit = container.get("pallet_overhang_limit")
        overhang = (0, 0) if limit is None else (measures.read(Length, limit["length"], unit).ticks,
                                                 measures.read(Length, limit["width"], unit).ticks)
        box = billable_box(_ticks(container["inner_dimensions"], unit, measures),
                           None if outer is None else _ticks(outer, unit, measures), overhang)
        quantity = container.get("quantity")
        return (None if quantity is None else json_integer(quantity),
                dimensional_weight_ticks(box, json_integer(divisor), length_unit, weight_unit)
                + _heaviest_tare(container, unit, measures))

    quantities = [json_integer(json_field(item, "quantity", 1)) for item in items]
    cap = json_field(configuration, "max_containers", None)
    total_billed_weight(sum(quantities),
                        sum(weight(item, "weight") * quantity for item, quantity in zip(items, quantities)),
                        (billed(container) for container in containers),
                        None if cap is None else json_integer(cap))


def _heaviest_tare(container: Mapping[str, Any], unit: str, measures: ParsedMeasures) -> int:
    """The most one container of this type can weigh empty, in ticks: its declared tare, and with a
    machine the board of its largest box as well. Every field was admitted above. O(1)."""
    raw = container.get("tare_weight")
    declared = 0 if raw is None else measures.read(Weight, raw, "g").ticks
    machine = container.get("made_to_measure")
    rate = None if machine is None else machine.get("tare_per_square_metre")
    if rate is None:
        return declared
    return box_tare_ticks_for(measures.read(Weight, rate, "g").ticks, declared,
                              _ticks(container["inner_dimensions"], unit, measures))


def _total_weight(items: list, containers: list, unit: str, measures: ParsedMeasures) -> None:
    def ticks(holder: Mapping[str, Any], name: str) -> int:
        value = holder.get(name)
        return 0 if value is None else measures.read(Weight, value, "g").ticks
    total_weight_ticks(((ticks(item, "weight"), int(json_field(item, "quantity", 1))) for item in items),
                       (_heaviest_tare(container, unit, measures) for container in containers))


def _total_money(items: list, containers: list, unit: str, measures: ParsedMeasures) -> None:
    def money(container: Mapping[str, Any]) -> Tuple[Optional[int], int, int]:
        fee = json_integer(container.get("cost_minor") or 0)
        machine = container.get("made_to_measure")
        cost = fee if machine is None else box_cost_minor_for(
            json_integer(machine.get("cost_per_square_metre_minor") or 0), fee,
            _ticks(container["inner_dimensions"], unit, measures))
        table = container.get("rate_table") or {}
        landed = top_bracket_landed_minor(
            [json_integer(price) for price in table.get("prices_minor") or ()],
            json_integer(table.get("minimum_charge_minor") or 0),
            json_integer(table.get("fuel_surcharge_permille") or 0))
        quantity = container.get("quantity")
        return (None if quantity is None else json_integer(quantity), cost, landed)
    total_money_minor(sum(json_integer(json_field(item, "quantity", 1)) for item in items),
                      (money(container) for container in containers))


def _enclosure(sides: Tuple[int, int, int], where: str) -> None:
    length, width, height = sides
    if length * width * height > MAX_VOLUME_TICKS3:
        raise InvalidRequestError("above_maximum", where, "must enclose at most 10^30 cubic ticks")


def _stacking_group_name(value: Any, field: str) -> None:
    if not isinstance(value, str):
        raise InvalidRequestError("wrong_type", field, "must be a string")
    if value == "":
        raise InvalidRequestError("invalid_value", field, "must not be empty")


def _stacking_group_names(raw: Any, where: str) -> None:
    for index, name in enumerate(_list(raw, where)):
        _stacking_group_name(name, pointer_join(where, index))


def _tag_list(raw: Any, where: str) -> None:
    """A list of tags, each a string; an empty tag is a tag like any other. O(len(raw))."""
    for index, tag in enumerate(_list(raw, where)):
        if not isinstance(tag, str):
            raise InvalidRequestError("wrong_type", pointer_join(where, index), "must be a string")


def _tag_limits(raw: Any, where: str) -> None:
    # Code-point order, as every engine walks them: a JavaScript object puts integer-like keys
    # first, so insertion order would name a different bad tag there.
    limits = _object(raw, where)
    for tag in sorted(limits):
        _integer(limits[tag], pointer_join(where, tag), 1)


def _rate_table(raw: Any, where: str, currency: Optional[str]) -> None:
    table = _object(raw, where)
    for name, minimum in (("weight_brackets_g", 1), ("prices_minor", 0)):
        values = table.get(name)
        if values is not None:
            for index, value in enumerate(_list(values, pointer_join(where, name))):
                _integer(value, pointer_join(where, name, index), minimum)
    _optional(table, "minimum_charge_minor", where, lambda v, f: _integer(v, f, 0))
    _optional(table, "fuel_surcharge_permille", where, lambda v, f: _integer(v, f, 0))
    _optional(table, "currency", where, lambda v, f: rate_table_currency(v, f, currency))
    top_bracket_landed(
        [json_integer(price) for price in table.get("prices_minor") or ()],
        json_integer(table.get("minimum_charge_minor") or 0),
        json_integer(table.get("fuel_surcharge_permille") or 0), where)


def top_bracket_landed(prices: Sequence[int], minimum_charge: int, surcharge_permille: int,
                       where: str) -> None:
    """M1: the dearest bracket's landed cost, fuel surcharge included, against
    `MAX_EXACT_MAGNITUDE`. The same arithmetic as `RateTable.charge_minor_or_none`, so no
    bracket the table can bill passes it. A table with no prices is left to the other rules.
    Shared with `request_objects`. O(prices)."""
    if top_bracket_landed_minor(prices, minimum_charge, surcharge_permille) > MAX_EXACT_MAGNITUDE:
        raise InvalidRequestError(
            "above_maximum", where,
            f"must price its top bracket at most {MAX_EXACT_MAGNITUDE} minor units with the fuel surcharge")


def top_bracket_landed_minor(prices: Sequence[int], minimum_charge: int, surcharge_permille: int) -> int:
    """The most one container on this table can be billed, fuel surcharge included; 0 for a
    table with no prices. O(prices)."""
    if not prices:
        return 0
    base = max(max(prices), minimum_charge)
    return base + -(-base * surcharge_permille // 1000)


def total_money_minor(item_count: int, containers: Iterable[Tuple[Optional[int], int, int]]) -> None:
    """M3: the most money the containers `item_count` items can open could sum to in a
    packing score, against `MAX_EXACT_MAGNITUDE` -- container cost first, then the landed
    charge. Each container is `(quantity or None, dearest cost_minor, dearest landed
    charge)`. An opened container holds at least one item, so at most `item_count` open;
    the dearest types fill that count first, up to their quantity. The bound reads only the
    request, so whether a request is refused never depends on which packing an engine found.
    Shared with `request_objects`. O(c log c) for c containers."""
    stock = list(containers)
    for position, message in ((1, "must cost"), (2, "must bill")):
        remaining, total = item_count, 0
        for quantity, *money in sorted(stock, key=lambda container: -container[position]):
            if remaining == 0:
                break
            opened = remaining if quantity is None else min(quantity, remaining)
            total += opened * money[position - 1]
            remaining -= opened
        if total > MAX_EXACT_MAGNITUDE:
            raise InvalidRequestError(
                "above_maximum", "/containers",
                f"{message} at most {MAX_EXACT_MAGNITUDE} minor units in all across the containers "
                f"the items can open")


def currency_code(value: Any, field: str) -> None:
    """An ISO 4217 shape, `^[A-Z]{3}$`, with no code list: the engines never convert, so a
    code they do not know is still one they can echo (docs/SERIALIZATION.md). ASCII letters
    only, and no trailing newline, which a `$` would let through in some regex dialects. O(1)."""
    if not isinstance(value, str):
        raise InvalidRequestError("wrong_type", field, "must be a string")
    if len(value) != 3 or any(not "A" <= letter <= "Z" for letter in value):
        raise InvalidRequestError("invalid_value", field, "must be three capital letters (ISO 4217)")


def rate_table_currency(value: Any, field: str, currency: Optional[str]) -> None:
    """A rate table prices in the request's currency or says nothing: a table in another one
    would be ranked as though its minor units were the request's. Shared with
    `request_objects`. O(1)."""
    currency_code(value, field)
    if currency is None:
        raise InvalidRequestError("missing_field", "/currency",
                                  "is required when a rate_table declares a currency")
    if value != currency:
        raise InvalidRequestError("not_allowed", field,
                                  f"must equal the request currency {json_spelling(currency)}")


def _obstacles(raw: Any, where: str, unit: str, measures: ParsedMeasures,
               inner: Tuple[int, int, int]) -> None:
    for index, entry in enumerate(_list(raw, where)):
        at = pointer_join(where, index)
        obstacle = _object(entry, at)
        _placed_box(obstacle, at, unit, measures, inner)
        extra = obstacle.get("additional_boxes")
        if extra is not None:
            boxes = pointer_join(at, "additional_boxes")
            for position, box in enumerate(_list(extra, boxes)):
                part = pointer_join(boxes, position)
                _placed_box(_object(box, part), part, unit, measures, inner)


def _placed_box(box: Mapping[str, Any], at: str, unit: str, measures: ParsedMeasures,
                inner: Tuple[int, int, int]) -> None:
    """An optional `origin` and required `dimensions`: an obstacle, or one more box of it
, whose measures are read in the request's unit like every other length, and
    which lies inside the container."""
    origin = {} if box.get("origin") is None else box["origin"]
    if box.get("origin") is not None:
        point = _object(origin, at + "/origin")
        for axis in ("x", "y", "z"):
            _optional(point, axis, at + "/origin", lambda v, f: _measure(v, f, Length, unit, measures))
    _dimensions(_required(box, "dimensions", at), at + "/dimensions", unit, measures)
    sides = _ticks(box["dimensions"], unit, measures)
    for axis, side, room in zip(("x", "y", "z"), sides, inner):
        start = origin.get(axis)
        if (0 if start is None else measures.read(Length, start, unit).ticks) + side > room:
            raise InvalidRequestError("invalid_value", at, "lies outside inner_dimensions")


# ------------------------------------------------------------------------------ plumbing


def pointer_join(base: str, *parts: Any) -> str:
    return base + pointer(*parts)


def _optional(container: Mapping[str, Any], name: str, where: str,
              check: Callable[[Any, str], None]) -> None:
    """An optional field: absent and null are the default; anything else must pass."""
    value = container.get(name)
    if value is not None:
        check(value, pointer_join(where, name))


def _required(container: Mapping[str, Any], name: str, where: str) -> Any:
    if container.get(name) is None:
        raise InvalidRequestError("missing_field", pointer_join(where, name), "is required")
    return container[name]


def _required_list(container: Mapping[str, Any], name: str, where: str) -> Sequence[Any]:
    return _list(_required(container, name, where), pointer_join(where, name))


def _required_string(container: Mapping[str, Any], name: str, where: str) -> None:
    if not isinstance(_required(container, name, where), str):
        raise InvalidRequestError("wrong_type", pointer_join(where, name), "must be a string")


def _require_unique_ids(entries: Iterable[Mapping[str, Any]], key: str) -> None:
    """Checked once every entry is well formed, so the later of two equal ids is named."""
    seen: Set[str] = set()
    for index, entry in enumerate(entries):
        identifier = entry["id"]
        if identifier in seen:
            raise InvalidRequestError("duplicate_id", pointer(key, index, "id"),
                                      f"repeats the id {json_spelling(identifier)}")
        seen.add(identifier)
