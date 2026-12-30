"""Say where in the box the load should sit: which corner, which gaps, which aisle.

Run it:

    PYTHONPATH=src python3 examples/placement_preference.py

There is no field for "start in the far corner" or "keep 50 mm between pallets". Three
questions of that kind have an answer in the fields that exist:

- **A corner or a wall.** The search fills from the origin: low first, then towards
  `x = 0` and `y = 0`. Mirror the request, solve it, and mirror the answer back, and it
  fills from the wall you chose.
- **An aisle.** An obstacle is space nothing may enter. Offer one box type for each place
  the aisle could run and the search picks the best.
- **A gap between items but not at the walls.** Let `clearance` keep half the gap around
  every item, and give the box that half back on each side.

The first and the last require placement coordinates so the change can be undone in the
answer. Send the restored placements back as `fixed_placements` with the original box and
item rules and enough units for those placements. The engine refuses any violation and
marks every accepted placement `fixed`. Keep the first solve's unpacked items, status
and optimality.
"""

from __future__ import annotations

from collections import Counter
import copy

from packvium import FixedPlacementError, Length, pack_from_dict

SIDES = {"x": "length", "y": "width", "z": "height"}

# Counted work decides the answer, not the clock (see reproducibility.py); the time limit
# is a fuse far above what these solves need.
CONFIGURATION = {"time_limit_ms": 60_000, "effort_budget": {"max_restarts": 8}}


def size(length: int, width: int, height: int) -> dict:
    return {"length": str(length), "width": str(width), "height": str(height)}


def ticks(value: object) -> int:
    """A measure in exact ticks. These requests are in millimetres, the default unit."""
    return Length.parse(0 if value is None else value, "mm").ticks


def tick(value: int) -> dict:
    return {"value": value, "unit": "tick"}


# ------------------------------------------------------------------- a corner or a wall

def mirrored(request: dict, axis: str) -> dict:
    """The same request seen in a mirror across `axis`, "x" or "y".

    Everything that has a place along the axis moves: obstacles, axles, doors and fixed
    placements. Not for a convex_hull item (its mirror image is another solid), a bag, a box
    cut to measure or a pallet with an overhang.
    """
    request, side = copy.deepcopy(request), SIDES[axis]
    request["configuration"] = {**(request.get("configuration") or {}), "require_placement_coordinates": True}
    spans = {box["id"]: ticks(box["inner_dimensions"][side]) for box in request["containers"]}
    for box in request["containers"]:
        for obstacle in box.get("obstacles", ()):
            for part in (obstacle, *obstacle.get("additional_boxes", ())):
                near = ticks(part.get("origin", {}).get(axis))
                part["origin"] = {**part.get("origin", {}),
                                  axis: tick(spans[box["id"]] - near - ticks(part["dimensions"][side]))}
        if axis == "x" and "axles" in box:
            # The rear axle is now the one nearer the origin, so it comes first.
            box["axles"] = [{**axle, "position": tick(spans[box["id"]] - ticks(axle["position"]))}
                            for axle in reversed(box["axles"])]
        if "access_directions" in box:
            opposite = {f"+{axis}": f"-{axis}", f"-{axis}": f"+{axis}"}
            box["access_directions"] = [opposite.get(door, door) for door in box["access_directions"]]
    sizes = {item["id"]: item["dimensions"] for item in request["items"]}
    letters = {"L": "length", "W": "width", "H": "height"}
    for fixed in request.get("fixed_placements", ()):
        # The orientation says which side of the item lies along x, y and z.
        along = ticks(sizes[fixed["item_type"]][letters[fixed["orientation"]["xyz".index(axis)]]])
        near = ticks(fixed.get("position", {}).get(axis))
        fixed["position"] = {**fixed.get("position", {}),
                             axis: tick(spans[fixed["container_type"]] - near - along)}
        fixed.pop("placement_id", None)
    return request


def mirrored_back(request: dict, result: dict, axis: str) -> list[dict]:
    spans = {box["id"]: ticks(box["inner_dimensions"][SIDES[axis]]) for box in request["containers"]}
    return restored(result, lambda box, placement: {
        axis: spans[box] - placement["position"][axis]["ticks"]
        - placement["dimensions"][SIDES[axis]]["ticks"]})


# ------------------------------------------------------- a gap between items, not at walls

