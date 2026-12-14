"""Constraints: how to say "this may not go there" and get told why.

Run it:

    PYTHONPATH=src python3 examples/constraints.py

The solver's job is not only to fit boxes. Most real packing rules are refusals -- this
side up, nothing on top of that, keep the chemicals away from the food -- and the useful
part of the answer is often the item that did *not* fit and the reason it did not.

Every constraint here is a field on `Item` or `Container`. None of them needs a custom
class, and none of them changes how you call `pack`.
"""

from packvium import (
    Container,
    Dimensions,
    Item,
    Length,
    OverhangLimit,
    Packer,
    PackingConfig,
    Rotation,
    explain_unpacked_item,
)

#: An example must not change answer merely because the host was busy. These solves need
#: a fraction of the budget; the generous wall-clock value is only a safety fuse, so a
#: loaded machine cannot cut the multi-start portfolio short and let a different start win.
SAFETY_FUSE_MS = 60_000

items = [
    # `keep_upright` forbids every rotation that would tip the item over. An open tub of
    # paint is the usual reason.
    Item.create(
        "paint",
        Dimensions.mm("200", "200", "250"),
        "5 kg",
        quantity=2,
        keep_upright=True,
    ),
    # `must_be_on_floor` keeps the item on the container floor, and `max_top_load` caps
    # what may rest directly on it. Note "directly": this is not a whole-stack limit.
    Item.create(
        "glass-panel",
        Dimensions.mm("400", "300", "40"),
        "8 kg",
        quantity=1,
        must_be_on_floor=True,
        max_top_load="2 kg",
    ),
    # `stackable=False` means nothing may be placed on this item at all.
    Item.create(
        "cake",
        Dimensions.mm("250", "250", "150"),
        "1 kg",
        quantity=1,
        stackable=False,
    ),
    # Tags are how two items refuse each other. `incompatible_tags` is checked both ways,
    # so tagging one side is enough.
    Item.create(
        "bleach",
        Dimensions.mm("120", "120", "300"),
        "2 kg",
        quantity=2,
        tags=("hazmat",),
        incompatible_tags=("food",),
    ),
    Item.create(
        "flour",
        Dimensions.mm("200", "150", "100"),
        "1500 g",
        quantity=3,
        tags=("food",),
    ),
    # Longer than the crate's longest inner edge in every orientation, so no solver can
    # place it. It is here to show what a refusal looks like.
    Item.create("ladder", Dimensions.mm("1800", "300", "100"), "6 kg", quantity=1),
]

containers = [
    # `max_payload` is the weight the container may carry, excluding its own tare.
    Container.create(
        "crate",
        Dimensions.mm("600", "500", "500"),
        tare_weight="3 kg",
        max_payload="25 kg",
        cost_minor=400,
    ),
]

result = Packer(PackingConfig.balanced(time_limit_ms=SAFETY_FUSE_MS)).pack(items, containers)


def millimetres(ticks: int) -> str:
    """Positions are exact integers in 1/16000 mm; render them for a human."""
    return f"{ticks / Length.TICKS_PER_MM:g}"


print(f"status: {result.status.value}")
print(f"containers opened: {len(result.containers)}")

for index, packed in enumerate(result.containers, start=1):
    print(f"\ncrate #{index} ({packed.container.id}): {len(packed.placements)} placement(s)")
    for placement in packed.placements:
        position = placement.position
        print(
            f"  {placement.instance.item.id:12s} at "
            f"({millimetres(position.x)}, {millimetres(position.y)}, {millimetres(position.z)}) mm"
        )

# Two crates for a load that would fit in one by volume: `bleach` is tagged `hazmat` and
# refuses `food`, so it cannot share a container with `flour`. Nothing asked the solver
# to open a second crate -- the constraint did.

# The refusals are the interesting half. `explain_unpacked_item` turns the structured
# reason into a sentence, so you can show a human why their order will not ship as one
# box without teaching them the reason codes.
if result.unpacked:
    print("\nnot packed:")
    for unpacked in result.unpacked:
        print(f"  {unpacked.instance.item.id:12s} {explain_unpacked_item(unpacked)}")
else:
    print("\neverything fitted -- widen the crate or add items to see a refusal explained")




