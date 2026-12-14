"""Policy rules: eligibility that carries a name, a version and a site.

Run it:

    PYTHONPATH=src python3 examples/policy.py

Tags already say "these two never share a box" (`incompatible_tags`) and "this item needs
that kind of box" (`eligible_container_tags`). A compliance team needs more than the rule.
It needs to know which rule refused an item, which version of it, and that a rule written
for one warehouse does not fire in another.

The request's `policy` carries that. Each rule has an `id`, a `version`, an `effective_at`
and a `priority`, and names exactly one form. This example uses two:

- `separate_tags`: no container may hold both tags.
- `require_container_tag`: an item with `item_tag` may only enter a container with
  `container_tag`.

A rule may be scoped with `applies_to`, here to one `facility`. The request says which
facility it ships from in `policy.shipment`.

This is not the commerce `evaluate_policy` that fulfilment.py uses. That one answers a
question about a shipment (may this order fly?) before any packing. This one is part of the
packing request and constrains every placement.
"""

from __future__ import annotations

from packvium import pack_from_dict

# Counted work decides where the search stops, so a busy host cannot change the answer.
# The wall clock is only a safety fuse against a genuine hang. `lowest_cost` makes the
# cheap carton the natural choice, so any move into the dearer box is the policy's doing.
CONFIGURATION = {"objective": "lowest_cost", "time_limit_ms": 60_000,
                 "effort_budget": {"max_restarts": 8}}

ITEMS = [
    {"id": "power-bank", "quantity": 1, "weight": "400 g", "tags": ["lithium"],
     "dimensions": {"length": "150", "width": "80", "height": "30"}},
    {"id": "bleach", "quantity": 1, "weight": "1100 g", "tags": ["chemical"],
     "dimensions": {"length": "90", "width": "90", "height": "250"}},
    {"id": "coffee", "quantity": 2, "weight": "1 kg", "tags": ["food"],
     "dimensions": {"length": "120", "width": "80", "height": "220"}},
]

CARTON = {"id": "carton", "cost_minor": 80, "max_payload": "15 kg",
          "inner_dimensions": {"length": "400", "width": "300", "height": "300"}}
DG_BOX = {"id": "dg-box", "cost_minor": 450, "max_payload": "10 kg", "tags": ["dangerous_goods"],
          "inner_dimensions": {"length": "300", "width": "200", "height": "200"}}

RULES = [
    {"id": "chemicals-apart-from-food", "version": 1, "effective_at": 0, "priority": 10,
     "separate_tags": {"tag": "chemical", "from_tag": "food"}},
    # Only the Hamburg site's carrier insists on a rated box for lithium cells.
    {"id": "lithium-in-dg-box", "version": 1, "effective_at": 0, "priority": 20,
     "applies_to": {"facility": "hamburg"},
     "require_container_tag": {"item_tag": "lithium", "container_tag": "dangerous_goods"}},
]


def pack(shipment: dict | None, containers: list[dict], rules: list[dict] = RULES) -> dict:
    # `as_of` is request data, never the host clock: reading a clock would let one request
    # pack differently on different days.
    policy: dict = {"as_of": 0, "rules": rules}
    if shipment is not None:
        policy["shipment"] = shipment
    return pack_from_dict({"units": {"length": "mm"}, "configuration": CONFIGURATION,
                           "items": ITEMS, "containers": containers, "policy": policy})


def show(label: str, result: dict) -> None:
    print(f"{label}: cost {result['score'][1]}")
    for container in result["containers"]:
        contents = ", ".join(sorted(placement["item_type"] for placement in container["placements"]))
        print(f"    {container['container_type']:7s} {contents}")
    for unpacked in result["unpacked_items"]:
        print(f"    left behind: {unpacked['item_id']} ({unpacked['reason']}, {unpacked['proof']['level']})")
        for detail in unpacked["details"]:
            print(f"      {detail}")


print("one order, packed four ways")
show("  no rules at all", pack(None, [CARTON, DG_BOX], rules=[]))
show("  from hamburg", pack({"facility": "hamburg"}, [CARTON, DG_BOX]))
show("  from munich", pack({"facility": "munich"}, [CARTON, DG_BOX]))
show("  facility not stated", pack(None, [CARTON, DG_BOX]))

# Without rules everything shares one carton. `separate_tags` applies everywhere, so the
# bleach always gets a carton of its own. `require_container_tag` applies only in Hamburg,
# where the power bank moves into the dearer rated box.
#
# A facility nobody stated is not a wildcard. A rule that names a facility never takes
# part in a shipment that does not declare one, so a missing fact cannot quietly switch a
# site's rule on everywhere.

# When no offered container can ever satisfy a rule, the refusal is proven from the
# request alone and cites the rule as `id@version`. Hamburg without its rated box:
print("\nhamburg, no dangerous-goods box in stock")
show("  carton only", pack({"facility": "hamburg"}, [CARTON]))

# A segregation rule never proves an item unplaceable: whether the bleach fits depends on
# what else was packed. With one carton left in stock the bleach is left behind, and its
# reason is the stock that ran out, inferred rather than proven. Only a rule no offered
# container can ever satisfy is cited on the item itself.
print("\none carton left in stock")
show("  from munich", pack({"facility": "munich"}, [{**CARTON, "quantity": 1}]))