def spaced(request: dict, gap: str) -> dict:
    """The request that keeps `gap` between neighbours side by side, and none at the walls.

    `clearance` puts half the gap around every item. The box grows by that half on every
    side, so an item can still touch the wall. A clearance also goes above and below, and
    there the item gives it up from its own height, so a stack still rests on itself. That
    works only for an item whose height cannot change: `keep_upright`, taller than the gap.
    Billed size and the void-fill reserve are read from the box, and `maximum_volume` from
    the items, so leave `shipping_cost`, `lowest_landed_cost`, `maximum_volume` and
    `void_fill_reserve_ratio` out.
    """
    request, half = copy.deepcopy(request), half_of(gap)
    request["configuration"] = {**(request.get("configuration") or {}),
                                "require_placement_coordinates": True, "clearance": tick(half)}
    for item in request["items"]:
        if not item.get("keep_upright"):
            raise ValueError(f"{item['id']} may be turned on its side, so its height is not fixed")
        item["dimensions"]["height"] = tick(ticks(item["dimensions"]["height"]) - 2 * half)
    for box in request["containers"]:
        box.pop("outer_dimensions", None)
        for side in ("length", "width"):
            box["inner_dimensions"][side] = tick(ticks(box["inner_dimensions"][side]) + 2 * half)
        for obstacle in box.get("obstacles", ()):
            for part in (obstacle, *obstacle.get("additional_boxes", ())):
                keep_touchable(part, half)
        for axle in box.get("axles", ()):
            axle["position"] = tick(ticks(axle["position"]) + half)
    for fixed in request.get("fixed_placements", ()):
        fixed["position"] = {axis: tick(ticks(fixed.get("position", {}).get(axis)) + half) for axis in SIDES}
        fixed.pop("placement_id", None)
    return request