# ------------------------------------------------------------- one rule at a time
#
# The four rules below are each shown twice: the same items, the same container, once
# without the rule and once with it. A constraint you cannot watch change the answer is
# one the reader has to take on faith, and the pair makes the rule -- rather than the
# geometry -- provably the reason.
#
# Note what "the rule bit" looks like. Only sometimes is it a refusal; more often the
# solver satisfies the rule by opening another container, which costs money and is the
# answer you actually wanted to see coming. So both numbers are printed.

def compare(rule: str, without: list[Item], with_rule: list[Item], containers: list[Container]) -> None:
    print(f"\n{rule}")
    for label, variant in (("without the rule", without), ("with the rule   ", with_rule)):
        outcome = Packer(PackingConfig.balanced(time_limit_ms=SAFETY_FUSE_MS)).pack(variant, containers)
        placements = sum(len(container.placements) for container in outcome.containers)
        print(
            f"  {label}: {len(outcome.containers)} container(s), "
            f"{placements} placed, {len(outcome.unpacked)} refused"
        )
        for unpacked in outcome.unpacked:
            print(f"      {explain_unpacked_item(unpacked)}")


shelf = [Container.create("shelf", Dimensions.mm("800", "400", "500"), max_payload="40 kg")]

# `allowed_rotations` narrows the six orientations to the ones you permit, and
# `Rotation.upright()` is the pair that keeps the item's own height vertical -- what you
# want for anything with a printed face or an open top. The pole is 700 mm tall and the
# shelf is 500 mm deep, so it fits only by being laid down, which is what this forbids.
pole = Dimensions.mm("90", "90", "700")
compare(
    "allowed_rotations -- a pole that only fits lying down, forbidden from lying down",
    [Item.create("pole", pole, "1 kg")],
    [Item.create("pole", pole, "1 kg", allowed_rotations=Rotation.upright())],
    shelf,
)

# `max_stacked_items` caps how many units may sit above one item -- a pallet-pattern
# rule ("three high, no more"), not a weight limit. The column below is one tin wide, so
# height is the only way to fit more, and the second container is the price of the cap.
column = [Container.create("column", Dimensions.mm("160", "160", "600"), max_payload="40 kg")]
tin = Dimensions.mm("150", "150", "120")
compare(
    "max_stacked_items -- five tins fit in one column; three-high needs two columns",
    [Item.create("tin", tin, "800 g", quantity=5)],
    [Item.create("tin", tin, "800 g", quantity=5, max_stacked_items=3)],
    column,
)

# `minimum_support_ratio` is how much of an item's base must rest on something solid.
# The plinth stands on the floor and covers a quarter of the ledge, and the ledge is too
# shallow for the slab to stand on edge -- so the only place the slab fits is perched on
# the plinth, on a quarter of its base. At 0.9 that is refused and a second ledge opens.
ledge = [Container.create("ledge", Dimensions.mm("400", "400", "350"), max_payload="40 kg")]
plinth = Item.create("plinth", Dimensions.mm("200", "200", "300"), "5 kg", must_be_on_floor=True)
slab = Dimensions.mm("400", "400", "60")
compare(
    "minimum_support_ratio -- a slab perched on a quarter of its base",
    [plinth, Item.create("slab", slab, "9 kg")],
    [plinth, Item.create("slab", slab, "9 kg", minimum_support_ratio=0.9)],
    ledge,
)

# `group` is atomic: every member ships in one container or none of them does. The third
# part is deliberately too long for the shelf, so it takes the other two down with it
# rather than shipping two thirds of an assembly nobody can use.
parts = [
    Dimensions.mm("200", "200", "100"),
    Dimensions.mm("200", "200", "100"),
    Dimensions.mm("900", "100", "100"),
]
compare(
    "group -- one member cannot be placed, so none of them is",
    [Item.create(f"kit-{n}", d, "2 kg") for n, d in enumerate(parts, start=1)],
    [Item.create(f"kit-{n}", d, "2 kg", group="assembly") for n, d in enumerate(parts, start=1)],
    shelf,
)

# Every reason code above is a fact about the request, not a solver failure -- which is
# why `explain_unpacked_item` can turn it into a sentence a customer is allowed to read.


