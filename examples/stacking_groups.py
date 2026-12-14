"""Stacking groups: which goods may rest directly on which.

Run it:

    PYTHONPATH=src python3 examples/stacking_groups.py

A warehouse rule often reads "glass carries only glass or cartons, never drums". The older
fields cannot say it. `stackable=False` forbids everything on top. `incompatible_tags`
keeps two items out of the same container, which is far stronger than "not on top of".

Two item fields say it exactly. `stacking_group` names an item's class.
`accepts_stacking_groups` lists the classes an item may carry directly on its top face.
An empty list means anything may rest on it. A non-empty list is closed: an item with no
class is in no list, so it is refused too.

The scene is one loading bay with room for one crate on the floor and one on top. The
same goods are packed without the rule and with it.
"""

from __future__ import annotations

from packvium import pack_from_dict, validate

# Counted work decides where the search stops, so a busy host cannot change the answer.
# The wall clock is only a safety fuse against a genuine hang.
CONFIGURATION = {"time_limit_ms": 60_000, "effort_budget": {"max_restarts": 8}}


def crate(item_id: str, group: str | None, accepts: list[str] | None = None,
          on_floor: bool = False) -> dict:
    """One 1200 x 800 x 500 mm crate: exactly the bay's floor, so a second one must stack."""
    item: dict = {"id": item_id, "quantity": 1, "weight": "200 kg",
                  "dimensions": {"length": "1200", "width": "800", "height": "500"}}
    if group is not None:
        item["stacking_group"] = group
    if accepts is not None:
        item["accepts_stacking_groups"] = accepts
    if on_floor:
        item["must_be_on_floor"] = True
    return item


def request(items: list[dict], bays: int | None = 1, height: str = "1000") -> dict:
    bay = {"id": "bay", "max_payload": "2000 kg",
           "inner_dimensions": {"length": "1200", "width": "800", "height": height}}
    if bays is not None:
        bay["quantity"] = bays
    return {"units": {"length": "mm"}, "configuration": CONFIGURATION,
            "items": items, "containers": [bay]}


def show(label: str, packing: dict) -> dict:
    """Print each bay's stack from the floor up, then what was left behind and why."""
    result = pack_from_dict(packing)
    print(f"{label}: {len(result['containers'])} bay(s)")
    for number, bay in enumerate(result["containers"], start=1):
        stack = sorted(bay["placements"], key=lambda placement: placement["position"]["z"]["ticks"])
        print(f"    bay {number}, floor up: {', '.join(placement['item_type'] for placement in stack)}")
    for unpacked in result["unpacked_items"]:
        print(f"    left behind: {unpacked['item_id']} ({unpacked['reason']})")
    return result


# The glass crate must stand on the floor. Without that the solver would simply put the
# drum underneath it: the rule judges only what rests on glass, and glass on a drum is
# allowed. Pinning the glass down makes "drum on glass" the only way to fit both.
GLASS_FREE = crate("glass", "A", on_floor=True)
GLASS_RULED = crate("glass", "A", accepts=["A", "B"], on_floor=True)
DRUM = crate("drum", "C")

print("one bay, glass on the floor, a drum to load")
free = show("  without the rule", request([GLASS_FREE, DRUM]))
show("  with the rule   ", request([GLASS_RULED, DRUM]))

# The drum is left behind, but its reason is not `stacking_group_incompatible`. The floor
# is always a legal place as far as this rule goes, so the rule alone never proves an item
# unplaceable. What left the drum out is that the one bay's floor was taken.
#
# The rule's own code appears where a plan is checked. `validate` the first answer against
# the request that carries the rule, and the drum resting on the glass is named.
print("\nthe first plan, checked against the rule")
for issue in validate(request([GLASS_RULED, DRUM]), free):
    print(f"  {issue.code}: {issue.detail}")

# With bays to spare the rule costs a bay instead of an item.
print("\nthe same rule, three other scenes")
show("  unlimited bays, with the rule", request([GLASS_RULED, DRUM], bays=None))

# A non-empty list is closed. A pallet nobody classified has no group, so it is in no
# list and the glass refuses it as it refused the drum. A forgotten classification fails
# closed, never open. The two crates cannot share the bay, and either one fills it alone,
# so one of them is left behind.
show("  glass and an unclassified pallet", request([GLASS_RULED, crate("pallet", None)]))

# The rule is direct, not transitive. A carton (group B) may rest on the glass, and the
# carton has no list of its own, so the drum may rest on the carton. The glass's list says
# nothing about what sits two levels up: the weight of the whole column is the job of
# `max_top_load`, `max_stacked_items` and `max_stack_density`.
show("  a taller bay with a carton between",
     request([GLASS_RULED, crate("carton", "B"), DRUM], height="1500"))