def half_of(gap: str) -> int:
    return -(-ticks(gap) // 2)


def keep_touchable(part: dict, half: int) -> None:
    """Move an obstacle with the box, and thin it by the margin so an item may still touch it.

    One thinner than the gap keeps a sliver, so it stays blocked and items stand a little
    further off than they must.
    """
    origin = {axis: ticks(part.get("origin", {}).get(axis)) for axis in SIDES}
    for axis in ("x", "y"):
        thickness = ticks(part["dimensions"][SIDES[axis]])
        cut = min(half, (thickness - 1) // 2)
        origin[axis] += half + cut
        part["dimensions"][SIDES[axis]] = tick(thickness - 2 * cut)
    part["origin"] = {axis: tick(value) for axis, value in origin.items()}


def unspaced(result: dict, gap: str) -> list[dict]:
    return restored(result, lambda box, placement: {
        axis: placement["position"][axis]["ticks"] - half_of(gap) for axis in SIDES})


# ------------------------------------------------------------------ back to your own request

def restored(result: dict, moved) -> list[dict]:
    """Every placement of a result as a fixed placement, with the coordinates `moved` returns."""
    if any("lattice_summary" in box for box in result["containers"]):
        raise ValueError("restoration requires placement coordinates")
    return [{"item_type": placement["item_type"], "container_type": box["container_type"],
             "container_instance": int(box["id"].rsplit("#", 1)[1]), "orientation": placement["orientation"],
             "position": {axis: tick(value) for axis, value in
                          ({axis: placement["position"][axis]["ticks"] for axis in SIDES}
                           | moved(box["container_type"], placement)).items()}}
            for box in result["containers"] for placement in box["placements"]]


def checked(request: dict, placements: list[dict]) -> dict | None:
    """Check the restored load against the original rules, skipping an empty load.

    The restored placements take the place of the request's own `fixed_placements`, so those
    have to be among them, each where the request put it.
    """
    came_back = [spot(placement) for placement in placements]
    for stated in request.get("fixed_placements", ()):
        if spot(stated) not in came_back:
            raise ValueError(f"a fixed {stated['item_type']} did not come back to its place")
    if not placements:
        return None
    counts = Counter(placement["item_type"] for placement in placements)
    items = []
    for item in request["items"]:
        count = counts.pop(item["id"], 0)
        if count > (item.get("quantity") or 1):
            raise ValueError(f"too many restored units of {item['id']}")
        if count:
            items.append({**item, "quantity": count})
    if counts:
        raise ValueError(f"unknown restored item type: {next(iter(counts))}")
    return pack_from_dict({
        **request,
        "configuration": {**(request.get("configuration") or {}), "require_placement_coordinates": True},
        "items": items,
        "fixed_placements": placements,
    })


def spot(placement: dict) -> tuple:
    position = placement.get("position", {})
    return (placement["item_type"], placement["container_type"], placement.get("container_instance", 1),
            placement["orientation"], *(ticks(position.get(axis)) for axis in SIDES))


# --------------------------------------------------------------------------------- printing

def millimetres(value: int) -> str:
    return Length(value).decimal("mm", 1)


def show(result: dict | None, *, original: dict | None = None) -> None:
    for box in result["containers"] if result is not None else ():
        reach = []
        for axis in SIDES:
            starts = [p["position"][axis]["ticks"] for p in box["placements"]]
            ends = [p["position"][axis]["ticks"] + p["dimensions"][SIDES[axis]]["ticks"] for p in box["placements"]]
            reach.append(f"{axis} {millimetres(min(starts))}..{millimetres(max(ends))}")
        print(f"  {box['id']}: {len(box['placements'])} items, {', '.join(reach)} mm")
    original = result if original is None else original
    if original is not None:
        print(f"  left out: {len(original['unpacked_items'])}")


def section(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


# --------------------------------------------------------------------------------------
section("1. Load from the far wall")

TRUCK = {
    "units": {"length": "mm"},
    "configuration": {**CONFIGURATION, "max_containers": 1},
    "items": [
        {"id": "late-pallet", "quantity": 4, "weight": "400 kg", "keep_upright": True, "stackable": False,
         "stop_index": 1, "dimensions": size(1200, 800, 1100)},
        {"id": "early-pallet", "quantity": 2, "weight": "300 kg", "keep_upright": True, "stackable": False,
         "stop_index": 0, "dimensions": size(1200, 800, 900)},
    ],
    # The doors are at x = 0, and a tool locker stands beside them.
    "containers": [{"id": "truck", "max_payload": "9000 kg", "tare_weight": "4000 kg",
                    "inner_dimensions": size(7200, 2400, 2400), "access_directions": ["-x"],
                    "axles": [{"position": "800", "max_load": "7000 kg"}, {"position": "5800", "max_load": "9000 kg"}],
                    "obstacles": [{"id": "locker", "dimensions": size(600, 500, 2000)}]}],
}

print("As written:")
show(pack_from_dict(TRUCK))
print("Mirrored along the length, solved, and mirrored back:")
from_far_wall = pack_from_dict(mirrored(TRUCK, "x"))
show(checked(TRUCK, mirrored_back(TRUCK, from_far_wall, "x")), original=from_far_wall)
print("""
  The load now stands against the wall at x = 7200, away from the doors. The locker,
  the axles, the doors and the stops moved with the mirror and came back with it, and the
  engine accepted the restored plan against the request as written. For the opposite
  corner, mirror along the width as well.

  This is where the search starts, not a rule it must obey. An item may still stand off
  the wall when an axle limit or a stop needs it to.""")

# --------------------------------------------------------------------------------------
section("2. Push the load against one wall")

HOLD = {
    "units": {"length": "mm"},
    "configuration": {"time_limit_ms": 60_000, "effort_budget": {"max_candidates_evaluated": 1_000_000}},
    "items": [
        {"id": "pallet", "quantity": 5, "keep_upright": True, "dimensions": size(1200, 800, 1000)},
        {"id": "parcel", "quantity": 4, "dimensions": size(600, 400, 400)},
    ],
    "containers": [{"id": "hold", "inner_dimensions": size(7200, 2400, 2400)}],
}
SHORTEST = copy.deepcopy(HOLD)
SHORTEST["containers"][0]["made_to_measure"] = {"minimum": size(100, 2400, 2400), "increment": size(100, 1, 1)}

print("As written:")
show(pack_from_dict(HOLD))
print("The same hold, as a box whose length may be cut in steps of 100 mm:")
show(pack_from_dict(SHORTEST))
print("""
  Nothing in the default objective asks for a short load. A `made_to_measure` box with its
  width and height pinned does: the search looks for a short one that holds
  everything, though it does not prove that none is shorter. The hold itself is not cut:
  read the reported length as the floor in use.""")

print("\nThat load moved as one block to the wall at x = 7200:")
short = pack_from_dict(SHORTEST)
free = ticks("7200") - short["containers"][0]["inner_dimensions"]["length"]["ticks"]
show(checked(HOLD, restored(short, lambda box, placement: {"x": free + placement["position"]["x"]["ticks"]})),
     original=short)
print("""
  A box cut to measure takes no obstacles, axles or fixed placements. With any of those,
  use the mirror of section 1.""")

# --------------------------------------------------------------------------------------
section("3. Keep an aisle")

CARTONS = {
    "units": {"length": "mm"},
    "configuration": {**CONFIGURATION, "max_containers": 1},
    "items": [{"id": "carton", "quantity": 120, "keep_upright": True, "dimensions": size(600, 500, 600)}],
    "containers": [{"id": f"aisle-at-{y}", "quantity": 1, "inner_dimensions": size(6000, 2300, 2400),
                    "obstacles": [{"id": "aisle", "origin": {"y": str(y)}, "dimensions": size(6000, 600, 2400)}]}
                   for y in (850, 0)],
}
for choice in CARTONS["containers"]:
    print(f"Only {choice['id']}:")
    show(pack_from_dict({**CARTONS, "containers": [choice]}))
print("Either:")
show(pack_from_dict(CARTONS))
print("""
  The aisle is 600 mm wide, as high as the hold and as long. In the middle it leaves two
  strips of 850 mm, along one wall a single strip of 1700. Offer both as box types and the
  search takes the one that holds more. The aisle is reserved space and nothing else: with
  `stop_index` and `access_directions` an item still leaves in a straight line through a
  door, never around a corner along the aisle.""")

SHELF = {
    "units": {"length": "mm"},
    "configuration": {**CONFIGURATION, "max_containers": 1},
    "items": [{"id": f"stop-{stop}", "quantity": 4, "allowed_rotations": ["LWH"], "stop_index": stop,
               "dimensions": size(600, 400, 600)} for stop in (0, 1)],
    "containers": [{"id": "shelf", "inner_dimensions": size(2400, 800, 600), "access_directions": ["-y"]}],
}
print("\nThe strip beside the aisle, with its open side as the door:")
shelf = pack_from_dict(SHELF)
show(shelf)
first_stop = [p["position"]["y"]["value"] for p in shelf["containers"][0]["placements"] if p["item_type"] == "stop-0"]
print(f"  first stop at y = {', '.join(sorted(set(first_stop)))} mm")
print("""
  When everything must come out through the aisle, leave the aisle out of the box and make
  the side that faces it an access direction. Nothing for the second stop then stands
  between the first stop and the aisle.""")

# --------------------------------------------------------------------------------------
section("4. Keep 50 mm between pallets, and none at the walls")

BAY = {
    "units": {"length": "mm"},
    "configuration": {**CONFIGURATION, "max_containers": 1, "minimum_support_ratio": 1},
    "items": [{"id": "pallet", "quantity": 12, "keep_upright": True, "weight": "200 kg",
               "dimensions": size(1200, 800, 1000)}],
    "containers": [{"id": "bay", "inner_dimensions": size(3700, 1650, 2000)}],
}
padded = copy.deepcopy(BAY)
padded["configuration"]["clearance"] = "25"
print("`clearance` alone, which also keeps 25 mm at the walls, the floor and the ceiling:")
show(pack_from_dict(padded))
print("The gap between pallets only:")
apart = pack_from_dict(spaced(BAY, "50"))
show(checked(BAY, unspaced(apart, "50")), original=apart)
print("""
  Three pallets of 1200 mm and two gaps of 50 mm are exactly the 3700 mm of the bay, so the
  outer pallets touch the walls, and the second layer rests on the first.""")

# --------------------------------------------------------------------------------------
section("5. When the restored plan is refused")

BRIDGE = {
    "units": {"length": "mm"},
    "configuration": {**CONFIGURATION, "max_containers": 1, "minimum_support_ratio": 1},
    "items": [{"id": "base", "quantity": 2, "keep_upright": True, "must_be_on_floor": True,
               "dimensions": size(500, 400, 300)},
              {"id": "beam", "keep_upright": True, "dimensions": size(1050, 400, 200)}],
    "containers": [{"id": "crate", "inner_dimensions": size(1050, 400, 500)}],
}
try:
    bridged = pack_from_dict(spaced(BRIDGE, "50"))
    show(checked(BRIDGE, unspaced(bridged, "50")), original=bridged)
except FixedPlacementError as refusal:
    print(f"  {refusal}")
print("""
  The beam lies across two bases with 50 mm of air between them. The clearance around the
  bases counted as support while the search ran, and the request asks for full support.
  The check found it. Lower `minimum_support_ratio`, or keep the gap at zero there.""")