# ------------------------------------------------------------ a load past the deck
#
# A pallet is not a box: goods may stand a little past its deck edge, and logistics
# practice allows a stated amount. `pallet_overhang_limit` says how much -- `length` at each
# end and `width` at each side. The crate below is 50 mm longer and 50 mm wider than the
# euro pallet's deck, so without a limit it fits nowhere; with 50 mm allowed it overhangs
# 25 mm all round.
#
# Only the deck bears weight, so the crate's `support_ratio` is the share of its base on
# the deck, and a `minimum_support_ratio` still applies to it. Coordinates are measured from
# the corner of the overhang zone, so the deck starts at (50, 50) here, and the packed
# pallet reports `achieved_dimensions` -- the deck grown by the overhang actually used --
# beside its declared ones. A load the deck holds is never overhung.
print("\npallet_overhang_limit")
oversized = [Item.create("crate", Dimensions.mm("1250", "850", "400"), "10 kg")]
for label, limit in (("no limit", None), ("50 mm each way", OverhangLimit(Length.mm("50"), Length.mm("50")))):
    pallet = Container.create("euro", Dimensions.mm("1200", "800", "1000"), max_payload="1000 kg",
                              pallet_overhang_limit=limit)
    outcome = Packer(PackingConfig.balanced(time_limit_ms=SAFETY_FUSE_MS, minimum_support_ratio=0.75)).pack(
        oversized, [pallet])
    print(f"  {label + ':':16s} {len(outcome.containers)} pallet(s), {len(outcome.unpacked)} refused")
    for packed in outcome.to_dict()["containers"]:
        achieved = packed["achieved_dimensions"]
        placement = packed["placements"][0]
        print(f"      achieved {achieved['length']['value']} x {achieved['width']['value']} mm,"
              f" crate at ({placement['position']['x']['value']}, {placement['position']['y']['value']}),"
              f" support_ratio {placement['support_ratio']}")


# ------------------------------------------------------------ what an item rests on
#
# `ground_contact_rule` says how many items an item above the floor may rest on. `single`
# means exactly one supporter, `multiple` at least two, and `covered` puts all four base
# corners over supporters. The default checks nothing.
#
# A plank spans the shelf, and two blocks fill its floor. With no rule the plank bridges
# both blocks. Under `single` that is two supporters, so the plank moves to a shelf of its
# own. `must_be_on_floor` on the blocks keeps the solver from laying the plank down first.
span = [Container.create("span", Dimensions.mm("400", "100", "150"), max_payload="40 kg")]
blocks = Item.create("block", Dimensions.mm("200", "100", "100"), "2 kg", quantity=2, must_be_on_floor=True)
plank = Dimensions.mm("400", "100", "40")
compare(
    "ground_contact_rule: a plank across two blocks, then allowed one supporter",
    [blocks, Item.create("plank", plank, "1 kg")],
    [blocks, Item.create("plank", plank, "1 kg", ground_contact_rule="single")],
    span,
)


# ------------------------------------------------------------ floor loading
#
# `max_stack_density` is a container rule: the weight any unit may bear through its own
# footprint, itself included, per square metre. The tins are those of the
# `max_stacked_items` pair above, 800 g on a 150 x 150 mm footprint (0.0225 m2). Three
# high, the bottom tin carries 2.4 kg, which is 106.7 kg/m2. Four high it carries 3.2 kg,
# which is 142.2 kg/m2. So a 120 kg/m2 limit stops each column at three, as the item cap
# did, but for a reason that scales with weight rather than count.
print("\nmax_stack_density")
for label, density in (("no limit", None), ("120 kg per m2", "120 kg")):
    floor = Container.create("column", Dimensions.mm("160", "160", "600"), max_payload="40 kg",
                             max_stack_density=density)
    outcome = Packer(PackingConfig.balanced(time_limit_ms=SAFETY_FUSE_MS)).pack(
        [Item.create("tin", tin, "800 g", quantity=5)], [floor])
    heights = [len(packed.placements) for packed in outcome.containers]
    print(f"  {label + ':':16s} {len(outcome.containers)} column(s), tins per column {heights}")
