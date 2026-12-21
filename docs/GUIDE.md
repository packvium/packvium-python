# Guide

Task-oriented notes that apply to every Packvium package. Each section shows the JSON
request, which every engine reads the same way, and names the per-language entry points.
[PUBLIC-API.md](PUBLIC-API.md) is the full reference for every field mentioned here.

- [Common questions](#common-questions)
- [Choosing a solver profile](#choosing-a-solver-profile)
- [Pricing a shipment](#pricing-a-shipment)
- [Packaging that is not a rigid box](#packaging-that-is-not-a-rigid-box)
- [Revising a plan](#revising-a-plan)

## Common questions

Short answers to the questions asked most often of packing libraries. Each request below runs
unchanged in every package. Each answer lists the boxes opened, with their items counted by
type, and the items left out. Every recipe names an effort budget, so it gives the same
answer on a busy machine (see [Getting the same answer every time](#getting-the-same-answer-every-time)).
The examples gate runs each one and fails if its answer drifts.

### How many boxes, and which ones

List every item and every box type you have. A box type with no `quantity` can be opened as
many times as needed. The answer opens the fewest boxes it can, and then the tightest ones.

<!-- recipe: which-boxes -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [
    {"id": "book", "quantity": 6, "weight": "800 g", "dimensions": {"length": "300", "width": "200", "height": "50"}},
    {"id": "mug", "quantity": 4, "weight": "350 g", "dimensions": {"length": "120", "width": "120", "height": "100"}}
  ],
  "containers": [
    {"id": "small", "inner_dimensions": {"length": "300", "width": "200", "height": "200"}, "max_payload": "10 kg"},
    {"id": "large", "inner_dimensions": {"length": "400", "width": "300", "height": "300"}, "max_payload": "20 kg"}
  ]
}
```
```text
large#1: book x6, mug x4
unpacked: none
```

### The smallest box that fits

Offer every size. With the default objective the answer opens as few boxes as it can, then
prefers the box with the least room left over.

<!-- recipe: smallest-box -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 8, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [
    {"id": "small", "inner_dimensions": {"length": "200", "width": "200", "height": "200"}},
    {"id": "medium", "inner_dimensions": {"length": "300", "width": "300", "height": "300"}},
    {"id": "large", "inner_dimensions": {"length": "400", "width": "400", "height": "400"}}
  ]
}
```
```text
small#1: cube x8
unpacked: none
```

### The cheapest box that fits

Give each box type a `cost_minor` and choose `lowest_cost`. The answer leaves no item out to
save money; among answers that pack everything it takes the lowest total box cost.

<!-- recipe: cheapest-box -->
```json
{
  "configuration": {"objective": "lowest_cost", "time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 8, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [
    {"id": "small", "inner_dimensions": {"length": "200", "width": "200", "height": "200"}, "cost_minor": 400},
    {"id": "medium", "inner_dimensions": {"length": "300", "width": "300", "height": "300"}, "cost_minor": 150},
    {"id": "large", "inner_dimensions": {"length": "400", "width": "400", "height": "400"}, "cost_minor": 300}
  ]
}
```
```text
medium#1: cube x8
unpacked: none
```

The search is a heuristic. When two cheap boxes together cost less than one dear box that
holds everything, it does not always find the pair. To price by carrier charge instead of box
cost, see [Choosing boxes by carrier charge](#choosing-boxes-by-carrier-charge).

### How many units of one item fit in a box

Offer more units than can fit and allow one box (`"quantity": 1`). The packed count is the
answer, and the rest are reported as unpacked.

<!-- recipe: capacity effort -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 200, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [{"id": "box", "quantity": 1, "inner_dimensions": {"length": "600", "width": "400", "height": "400"}}]
}
```
```text
box#1: cube x96
unpacked: cube x104
candidates evaluated: 2293
```

At 200 units the Python package evaluates 2,293 candidate placements, well inside the budget.
Each engine counts its own work, so another package may report a different figure for the
same answer.
The work grows with the number of units offered, so offer a modest surplus rather than a huge
one. A request may offer at most 1,000,000 units in all.

### Keep it upright, and put nothing on top

`keep_upright` allows only the rotations that keep the item's height vertical. `stackable:
false` puts nothing on top of it.

<!-- recipe: upright-nothing-on-top -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cake", "quantity": 5, "keep_upright": true, "stackable": false,
             "dimensions": {"length": "300", "width": "300", "height": "150"}}],
  "containers": [{"id": "box", "inner_dimensions": {"length": "600", "width": "600", "height": "400"}}]
}
```
```text
box#1: cake x4
box#2: cake x1
unpacked: none
```

The box is tall enough for two layers, but with nothing allowed on top the fifth cake opens a
second box.

### Padding around items, and space kept free

`configuration.clearance` keeps that margin on every side of every item, against other items
and against the walls. It applies to the whole request: there is no per-item padding field.
Two 100 mm cubes side by side then need 240 mm.

<!-- recipe: clearance -->
```json
{
  "configuration": {"clearance": "10", "time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 4, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [{"id": "box", "inner_dimensions": {"length": "240", "width": "240", "height": "120"}}]
}
```
```text
box#1: cube x4
unpacked: none
```

To keep part of a box free, say for an ice pack, declare it as an obstacle. The obstacle's
`origin` is its corner nearest the container's origin. For a share of the volume rather than a
place, use `void_fill_reserve_ratio` on the container.

<!-- recipe: reserved-space -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 4, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [{"id": "box", "inner_dimensions": {"length": "300", "width": "200", "height": "100"},
                  "obstacles": [{"id": "ice-pack", "origin": {"x": "200", "y": "0", "z": "0"},
                                 "dimensions": {"length": "100", "width": "200", "height": "100"}}]}]
}
```
```text
box#1: cube x4
unpacked: none
```

### Is this packing valid?

To check placements that came from somewhere else, give them as `fixed_placements`. Each one
names the item and box type, the position of the item's corner nearest the box origin, and the
orientation. A placement that overlaps another, leaves the box or lacks support is refused
with the reason. A packing that passes is packed around, and its placements come back marked
`fixed`. Set `minimum_support_ratio` to require support.

<!-- recipe: validate-overlap -->
```json
{
  "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 2, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [{"id": "box", "inner_dimensions": {"length": "200", "width": "100", "height": "200"}}],
  "fixed_placements": [
    {"item_type": "cube", "container_type": "box", "position": {"x": "0", "y": "0", "z": "0"}, "orientation": "LWH"},
    {"item_type": "cube", "container_type": "box", "position": {"x": "50", "y": "0", "z": "0"}, "orientation": "LWH"}
  ]
}
```
```text
refused: invalid_fixed_placement: collision: cube#1 with cube#2
```

<!-- recipe: validate-support -->
```json
{
  "configuration": {"minimum_support_ratio": 0.5, "time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 1000000}},
  "items": [{"id": "cube", "quantity": 2, "dimensions": {"length": "100", "width": "100", "height": "100"}}],
  "containers": [{"id": "box", "inner_dimensions": {"length": "200", "width": "100", "height": "200"}}],
  "fixed_placements": [
    {"item_type": "cube", "container_type": "box", "position": {"x": "0", "y": "0", "z": "0"}, "orientation": "LWH"},
    {"item_type": "cube", "container_type": "box", "position": {"x": "100", "y": "0", "z": "100"}, "orientation": "LWH"}
  ]
}
```
```text
refused: invalid_fixed_placement: insufficient_support: cube#2: 0/2560000000000 < 0.500000
```

To judge a whole result document instead, one this library produced or one written in its
format, call `validate(request, result)`. It is described in each package's API reference.

## Choosing a solver profile

`configuration.solver_profile` picks how hard the search tries. When a request leaves it out,
every engine uses `balanced`.

| Profile | Use it when | What it runs |
| --- | --- | --- |
| `fast` | You need an answer in milliseconds, for example at checkout | One ordering and the engine's cheapest search |
| `balanced` | The default for most work | A few orderings with the extreme-point and layer searches |
| `quality` | You can wait for a better arrangement, for example when planning a truck | More orderings, more searches (homogeneous blocks, extreme points, maximal spaces, layers) and a beam over container plans |
| `exact_small` | The order is small and you want a proof when one exists | An exhaustive search for orders up to `exact_item_limit` items (7 by default), and `balanced` above that |

Over JSON, every profile has the same defaults: `time_limit_ms` 1000, eight orderings (one
under `fast`) and three alternatives. `quality` also raises the candidates per item and the
beam width to 16. To get more search, raise these values in the request.

The typed constructors in Python and PHP set more per profile:

| Constructor | `time_limit_ms` | Alternatives | Orderings |
| --- | --- | --- | --- |
| `fast()` | 200 | 1 | 1 |
| default (`balanced`) | 1000 | 3 | 8 |
| `quality()` | 5000 | 5 | 24 |
| `exact_small()` (PHP `exactSmall()`) | 10000 | 3 | 8 |

Rust's `PackingConfig::default()` matches the JSON defaults.

Two engines read the profiles their own way. Rust caps `balanced` at six orderings, gives
`quality` at least twelve, and runs its exact search under every profile when the order is
small enough. The JavaScript fallback starts its exact search only when the request pins
`solvers: ["exact_small"]`. Its `exact_small` profile runs the `balanced` searches without the
extra block start.

### Getting the same answer every time

A time limit stops the search at a point that depends on how busy the machine is. For a
reproducible answer, bound the search by counted work and keep the time limit as a safety
fuse:

```json
"configuration": {
  "solver_profile": "balanced",
  "effort_budget": {"max_search_nodes": 20000},
  "time_limit_ms": 60000
}
```

### What the time limit covers

`time_limit_ms` bounds the search, not the whole call. The clock starts when the first solver
starts, after the request is parsed, the fixed placements are admitted and the objective's
lower bound is computed. Validating the answer and explaining unpacked items run after the
search, outside the limit. Every engine draws the line in the same place.

So a call can take longer than its `time_limit_ms`, most visibly in PHP on a large request
with validation on, where 5.4 s against a 1 s limit has been measured. If you need a
bound on the whole call, set it in your own code, for example as a process or request timeout.

## Pricing a shipment

Packvium prices a shipment in two separate ways. They use different tariff shapes, and
nothing converts one into the other.

| | The commerce API (`quote`) | A container `rate_table` |
| --- | --- | --- |
| Question it answers | What does this parcel cost with this carrier, today? | Which way of packing the order costs least to ship? |
| Input | A tariff document: a rate per dimensional kilogram per zone, a minimum charge, a fuel surcharge and accessorials | Weight brackets and prices on each container of a packing request |
| Output | A `RateBreakdown` with `total_minor` and every step of the charge | The packing whose carrier charge ranks lowest, with that charge in `score[1]` |
| Use it for | Showing a price, auditing an invoice, pinning a tariff version | Choosing boxes by what the carrier will bill |

A typical checkout uses both. It packs the order with a `rate_table` objective to choose the
boxes, then quotes the chosen parcels against the pinned tariff to show the price.

### Quoting a parcel

| Language | Entry point |
| --- | --- |
| Python | `packvium.commerce.quote(document, request)` |
| PHP | `Packvium\Commerce\quote($document, $request)` |
| Rust | `packvium_core::commerce::quote_json(&json)`, where `json` is `{"document": ..., "request": ...}` |
| Node | `commerce.quote(document, request)` from `@packvium/engine` |
| Browser | `commerce.quote(document, request)` from `@packvium/browser`, awaited after `init()` |

```python
from packvium.commerce import quote

answer = quote(document, {
    "carrier_id": "acme", "service_id": "ground", "tariff_version": 1,
    "zone": "zone-a", "actual_weight_g": 1200, "volume_mm3": 6_000_000,
    "requested_accessorials": ["liftgate"],
})
print(answer["quote"]["total_minor"])   # 1258
```

The request names exactly one of `tariff_version` or `as_of`. A refusal comes back as
`status: "rejected"` with a code such as `tariff_not_found` or `unavailable_zone`, not as an
exception. [COMMERCE-API.md](COMMERCE-API.md) describes the document and every result shape.

### Choosing boxes by carrier charge

Give each container a `rate_table` and choose an objective:

```json
"configuration": {
  "objective": "lowest_landed_cost",
  "dimensional_weight_divisor": 5000,
  "dimensional_weight_length_unit": "cm",
  "dimensional_weight_weight_unit": "kg"
},
"containers": [
  {"id": "snug", "inner_dimensions": {"length": "300", "width": "300", "height": "300"},
   "max_payload": "20 kg",
   "rate_table": {"weight_brackets_g": [6000, 20000], "prices_minor": [2400, 3100]}},
  {"id": "roomy", "inner_dimensions": {"length": "400", "width": "400", "height": "400"},
   "max_payload": "20 kg",
   "rate_table": {"weight_brackets_g": [6000, 20000], "prices_minor": [900, 1500]}}
]
```

This is the `objectives` example in every package. The roomy box bills heavier (12,800 g
dimensional against 5,400 g), yet it wins, because the snug box's carrier charges a steep
first bracket. Ranking by weight would pick the snug box.

`weight_brackets_g` are ascending upper bounds in grams, and `prices_minor` has one price per
bracket. The optional `minimum_charge_minor` is applied to the bracket price, and the optional
`fuel_surcharge_permille` is added on top, rounded up. A billed weight above the last bracket
is refused rather than charged at the top price.

| Objective | Ranks packings by, after the number of unpacked items | Needs |
| --- | --- | --- |
| `lowest_cost` | The sum of each container's own `cost_minor` (what the boxes cost you) | Nothing extra |
| `shipping_cost` | The total billed weight, the larger of gross and dimensional weight | `dimensional_weight_divisor` |
| `lowest_landed_cost` | The total carrier charge through each container's `rate_table` | `dimensional_weight_divisor` and a `rate_table` on every container |

Dimensional weight is computed from a container's `outer_dimensions` when it declares them,
and from its `inner_dimensions` otherwise. Under `lowest_landed_cost` the charge is reported in
minor units as `score[1]`. Under `shipping_cost`, `score[1]` is in internal weight ticks, not in
grams.

### Currency and the money ceiling

The request's `currency` is echoed in the result and never converted. A `rate_table` may
declare its own `currency`, which must then equal the request's.

Every amount is an exact integer in minor units, at most `9007199254740991` (2^53 - 1). A rate
table whose top price passes it is refused, and so is a request whose dearest possible set of
containers would pass it in total. [ERRORS.md](ERRORS.md) lists the exact refusals.

## Packaging that is not a rigid box

Three container features change what "fits" means. All four engines implement each of them.
Each package's `examples/` directory shows them working; the file is named in the table.

| Feature | Field | Example |
| --- | --- | --- |
| A pallet whose load may hang over the deck | `pallet_overhang_limit` | `constraints` (Python, Rust), `limits` (Node), `packaging` (PHP) |
| A mailer or a gusseted bag | `deformable_boundary` | `shapes` (Python, Rust), `limits` (Node), `packaging` (PHP) |
| A box cut to size by a packaging machine | `made_to_measure` | `revisions` (every engine) |

### Pallet overhang

```json
{"id": "pallet",
 "inner_dimensions": {"length": "1200", "width": "800", "height": "1000"},
 "max_payload": "1000 kg",
 "pallet_overhang_limit": {"length": "50", "width": "50"}}
```

`length` is the overhang allowed at each end and `width` the overhang at each side, in the
request's units. Both are required, and zero forbids overhang on that axis.

Placements are measured from the corner of the overhang zone, not from the corner of the deck.
In the request above the deck starts at (50, 50), and a 1250 × 850 mm crate that needs the
overhang sits at (25, 25). A load that fits on the deck sits flush with the deck's near edge,
and a load that needs overhang is centred, so it uses as little overhang as it can. Only the
deck carries weight: a floor placement's support ratio is its overlap with the deck.

The result reports:
- `achieved_dimensions`: the deck grown by the overhang actually used, at the load's height;
- `inner_dimensions` and `outer_dimensions`: the declared values, unchanged.

The billed size, per horizontal axis, is the larger of the declared footprint and the grown
deck. The typed APIs return it as `billed_dimensions`.

A pallet with an overhang limit cannot also have doors (`access_directions`), `axles`,
`obstacles`, a positive `void_fill_reserve_ratio`, `made_to_measure`, or items with a
`stop_index`. Those combinations are refused as `unsupported_feature`. A bag with an overhang
limit is refused as `not_allowed`.

### Bags

A bag is a container whose `deformable_boundary` says how its sheets fold around the load:

```json
{"id": "pouch", "quantity": 1,
 "inner_dimensions": {"length": "300", "width": "150", "height": "100"},
 "deformable_boundary": {"kind": "gusseted_bag", "bottom_gusset_depth": "60",
                         "orientation": "standing"}}
```

| Kind | What it models | The load fits when |
| --- | --- | --- |
| `flat_bag` | A two-sheet mailer | `a + c <= L` and `b + c <= W` |
| `gusseted_bag` with `side_gusset_depth` G | A bag with side folds | `b + c <= W + G` |
| `gusseted_bag` with `bottom_gusset_depth` K | A bag with a bottom fold | `2(a + c) <= 2L + K` |

Here `a`, `b` and `c` are the length, width and height of the box that bounds the load, and
`L`, `W` are the bag's declared inner length and width. G is at most `W`, and K at most `2L`.
A bag may have both gussets.

With a bottom gusset, `"orientation": "standing"` stands the bag on its opened bottom, like a
pouch. It is then packed in a `W x H x L` frame, and the two loops read `a + b <= W + G` and
`2(b + c) <= 2L + K`. A standing bag without a bottom gusset is refused.

The result's `achieved_dimensions` is the bounding box of the load, in the standing frame for
a standing bag, while `inner_dimensions` echoes the declared size. Billing uses
`achieved_dimensions`.

A bag cannot have `obstacles`, `axles`, `access_directions`, `max_stack_density`,
`outer_dimensions`, a positive `void_fill_reserve_ratio`, `made_to_measure` or a
`pallet_overhang_limit`. Each is refused as `not_allowed`. A set of fixed placements that does
not fit the girth is refused with `bag_girth_exceeded`.

### Boxes cut to size

A `made_to_measure` container is a packaging machine. Its `inner_dimensions` is the largest
box it can cut, and each packed container is the box cut for its load:

```json
{"id": "machine", "cost_minor": 40,
 "inner_dimensions": {"length": "1510", "width": "1510", "height": "1510"},
 "made_to_measure": {
   "minimum": {"length": "60", "width": "60", "height": "60"},
   "increment": {"length": "25", "width": "25", "height": "25"},
   "cost_per_square_metre_minor": 1000,
   "tare_per_square_metre": "500",
   "outer_allowance": {"length": "3", "width": "3", "height": "3"}}}
```

`minimum` and `increment` are required on every axis, and `inner_dimensions` minus `minimum`
must be a multiple of `increment`. Setting `minimum` equal to `inner_dimensions` pins that axis.

The result reports:
- `achieved_dimensions`: the extent of the load;
- `inner_dimensions`: that extent rounded up onto the machine's grid;
- `outer_dimensions`: the inner size plus `outer_allowance`;
- a `made_to_measure` block with the box's `cost_minor` and `tare_weight`. The cost is the
  container's own `cost_minor` plus the board price times the box's surface area. Both count
  in every objective and in `gross_weight`.

No optimality bound is stated for a request with a made-to-measure container, so its answers
never claim `proven_optimal`. A made-to-measure container cannot have `outer_dimensions`, a
`deformable_boundary`, `axles`, `obstacles`, fixed placements or a `pallet_overhang_limit`.

## Revising a plan

A revision records what changed after a plan was approved, such as a missing item or a
substituted box, and derives the next request from it. Each revision names its parent by
digest, so the whole history can be checked later.

### The steps

1. Make the root revision from the original request.
2. Pack it, and keep the approved artifact (the operational artifact of the answer you used).
3. When something changes, derive the next revision from the parent, that artifact and a list
   of events.
4. Pack the derived request. It is an ordinary request, so any engine can solve it.
5. Verify the chain whenever you need to prove what happened.

### Events

Every event has a `type` and a `sequence` that continues the chain. Unknown fields are
refused.

| `type` | Fields | Effect on the next request |
| --- | --- | --- |
| `item_missing` | `item_type`, `quantity` (at least 1) | Lowers that item's quantity |
| `container_substituted` | `container_type`, `replacement` (a container with its own `id`) | Replaces the container type |
| `placement_locked` | `placement`: `item_type`, `container_type`, and optionally `container_instance`, `position`, `orientation`, `placement_id` | Adds the placement to `fixed_placements` |
| `placement_verified` | the same `placement` | The same as `placement_locked` |

```json
[{"sequence": 1, "type": "placement_locked",
  "placement": {"item_type": "cube", "container_type": "tote", "container_instance": 1,
                "position": {"x": "0", "y": "0", "z": "0"}, "orientation": "LWH"}},
 {"sequence": 2, "type": "item_missing", "item_type": "slab", "quantity": 1}]
```

A conflicting event is refused as `event_conflict`: an unknown id, more fixed placements than
the remaining quantity, or substituting a container that holds fixed placements. Other
refusals are `invalid_revision`, `invalid_event` and `invalid_artifact`.

### Entry points

| Step | Python (`packvium.revisions`) | PHP (`PlanRevision::`) | Rust (`revisions`) | Node (`@packvium/engine/revisions.js`) |
| --- | --- | --- | --- | --- |
| Root | `root_revision` | `root` | `root_revision_json` | `rootRevision` |
| Derive | `derive_revision` | `derive` | `derive_revision_json` | `deriveRevision` |
| Apply events only | `apply_events` | `applyEvents` | `apply_events_json` | `applyEvents` |
| Turn cut boxes into stock | `stock_cut_boxes` | `stockCutBoxes` | `stock_cut_boxes_json` | `stockCutBoxes` |
| Verify | `verify_revision_chain` | `verifyChain` | `verify_revision_chain_json` | `verifyRevisionChain` |

`@packvium/browser` does not include revisions.

When a revision is derived, a box a made-to-measure machine cut for the approved plan becomes
a stock container named `<type>@<revision>#<instance>`, so the next solve keeps it.
`verify_revision_chain` needs the approved artifacts to check this.

### Revision events and placement locks

Python also has placement locks (`packvium.locks`). They are different from the
`placement_locked` event:

- `placement_locked` is part of the JSON contract in all four engines. It changes the request
  by adding a fixed placement, and the next solve is ordinary.
- A placement lock is a Python-only constraint passed to `resolve_with_locks`. It leaves the
  request unchanged and reports, per lock, whether the new answer kept the placement.

Use the event when the history has to travel between systems or languages, and a lock when a
Python service only wants to prefer an earlier placement.
