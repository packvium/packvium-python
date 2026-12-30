# Packvium for Python

Deterministic 3D bin packing and cartonization in pure Python. No runtime dependencies,
and exact integer geometry instead of floats.

Use it to pick the smallest carton for an order, build a pallet, load a shipping container,
or load a truck within its axle ratings and delivery-stop order. Every answer comes back as
coordinates and rotations for each item, with a reason for anything that did not fit.

> **Version 1.15.0: the public API is frozen.** Field names, status codes and the
> objective vector do not change without a major version. A minor release can still refuse a
> request an earlier one accepted, or return a different valid answer, so read
> [docs/UPGRADING.md](https://github.com/packvium/packvium-python/blob/main/docs/UPGRADING.md) before you upgrade.
> Read [docs/GUARANTEES.md](https://github.com/packvium/packvium-python/blob/main/docs/GUARANTEES.md) before relying on a result.

## Install

```bash
pip install packvium
```

Python 3.9 or newer. Nothing else is installed with it.

## Quick start

```python
from packvium import Container, Dimensions, Item, Packer, PackingConfig

result = Packer(PackingConfig.balanced()).pack(
    items=[Item.create("book", Dimensions.mm("210", "140", "30"), quantity=4)],
    containers=[Container.create("box", Dimensions.mm("400", "300", "250"))],
)

print(result.status.value)                # feasible
for container in result.containers:
    for placement in container.placements:
        print(placement.instance.id, placement.position, placement.rotation.value)
```

The same request as JSON, through the function every Packvium engine shares, or through the
command line, which reads a request on standard input:

```python
from packvium import pack_from_dict

result = pack_from_dict({
    "items": [{"id": "book", "quantity": 4, "dimensions": {"length": "210", "width": "140", "height": "30"}}],
    "containers": [{"id": "box", "inner_dimensions": {"length": "400", "width": "300", "height": "250"}}],
})
```

```bash
echo '{"items":[{"id":"box","quantity":8,"dimensions":{"length":"50","width":"50","height":"50"}}],
       "containers":[{"id":"carton","inner_dimensions":{"length":"100","width":"100","height":"100"}}]}' \
  | python -m packvium
```

The result is the same in both forms: `status`, the containers that were opened with a
placement for every unit, and `unpacked_items` with a reason for each item left out.

## Using it in your project

Two examples are written the way application code is written, with your own product and
order records on one side and the library call in the middle. Start from the one closer to
what you are building.

| You are building | Start from | What it does |
| --- | --- | --- |
| A checkout or cart page | [`checkout.py`](https://github.com/packvium/packvium-python/blob/main/examples/checkout.py) | Maps a cart onto a request, picks the cheapest cartons, and reads the parcels back for the page. Two functions hold everything Packvium-specific. |
| A warehouse or fulfilment job | [`fulfilment.py`](https://github.com/packvium/packvium-python/blob/main/examples/fulfilment.py) | Runs an order from paid to labelled: a shipping rule picks the carrier service, the order is packed under its constraints, `validate` checks the plan, and every parcel is priced from a pinned tariff. |
| An HTTP endpoint that packs | [`errors.py`](https://github.com/packvium/packvium-python/blob/main/examples/errors.py) | Turns each kind of refused request into a 422 that names the item and the value. |
| A dock or driver screen | [`execution.py`](https://github.com/packvium/packvium-python/blob/main/examples/execution.py), [`trucking.py`](https://github.com/packvium/packvium-python/blob/main/examples/trucking.py) | Turns a result into numbered loading steps, and loads a van by stop and axle rating. |

Rules that most projects need on day one:

- An item that does not fit is not an error. The result lists it in `unpacked_items` with a
  reason, and everything else is still packed.
- Support is not required by default: `minimum_support_ratio` is 0, so an item may rest on
  nothing above the container floor, and the result then says so in `warnings`
  (`unsupported_placements: N placement(s) rest on nothing above the container floor; ...`).
  To require support, set it above 0: `PackingConfig.balanced(minimum_support_ratio=0.75)`,
  or `"configuration": {"minimum_support_ratio": 0.75}` in JSON.
- Set an `effort_budget` for any answer you store or show twice. See
  [Getting the same answer every time](#getting-the-same-answer-every-time).

## Errors

A request that no engine may answer raises `packvium.InvalidRequestError`, a `ValueError`,
before anything is solved. It names the problem instead of describing it:

```python
from packvium import InvalidRequestError, pack_from_dict

try:
    result = pack_from_dict(request)
except InvalidRequestError as error:
    error.code     # "invalid_request"
    error.reason   # "below_minimum"
    error.field    # "/items/0/quantity" -- a JSON Pointer into your request
    str(error)     # "invalid_request: /items/0/quantity: must be at least 1"
```

`reason` is one of `missing_field`, `wrong_type`, `below_minimum`, `above_maximum`,
`negative_measure`, `invalid_unit`, `duplicate_id`, `not_allowed` or `invalid_value`.
`FixedPlacementError` is a subclass, with code `invalid_fixed_placement` and reason
`malformed`, `invalid_value` (a `placement_id` that is not the entry's own, or a signed
orientation on an item that is not a `convex_hull`) or `cannot_hold`. The message is the same
in every Packvium engine. Branch on `reason` and `field`, and show the message to a person.

A request that breaks several rules reports the first one, in a fixed order that does not
depend on how the request was written. A field this engine does not implement yet raises
`UnsupportedFeatureError` before any request error.

The commerce API raises `packvium.commerce.CommerceInputError` for a tariff document or
quote request that is not well formed.
[docs/ERRORS.md](https://github.com/packvium/packvium-python/blob/main/docs/ERRORS.md)
lists every reason, the order and how to handle each case.

An unknown `objective` or `access_directions` value in a request is refused with
reason `not_allowed` and the JSON Pointer of the bad value (direct domain model constructors
raise `UnknownObjectiveError` or `InvalidDirectionError`). A request that is
valid but does not fit completely is not an error: the result lists what was left out, and
why, in `unpacked_items`. `errors.py` turns all of these into HTTP responses.

## Checking a result

*New in 1.7.0.*

`packvium.validate` checks a result against the request it answers, from the JSON documents
alone: geometry, support and load, accounting, the result's facts and its score. It is the
reference validator every Packvium package exports a port of, so they all return the same
issues, code and detail:

```python
from packvium import MalformedResult, pack_from_dict, validate

issues = validate(request, pack_from_dict(request))  # [] -- valid
for issue in issues:
    print(issue.code, issue.detail)  # e.g. collision cube#1 with cube#2 in box#1
```

It shares no code with the engine, so it judges any engine's result, not only this package's. A
result without the documented shape raises `MalformedResult`, whose `kind` is `contract` or
`shape`.

## Units

Lengths are stored in ticks of 1/16000 mm and weights in ticks of 1/8 µg, as integers.
Inputs are integers or decimal strings with a unit (`mm`, `cm`, `m`, `in`, `ft`; `mg`, `g`,
`kg`, `oz`, `lb`), and fractional inches are exact, not approximated:

```python
Dimensions.inches("12 3/8", "8 1/2", "3/4")
Item.create("mug", Dimensions.mm("100", "100", "120"), "12 oz")
```

A JSON request refuses a float measure rather than rounding it: send `"160.5"`, not
`160.5`. Its `units` sets only the length unit; a weight takes its unit from the measure or is
grams; any other `units` key, `weight` included, is refused. See
[docs/UNITS-AND-NUMERICS.md](https://github.com/packvium/packvium-python/blob/main/docs/UNITS-AND-NUMERICS.md).

## Getting the same answer every time

The search runs several starts and keeps the best. By default a wall clock decides when it
stops (`time_limit_ms`, one second), so a search the clock cuts short keeps whatever it had
reached, and a busy machine can reach less. The same request can then give a different
answer on a different run.

For an answer you can store, compare or replay, bound the search by counted work instead,
and keep the time limit only as a generous fuse:

```python
from packvium import EffortBudget, PackingConfig

config = PackingConfig.balanced(
    time_limit_ms=60_000,
    effort_budget=EffortBudget(max_candidates_evaluated=50_000),
)
# JSON: "configuration": {"time_limit_ms": 60000, "effort_budget": {"max_candidates_evaluated": 50000}}
```

The result says what stopped the search: `result.termination.code` is `complete`,
`effort_limit` (reproducible), or `time_limit` (not reproducible).
`replay_level(result.to_dict())`, imported with `from packvium.artifacts import
replay_level` (a submodule `import packvium` does not load), gives the same verdict as
`exact` or `not_guaranteed`. `reproducibility.py` shows four simulated machines giving four
different answers under a clock, and one answer under a budget.

`effort_limit` means the budget stopped work the search still had: a search that finishes on
exactly its budget reads `complete`, and under a budget `time_limit_ms` is one fuse for the
whole solve, not a slice per start. `termination.any_start_truncated` says whether the budget
cut a start that might have won.

## Solver profiles

`solver_profile` in JSON, or the matching `PackingConfig` constructor, picks how hard the
search tries:

| Profile | What it runs |
| --- | --- |
| `fast` | One ordering and one solver, plus one homogeneous-block start when the order has more than one item type. |
| `balanced` (default) | The extreme-point and layer searches over several item orderings, plus a homogeneous-block start. |
| `quality` | More orderings, more searches (homogeneous blocks, extreme points, maximal spaces, layers), a beam over container plans, and exact search for small orders. Slower. |
| `exact_small` | Bounded exact search when the order has at most `exact_item_limit` items (7, counting quantity). Above that, the `balanced` searches without its block start. |

Over JSON every profile defaults to `time_limit_ms` 1000, eight orderings (one under `fast`)
and `alternatives: 3`, the winner included. JSON `quality` also raises the candidates per item
and the beam width to 16.

The constructors set more per profile. `PackingConfig.fast()`, `.balanced()`, `.quality()`
and `.exact_small()` default to 0.2, 1, 5 and 10 seconds. `.fast()` keeps 1 ranked answer,
and `.quality()` runs 24 orderings and keeps 5. So `"solver_profile": "quality"` in JSON
searches less than `PackingConfig.quality()` unless you set `multi_start_orders`,
`alternatives` and `time_limit_ms` to match.

An `effort_budget` makes any profile reproducible. The cross-engine detail is in
[docs/GUIDE.md](https://github.com/packvium/packvium-python/blob/main/docs/GUIDE.md#choosing-a-solver-profile).

## Pricing a shipment

Packvium prices a shipment in two separate ways, with different tariff shapes. The commerce
API answers what one parcel costs with one carrier.
`packvium.commerce.quote(document, request)` rates it against a tariff document and returns
every step of the charge. Here `DOCUMENT` is the tariff document defined in `commerce.py`:

```python
from packvium.commerce import quote

pinned = quote(DOCUMENT, {
    "carrier_id": "acme",
    "service_id": "ground",
    "tariff_version": 1,
    "zone": "zone-a",
    "actual_weight_g": 1200,
    "volume_mm3": 6_000_000,
    "requested_accessorials": ["liftgate"],
})
pinned["quote"]["total_minor"]  # 1258
```

A container `rate_table` answers which way of packing the order costs least to ship. Give
each container a `RateTable` and rank by carrier charge. In `objectives.py` the roomy box
wins, although it bills heavier, because the snug box's carrier charges a steep first bracket:

```python
from packvium import Container, Dimensions, PackingConfig
from packvium.models import RateTable

dear_per_gram = Container.create(
    "snug", Dimensions.mm("300", "300", "300"), max_payload="20 kg",
    rate_table=RateTable(weight_brackets_g=(6_000, 20_000), prices_minor=(2_400, 3_100)),
)
cheap_per_gram = Container.create(
    "roomy", Dimensions.mm("400", "400", "400"), max_payload="20 kg",
    rate_table=RateTable(weight_brackets_g=(6_000, 20_000), prices_minor=(900, 1_500)),
)
by_money = PackingConfig(
    objective="lowest_landed_cost",
    dimensional_weight_divisor=5000,
    dimensional_weight_length_unit="cm",
    dimensional_weight_weight_unit="kg",
)
```

[docs/GUIDE.md](https://github.com/packvium/packvium-python/blob/main/docs/GUIDE.md#pricing-a-shipment)
shows how the two fit together, and
[docs/COMMERCE-API.md](https://github.com/packvium/packvium-python/blob/main/docs/COMMERCE-API.md)
describes the tariff document and every result shape.

## Packaging that is not a rigid box

Three container fields change what "fits" means. The rules for each are in
[docs/GUIDE.md](https://github.com/packvium/packvium-python/blob/main/docs/GUIDE.md#packaging-that-is-not-a-rigid-box).

A pallet may let its load hang over the deck. Pass
`pallet_overhang_limit=OverhangLimit(Length.mm("50"), Length.mm("50"))` to
`Container.create`: the overhang allowed at each end, then at each side. Placements on such a
pallet are measured from the corner of the overhang zone. With the limit above, the deck
starts at (50, 50), and `constraints.py` packs a crate 50 mm larger than the deck at (25, 25).

A container with `deformable_boundary` is a bag. `"flat_bag"` is a two-sheet mailer, and
`"gusseted_bag"` takes `side_gusset_depth`, `bottom_gusset_depth` or both. A bag with a
bottom gusset may stand on it with `bag_orientation="standing"`. On `Container` these are
separate fields beside the `deformable_boundary` kind. In JSON they nest inside
`deformable_boundary` with its `kind`, and `bag_orientation` is `orientation`.

`shapes.py` uses the JSON form and shows a 25 mm gusset holding one book more than a flat
pouch.

A container with `made_to_measure` (a `MadeToMeasure`) is a packaging machine that cuts each
box for its load. `inner_dimensions` is the largest box it can cut. `revisions.py` cuts one
with a void-fill reserve and stocks it for a replan.

## Revising a plan

`packvium.revisions` records what changed after a plan was approved and derives the next
request from it:

- `root_revision(request)` starts the chain from the original request.
- `derive_revision(parent, approved_artifact, events)` records the changes and derives the
  request the next plan solves.
- `apply_events(request, events)` applies events without making a revision.
- `stock_cut_boxes` turns boxes a made-to-measure machine already cut into stock containers.
- `verify_revision_chain(chain, artifacts)` checks the SHA-256 links and reports any edit.

An event is one of `item_missing`, `container_substituted`, `placement_locked` or
`placement_verified`, each with a `sequence` that continues the chain. `revisions.py` walks
through a half-loaded job. The details are in
[docs/GUIDE.md](https://github.com/packvium/packvium-python/blob/main/docs/GUIDE.md#revising-a-plan).

The `placement_locked` event adds a fixed placement to the next request in every engine. A
`packvium.locks` placement lock is Python-only: `resolve_with_locks` leaves the request
unchanged and reports whether each lock was kept.

## Trucks, axles and delivery routes

A container can describe a vehicle, not only a box:

- `axles`: `[front, rear]`, each a position along the length and a `max_load`. Every
  placement is checked against both ratings using the gross load, tare included, and the
  result reports the exact `axle_reactions`.
- `access_directions`: the walls cargo leaves through, such as `["+x"]` for rear doors.
- `stop_index` on an item: the stop it is delivered at, `0` first. Nothing due later may
  sit on top of something due earlier, or, when `access_directions` is set, block its
  last way out.

After the solve, `safe_route_removal_order` gives an unloading order stop by stop,
`replay_loading_order` checks the reverse as a loading order, and `placement_reachability`
says what can be reached when the doors open. An item the axle ratings cannot carry even
alone in the vehicle is reported as `axle_overloaded`. See `trucking.py`.

## Examples

Runnable, in [`examples/`](https://github.com/packvium/packvium-python/tree/main/examples),
and included in the source distribution. Each one is a single file you can read top to
bottom. Every one of them is executed by the test suite on each release, so none of them
can quietly stop working.

New here? Read `basic.py`, then `objectives.py`. Between them they cover what most
callers need, and `checkout.py` shows the same call inside a project. `units.py` and
`serialization.py` explain the two design choices that surprise people. `extensions.py` is
last on purpose: reach for it only after the fields in `constraints.py` and `limits.py` have
failed you.

| File | What it shows |
| --- | --- |
| [`checkout.py`](https://github.com/packvium/packvium-python/blob/main/examples/checkout.py) | A shop's checkout: a cart mapped onto a request and the parcels read back, with the cheapest cartons chosen. |
| [`fulfilment.py`](https://github.com/packvium/packvium-python/blob/main/examples/fulfilment.py) | An order from paid to labelled: a policy rule picks the service, the order is packed under its constraints, `validate` checks the plan, and each parcel is priced from a pinned tariff. |
| [`basic.py`](https://github.com/packvium/packvium-python/blob/main/examples/basic.py) | The smallest useful call: items in, placements out, and the three details in it that are easy to miss. |
| [`objectives.py`](https://github.com/packvium/packvium-python/blob/main/examples/objectives.py) | All seven objectives on scenes where they disagree, including the rate card that makes the heavier shipment the cheaper one, a rate card's `currency`, the lower bound that proves the value left behind is the least possible, and `maximum_volume` leaving more items behind to load more volume. |
| [`constraints.py`](https://github.com/packvium/packvium-python/blob/main/examples/constraints.py) | Upright-only, floor-only, non-stackable, top-load limits, and tags that keep two items out of the same box, plus how to read the reason an item was refused, a crate allowed past the pallet deck by `pallet_overhang_limit`, a plank held to one supporter by `ground_contact_rule`, and a floor-loading limit set by `max_stack_density`. |
| [`stacking_groups.py`](https://github.com/packvium/packvium-python/blob/main/examples/stacking_groups.py) | Which goods may rest directly on which: `stacking_group` and `accepts_stacking_groups` keeping a drum off a glass crate, the `stacking_group_incompatible` issue `validate` reports, an unclassified item refused, and a carton in between that makes the stack legal. |
| [`policy.py`](https://github.com/packvium/packvium-python/blob/main/examples/policy.py) | Named, versioned eligibility rules in the request's `policy`: `separate_tags` everywhere, `require_container_tag` only at one `facility`, a facility left unstated, and a refusal that cites its rule as `id@version`. |
| [`limits.py`](https://github.com/packvium/packvium-python/blob/main/examples/limits.py) | A courier fleet: a van with a fridge unit and wheel arches as obstacles, an item cap per bike, one dangerous-goods item per van, frozen goods only in a refrigerated vehicle, and a cap on vehicles. |
| [`units.py`](https://github.com/packvium/packvium-python/blob/main/examples/units.py) | Why there are no floats anywhere: fractional inches, exact ticks, and the one-tick difference between a fit and a refusal. |
| [`serialization.py`](https://github.com/packvium/packvium-python/blob/main/examples/serialization.py) | The same request as JSON, the result in full, and exactly which mistakes are refused and which are silently ignored. |
| [`errors.py`](https://github.com/packvium/packvium-python/blob/main/examples/errors.py) | A web handler: refused requests turned into a 422 with a pointer and a message a person can act on, fixed placements that cannot hold, and a partial fit that is not an error. |
| [`reproducibility.py`](https://github.com/packvium/packvium-python/blob/main/examples/reproducibility.py) | Why a clock-limited search answers differently on a busy machine, how an effort budget fixes it, and how to read `termination`. |
| [`trucking.py`](https://github.com/packvium/packvium-python/blob/main/examples/trucking.py) | A three-stop delivery van within its axle ratings: loading and unloading order, what the driver can reach at each stop, and the same goods packed without a route. |
| [`fixed_placements.py`](https://github.com/packvium/packvium-python/blob/main/examples/fixed_placements.py) | A trailer that arrives partly loaded: new pallets packed around the ones already on board, a record of what is on board that cannot be true, and a loaded pallet fixed by quoting its `placement_id`. |
| [`placement_preference.py`](https://github.com/packvium/packvium-python/blob/main/examples/placement_preference.py) | Where the load should sit, with no field for it: loading from the far wall, one block pushed against a wall, an aisle, and 50 mm between pallets but none at the walls. |
| [`rebalancing.py`](https://github.com/packvium/packvium-python/blob/main/examples/rebalancing.py) | Two pallets of very different weight evened out after packing, one validated move at a time. |
| [`shapes.py`](https://github.com/packvium/packvium-python/blob/main/examples/shapes.py) | Items that are not their box: complementary wedges sharing one crate as `convex_hull`, two copies of one wedge that need a signed rotation such as `-L-W+H`, a cushion that compresses under load until the crush limit refuses it, a gusseted bag that holds a layer more than a flat one, and a pouch standing on its `bottom_gusset_depth`, with its `achieved_dimensions` in the standing frame. |
| [`nested.py`](https://github.com/packvium/packvium-python/blob/main/examples/nested.py) | Units into cartons, cartons onto a pallet, in one call, and `level_beam_width` letting the pallet pick a dearer carton set that packs better. |
| [`commerce.py`](https://github.com/packvium/packvium-python/blob/main/examples/commerce.py) | Rate a shipment, apply an eligibility rule, and pin a catalog version. |
| [`execution.py`](https://github.com/packvium/packvium-python/blob/main/examples/execution.py) | Turn a result into dock instructions: solver facts kept apart from screen text, a step order that is injected or absent, and an operator lock that yields a second plan rather than editing the approved one. |
| [`artifacts.py`](https://github.com/packvium/packvium-python/blob/main/examples/artifacts.py) | Hand a result to a system with no engine: one document with the plan, geometry and the request that produced it, exported as CSV and a printable work order, with its replay level. |
| [`revisions.py`](https://github.com/packvium/packvium-python/blob/main/examples/revisions.py) | Replan a half-loaded job: a missing item and a locked placement recorded against the approved plan, a replan that keeps the locked item in place, a hash-chained record that notices an edit, and a box already cut to measure (with a void-fill reserve) stocked for the replan. |
| [`intelligence.py`](https://github.com/packvium/packvium-python/blob/main/examples/intelligence.py) | Prove a carton change is worth publishing: two scenarios compared order by order, a proposal that refuses to exist on thin evidence, and a replay against held-out history where a cheaper packing your validator rejects still counts as a regression. |
| [`extensions.py`](https://github.com/packvium/packvium-python/blob/main/examples/extensions.py) | A rule the schema has no field for, and an account of what you give up by writing one. |

With `packvium` installed, run any of them from a copy of the `examples/` directory:

```bash
python3 examples/trucking.py
```

From a checkout of the repository without installing, point Python at the source tree
instead: `PYTHONPATH=src python3 examples/trucking.py`.

## What it covers

- Exact arithmetic. Length is measured in ticks of 1/16000 mm and weight in 1/8 µg, so no
  coordinate is a float and no placement depends on rounding.
- Constraints: weight and payload limits, permitted rotations, keep-upright, floor-only,
  non-stackable, top-load limits, minimum support ratio, tag incompatibility, eligible
  container tags, per-container item and tag limits, clearance, obstacles, two-axle load
  limits, multi-stop route order, pallet overhang past the deck, and flat or gusseted bags.
- Several solvers, chosen by problem shape and profile: regular-grid, layer, extreme-point,
  maximal-space and bounded exact search.
- Every solution is re-validated by logic independent of the search. Unplaced items come
  back with a reason code. Every placement carries a `placement_id` that a fixed placement,
  a revision or a lock can quote.
- A proof, or the distance to one. Under every built-in objective a result states
  `optimality.lower_bound`, except for a made-to-measure container. A complete result that
  attains it reports `optimal`, which proves no packing obeying the request's rules scores
  better. Any other result carries the gap to the bound (`gap_key`, `absolute_gap`,
  `relative_gap`).
- Deterministic when you ask for it. The same request with an `effort_budget` gives the
  same result on every run and machine. A search stopped by `time_limit_ms` keeps what it
  reached, which can differ between runs; `termination` says which happened.
- Multi-container and nested packing. `NestedPacker(level_beam_width=K)` carries the K best
  carton sets up a level, so the pallet decides between them, and `rebalance_weight` evens
  out the payload across containers afterwards.
- Your own constraints, item orderings, candidate scorers, container selectors or complete
  solvers, registered in process.
- Work orders. `packvium.execution` turns a validated result into a plan: solver facts kept
  apart from the text that cites them, an injected loading order or a plain
  `unavailable`, and a canonical form four engines emit byte for byte. `packvium.locks`
  lets an operator pin a placement and get a second plan beside the approved one.
- Artifacts a warehouse system can use without an engine. `packvium.artifacts` wraps the
  plan with geometry, display values and provenance, including the request itself and its
  replay level. `packvium.artifact_exports` writes it as RFC 8785 JSON, CSV or a
  self-contained HTML work order, byte for byte what the other engines write.
- Items already in place, and replanning around them. `fixed_placements` pins items to
  known positions before the solve: they keep their place, carry weight and support, and
  come back marked `fixed: true`. `packvium.revisions` records what changed on the dock (a
  missing item, a substituted container, a lock, a verification) as an append-only chain
  linked by SHA-256, and derives the request the next plan solves.
  `packvium.revision_outcomes` feeds those events to the historical evaluation (Python
  only).
- Deciding before you publish a catalog change. `packvium.simulation` and
  `packvium.recommendations` compare two catalog scenarios order by order and propose a
  change only when the paired cohort supports it; `packvium.holdout` replays that proposal
  against history it has not seen. Python only, and signature-frozen since 1.10.0 like the
  packing surface. See [PUBLIC-API.md](https://github.com/packvium/packvium-python/blob/main/docs/PUBLIC-API.md).

## Documentation

| Document | Covers |
| --- | --- |
| [docs/GUARANTEES.md](https://github.com/packvium/packvium-python/blob/main/docs/GUARANTEES.md) | What is promised and what is not. Start here. |
| [docs/PUBLIC-API.md](https://github.com/packvium/packvium-python/blob/main/docs/PUBLIC-API.md) | Inputs, outputs and status semantics. |
| [docs/COMMERCE-API.md](https://github.com/packvium/packvium-python/blob/main/docs/COMMERCE-API.md) | Carrier rating, eligibility rules and catalog versions. |
| [docs/UNITS-AND-NUMERICS.md](https://github.com/packvium/packvium-python/blob/main/docs/UNITS-AND-NUMERICS.md) | Units, accepted input forms, rounding policy. |
| [docs/GUIDE.md](https://github.com/packvium/packvium-python/blob/main/docs/GUIDE.md) | Solver profiles, pricing, non-rigid packaging and plan revisions, by task. |
| [docs/ERRORS.md](https://github.com/packvium/packvium-python/blob/main/docs/ERRORS.md) | The errors a malformed request gets, and how to handle them. |
| [docs/UPGRADING.md](https://github.com/packvium/packvium-python/blob/main/docs/UPGRADING.md) | What can change for a caller in each 1.x release, and what to do. |

The constraint reference and the benchmarks are at [packvium.com](https://packvium.com).

## The Packvium family

One request and result contract, implemented independently in four engines (Rust,
Python, PHP, JavaScript) and checked against each other on a shared fixture set. Python and
PHP are held to byte-identical canonical results; Rust and the JavaScript fallback are held
to independent validity and a per-fixture objective floor.
Pick the package for your stack; mixing them in one system is safe.

| Package | Install | Source |
| --- | --- | --- |
| Python: [`packvium`](https://pypi.org/project/packvium/) | `pip install packvium` | [packvium-python](https://github.com/packvium/packvium-python) |
| PHP: [`packvium/packvium`](https://packagist.org/packages/packvium/packvium) | `composer require packvium/packvium` | [packvium-php](https://github.com/packvium/packvium-php) |
| Rust: [`packvium`](https://crates.io/crates/packvium) | `packvium = "1.15"` | [packvium-rust](https://github.com/packvium/packvium-rust) |
| Node.js: [`@packvium/engine`](https://www.npmjs.com/package/@packvium/engine) | `npm install @packvium/engine` | [packvium-node](https://github.com/packvium/packvium-node) |
| Browser / WebAssembly: [`@packvium/browser`](https://www.npmjs.com/package/@packvium/browser) | `npm install @packvium/browser` | [packvium-wasm](https://github.com/packvium/packvium-wasm) |
| PHP FFI bridge: [`packvium/native-bridge`](https://packagist.org/packages/packvium/native-bridge) | `composer require packvium/native-bridge` | [packvium-php-bridge](https://github.com/packvium/packvium-php-bridge) |
| Python native selector: [`packvium-native`](https://pypi.org/project/packvium-native/) | `pip install 'packvium-native[native]'` | [packvium-python-adapter](https://github.com/packvium/packvium-python-adapter) |

## Contributing

See [CONTRIBUTING.md](https://github.com/packvium/packvium-python/blob/main/CONTRIBUTING.md). Security reports go through the process in
[SECURITY.md](https://github.com/packvium/packvium-python/blob/main/SECURITY.md), not public issues.

## Citation

If Packvium supports your research, cite it as software. GitHub's **Cite this repository**
button reads [`CITATION.cff`](https://github.com/packvium/packvium-python/blob/main/CITATION.cff), and
[`codemeta.json`](https://github.com/packvium/packvium-python/blob/main/codemeta.json) carries the same record in
CodeMeta form.

```bibtex
@software{packvium_python,
  author  = {{Packvium contributors}},
  title   = {Packvium for Python},
  version = {1.15.0},
  license = {MIT},
  url     = {https://packvium.com}
}
```

## License

MIT. See [LICENSE](https://github.com/packvium/packvium-python/blob/main/LICENSE).
