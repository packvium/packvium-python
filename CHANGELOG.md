# Changelog

What changed in `packvium` on PyPI, release by release. The format follows
[Keep a Changelog](https://keepachangelog.com/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.15.0]

Budgeted orders are finished, and extreme numbers are read exactly. No API change.

### Fixed

- An order whose `effort_budget` ran out is finished by one bounded step instead of left with units
  behind.
- A fraction with more than 64 digits on a side is read as its value.
- Commerce reads a `null` `tariffs`, `policy_rules` or `catalogs` as an absent section.

### Changed

- An execution plan reads `12.0` as 12.
- The board of a made-to-measure box counts in the weight ceiling of 2^63 − 1 ticks, so a
  request past it is refused.

## [1.14.1]

Fixes found in 1.14.0 and earlier code. No API change.

### Fixed

- Loads of one item type use fewer or cheaper boxes where a regular lattice leaves room.
- An item turned no taller than its `nesting_height` no longer crashes the solver.
- A `lowest_cost` plan cut by a limit is reported as cut.

### Changed

- `validate` also reports `gross_weight_mismatch` and `duplicate_container_id`.
- Axles that are not one front and one rear axle inside the container are refused.

## [1.14.0]

Numeric guards, one reading of every request, and cheaper `lowest_cost` answers.

### Changed

- **Refused before any solve:** a seed outside plus or minus 2^53 − 1 (also as
  `PackingConfig(seed=...)`), more than 1,000,000 units in all, and a billing objective whose
  boxes could bill past 2^63 − 1 ticks. `docs/UPGRADING.md` says what to send instead.
- **`lowest_cost` keeps the cheaper of two greedy plans,** so two cheap boxes can replace one
  dear one.
- **`validate` reports `policy_rule_broken`** for a result that breaks the request's policy.
- **`CandidateResult.metrics` and `OutcomeEvent.payload` are read-only `dict`s;** a non-number
  metric raises `NonFiniteMetricError` at construction.

### Fixed

- `"quantity": null` is 1, a 5,000-digit integer is `above_maximum`, and `import packvium` no
  longer loads `concurrent.futures.process`.

## [1.13.0]

Fractional numbers refused in commerce, exact integers in execution plans, and a shipped guide.

### Added

- **`docs/GUIDE.md`, `docs/UPGRADING.md` and `docs/ERRORS.md` ship in the package.** The guide
  covers pricing a shipment, revising a plan and packaging that is not a rigid box.
- **`stacking_groups` and `policy` examples,** and `objectives` now shows `maximum_volume`.

### Changed

- **`approve`, `approve_catalog` and `approve_policy` refuse a negative time before they
  publish.** They used to append to the registry, or call `publish`, and then raise
  `approved_at cannot be negative`.
- **A number with a fractional part, or one past 2^53 − 1, in a policy predicate `value` or in
  `request.context`** is refused with `expected an exact integer` at its path. A whole float such
  as `2.0` reads as that integer.
- **Zone prices are computed from the parsed integer,** not the raw document value.
- **An execution plan refuses a coordinate or score entry that is not an exact integer** with
  `ExecutionPlanError`. 1.12 truncated `12.7` to 12 and raised a bare `ValueError` on `"12.5"`.
- **Building an execution plan from a malformed result names what is wrong:** a missing `position`, axis, `ticks`, `item_type` or `orientation` by its path (such
  as `'position.y'`), and a `score` that is not a list as `score must be a list of exact
  integers`.

### Fixed

- **Recommendation deltas summed with `sum()`,** whose float total changed in Python 3.12, so
  the same evidence could report a different mean on 3.9 to 3.11. The means now add left to
  right, as in every other language.

## [1.12.0]

The money ceiling covers sums, one order for unplaced items, and faster hull and unloading
checks.

### Changed

- **A request whose dearest openable containers cost more than 9007199254740991 minor units in
  all,** or whose landed top brackets bill more than that in all, is `invalid_request` /
  `above_maximum` at `/containers`.
- **A commerce input integer outside ±(2^53 − 1)** is refused at its path with `expected an
  exact integer`. 1.11 computed with it exactly.
- **`unpacked_items` is listed in request order, then by instance number,** in the answer and
  in every alternative, as in the other engines.

### Performance

- **Hull collision checks reuse each shape pair's separating axes and projections:** 0.211 s →
  0.078 s CPU on the quality-beam wedge fixture.
- **`safe_removal_order`, route removal and their validation run in O(n² · d).**

## [1.11.0]

Bottom gussets and standing pouches, a certified bound for the shipping objectives, one money
ceiling, one measure grammar, and request objects that own their mappings.

### Added

- **`deformable_boundary.bottom_gusset_depth` and `orientation: "standing"`** on a
  `gusseted_bag`. A bottom gusset lengthens the girth along the bag; a standing pouch is packed
  upright in a `W x H x L` frame. `Container` gains `bottom_gusset_depth`, `bag_orientation` and
  `girth`.
- **`optimality.lower_bound` and the gap under `shipping_cost` and `lowest_landed_cost`**;
  `validate` checks them.
- **`examples/checkout.py` and `examples/fulfilment.py`.**

### Changed

- **A `rate_table` priced above 9007199254740991 minor units** at its top bracket, surcharge
  included, is `invalid_request` / `above_maximum`. A commerce quote refuses an amount above it
  instead of answering, and a revision refuses a stock box priced above it.
- **Measures are ASCII decimals and fractions only:** `1e2`, `1_00`, `.5`, `5.`, `nan` and
  non-ASCII digits are `wrong_type`, as in the other engines.
- **`hull_vertices` holds at most 32 points**; a non-list is `wrong_type` / `must be a list` on
  the object path too.
- **`Container.tag_limits` is read-only**, `metadata` is a copy of the caller's dicts and lists,
  a `CatalogSnapshot` holds tuples and a `Tariff`'s mappings are read-only. Pickling, `copy` and
  `dataclasses.replace` work as before.
- **The "why unpacked" reason no longer depends on a 2 s clock.**

### Fixed

- **A very long measure took time quadratic in its length** (48 s for a 1 MB weight); it is
  refused in milliseconds.
- **`effort_budget` limits written as `1000.0`** crashed the solver; they now read as integers.

## [1.10.0]

New request fields, a bound under three more objectives, and the intelligence modules join the
frozen API. One stricter refusal: a `units` key other than `length` (see *Changed*).

### Added

- **`container.pallet_overhang_limit`** (`OverhangLimit`): a load may pass the deck by the
  stated length at each end and width at each side. Only the deck bears weight, and the packed
  pallet reports `achieved_dimensions`.
- **Gusseted bags:** `deformable_boundary.kind: "gusseted_bag"` with `side_gusset_depth`;
  `Container` gains `side_gusset_depth` and `side_gusset_ticks`.
- **24 rotations for a `convex_hull` item:** 18 signed codes such as `-L-W+H` beside the six;
  `Rotation.every()`, `is_signed`, `is_upright`. `Rotation.all()` and `upright()` are unchanged.
- **`placement_id` on every placement**, which `fixed_placements`, revision events,
  `FixedPlacement` and `PlacementLock` may quote; `validate` checks it.
- **`currency`** on the request and `rate_table`, echoed on the result; `PackingRequest`,
  `Packer.pack` and `RateTable` take it.
- **`optimality.lower_bound` under `maximum_value`, `open_dimension_height` and
  `maximum_volume`**, checked by `validate`.
- **`NestedPacker(level_beam_width=K)`** carries the K best carton sets up a level and lets the
  outermost level's score choose; 1 (the default) is the greedy chain, answer for answer.
- **A made-to-measure box may keep a `void_fill_reserve_ratio`.**
- **`packvium.revisions.stock_cut_boxes`.**

### Changed

- **`units` refuses every key but `length`**: `invalid_request` / `not_allowed` at
  `/units/<key>`. 1.9 read a bare weight as grams whatever `units.weight` said.
- **`derive_revision` stocks a box already cut to measure** that holds a locked or verified
  placement, as `<type>@<revision>#<instance>`; `verify_revision_chain` then needs that
  revision's artifact and reports `artifact_required` without it.
- **`packvium.simulation`, `recommendations`, `outcomes`, `holdout`, `pareto` and `locks` are
  signature-frozen**, like the packing API.

### Fixed

- **An explicit rotation list emptied by `keep_upright` is refused at `allowed_rotations`**,
  with the same named request error the independent validator checks.
- **Stocking cut boxes indexes artifact lookups once** and reports malformed consumed
  machine fields as structured `invalid_revision` errors.
- **`resolve_with_locks` reported a held lock as `missing`** when the re-solve opened the same
  containers in another order; a lock from `locks_from_plan` is now matched by `placement_id`.
- **An artifact export refuses an integer past `2^53 - 1`** with `number_out_of_range`
  rather than printing it.
- **A compressible item no longer joins a rigid item's grid lattice.**

## [1.9.0]

No API change, but admission is stricter: some requests 1.8 accepted are now refused (see the
weight and length limits below). Answers now agree with the other engines where 1.8 found them
apart.

### Changed

- **Under a clearance a compressible item bears its load on its own footprint**, so its crush
  check is stricter and `validate` measures its own compressed volume.
- **A weight is at most `2^63 - 1` ticks, and so is every item's weight times its quantity plus
  the heaviest tare**: past it, `invalid_request` / `above_maximum`; a weight written as a JSON
  number past `2^53 - 1` is `invalid_value` and must be a string.
- **Agrees with the other engines where 1.8 did not:** nesting under a clearance shares the
  items' own overlap and a deep nesting column nests in pairs; a length past `2^53 - 1` ticks or
  a box past `10^30` cubic ticks is `invalid_request` / `above_maximum`; a side that reads as zero
  ticks is `invalid_value` / `must be positive`; an obstacle box outside its container is
  `invalid_value` / `lies outside inner_dimensions`, each at its own pointer.
- **`validate` checks the centroid (`centre_of_gravity_unsupported`) and the whole stack's load
  (`top_load_exceeded`)**, an item on several bearers shared by contact area. It no longer
  holds that item's whole weight against every bearer, so it accepts some results 1.8 rejected
  and names the overloaded bearer.
- **A plan beam wider than 1 compares every container type**, whatever the node limit.
- **A JSON request is checked once, not twice**, on the same objects the request check built.

### Fixed

- **A narrow nesting item under a clearance reported a negative `used_volume_ticks3`**, and a
  deep nesting column on the lattice returned `invalid_result`.
- **An obstacle origin with a wrong type is refused with `invalid_request`**, rather than
  being defaulted or raising `AttributeError`; an explicit null origin defaults to zero,
  including in additional boxes. Null coordinates default to zero, and null
  `additional_boxes` defaults to an empty list, as request admission already permits.

## [1.8.0]

Results now say how far they can be from the best possible answer, `optimal` means a proof,
and a mistyped flag is refused instead of guessed.

### Added

- **`optimality.lower_bound` and the gap** under the `default` and `lowest_cost` objectives.
  `packvium.validate` checks them; `packvium.result_validation.objective_lower_bound(request)`
  computes the bound.

### Changed

- **Attaining the bound, not search exhaustion, sets `optimal`** (`proven_optimal`).
- **An effort budget names a stop:** a run that ends on exactly its budget is `complete`, and
  `time_limit_ms` is no longer split across starts. Check `termination.any_start_truncated`.
- **`keep_upright`, `stackable`, `must_be_on_floor` and `require_placement_coordinates` must
  be booleans.** `"no"` or `1` is `invalid_request` / `wrong_type`; `Item` and `PackingConfig`
  refuse it when built.
  `validate` refuses such a request as `MalformedResult` naming the field, and reads `null` as
  the default.
- **Faster, identical answers:** loading-order check about 30%, `validate` about 20%.
- **Each measure is parsed once per request:** the request check hands its parsed values to
  deserialisation, whether a measure is written as a string, a number or a `{value, unit}` object.
  The measured macOS unpackable-request paired wall-time median improved about 8%.
- **Placement under axle limits is about 4x faster:** each candidate's axle check is O(1).

### Fixed

- **`solvers=["homogeneous_blocks"]` packs under `fast` and `balanced`**, and a node-limit
  stop is no longer reported as `time_limit`.
- **`units.length: null` and `output.*_unit: null` mean the default** instead of raising
  `AttributeError`; `Length.of`/`Weight.of` refuse a unit that is not a string as `invalid_unit`.
- **`validate` reads `units: null` and `units.length: null` as millimetres**, as the engines do,
  and refuses a `units` that is not an object, or an unknown `units.length`, as a `contract`
  `MalformedResult` naming the field. `units.weight` is not a field and is ignored: put the unit
  on each weight.

## [1.7.0]

The reference validator ships in the package, `quality` looks ahead in its block solver, and a
request built from objects is refused as its JSON would be. No request or result field changes.

### Added

- **`packvium.validate(request, result)`, `packvium.Issue` and `packvium.MalformedResult`.** The
  reference validator over the JSON documents: a list of `Issue` (`code`, `detail`), empty when
  the result is valid, and `MalformedResult` for a result of the wrong shape. It shares no code
  with the engine it checks.

### Changed

- **A request built from objects is refused as JSON is.** A model constructor that
  refuses a value raises `InvalidRequestError` (code, reason, field `""`), a subclass of the
  `ValueError` it raised before, and a mistyped value is still a `TypeError` too. `Packer.pack`
  checks the objects with the JSON rules before solving. `FixedPlacement` with
  `container_instance` below 1 is now refused by `pack` as `invalid_fixed_placement`, not by its
  constructor.
- **Every schema enum value is refused as `not_allowed`.** A value outside its list in
  `allowed_rotations`, the output and dimensional-weight units, `shape_type`,
  `ground_contact_rule` or `configuration.solvers` is `invalid_request` with reason `not_allowed`
  at its JSON Pointer, where some raised a `KeyError`. **`ticks` as an output unit is now
  refused**; the schema never listed it.
- **`quality` looks ahead in the block solver.** Each round completes its leading
  blocks greedily and commits the best, so the answer is never worse than the greedy pass. On our
  benchmark 87 of 89 answers improved and none got worse, at 6% more CPU. Under a tight effort
  budget the block start can now report `truncated` / `effort_limit`. `fast` and `balanced` are
  unchanged.
- **A `nesting_height` not below the item's height is refused as `invalid_value`** at its
  pointer, and with no `output` block the result is written in `units.length`'s schema code.

### Fixed

- **A tall stack no longer raises `RecursionError`**: the load rules walk stacks iteratively.
- **The covered ground-contact rule counts only supporters with positive area**, so an item no
  longer rests on a box it touches only at an edge.
- **A quantity past 2^53 − 1 on the object path is refused** instead of hanging the solver.
- **A route violation names its violators in sorted order.**

## [1.6.0]

Boxes cut to measure, flat bags, stacking groups and a volume-first objective. A request that
uses none of them keeps its meaning; `fast` and `balanced` may now answer better.

### Added

- **`packvium.MadeToMeasure` and `Container(made_to_measure=...)`.** A container becomes an
  on-demand box machine (largest box, `minimum`, `increment`, board price and weight per m²);
  each packed box is the load's extent rounded up onto the machine grid and priced as cut.
  `PackedContainer.achieved_dimensions` reports the extent.
- **Flat bags: `Container(deformable_boundary="flat_bag")`.** A poly mailer admits a load when
  length plus thickness and width plus thickness fit; dimensional weight is billed from the
  load's size.
- **Stacking groups: `Item(stacking_group=..., accepts_stacking_groups=...)`.** Which item
  classes may rest directly on which.
- **`objective="maximum_volume"`**, which ranks the volume left behind ahead of the piece count.
- **A warning for items resting on nothing** when `minimum_support_ratio` is 0
  (`unsupported_placements: N ...` in `result.warnings`). No answer changes.

### Changed

- **An unpacked item names the limit that left it out, the same in every engine.**
  Where the search used to fall back to `no_feasible_placement` or `search_exhausted`, an item a
  fresh container would take but none is left reports `container_inventory_exhausted`, and one
  that overloads an axle wherever it stands alone reports `axle_overloaded`; both are
  `inferred`. Code that matched the old reason for these cases must match the new one.
- **`quality` orders its beam by a `convex_hull` item's own solid**, not its box, so
  it no longer assumes a second wedge cannot fit when it can.
- **The container plan counts a `convex_hull` item by its own solid too**, so
  `quality` no longer ranks a plan as if wedges that share a container each needed their own.
- **`fast` and `balanced` add the block solver as one more start** on multi-type loads and keep
  its answer only when strictly better.

### Fixed

- **`quality`'s beam refinement searches wide again** after a late-type ordering wins; it ran
  greedily since 0.1.0.
- **The exact solver ranks volume first under `maximum_volume`.**

## [1.5.0]

Refusals you can name by type, and the replay promise of a result without building an
artifact. A misspelt configuration key is now refused (see *Fixed*).

### Added

- **`UnsupportedFeatureError`, `UnknownSolverError`, `UnknownObjectiveError` and
  `PolicyError` on `packvium`.** `pack_from_dict` already raised them; they are now importable
  from the package root, so a refusal can be caught by type instead of by message.
- **`packvium.artifacts.replay_level(result)`** — `"exact"` or `"not_guaranteed"`, the promise an
  operational artifact of this result would make, without building the artifact.

### Changed

- **Faster beam and maximal-space search, same results.** The beam skips work on expansions
  that cannot beat the best plan so far, and the maximal-space solver stops checking for
  containing spaces once none can exist. Measured: beam requests 3–6% faster, `maximal_spaces`
  up to 20% faster on large orders. Every result is byte-identical.

### Fixed

- **A block answer reports the support each item really has.** `HomogeneousBlockSolver` wrote
  `support_ratio` 1.0 for every item, including those of a block set on a smaller one, which
  overhang it. The bottom layer of each block now reports the share of its base that rests on
  something. With `minimum_support_ratio` above zero the block solver is no longer tried at
  all; its answer was built and then discarded by validation.
- **A misspelt `configuration` key is refused.** A key the request schema does not declare in
  `configuration` or its `effort_budget` (`profile` for `solver_profile`, `top_k` for
  `alternatives`) was silently ignored, so the request ran on defaults. `pack_from_dict` now
  raises `InvalidRequestError` with reason `not_allowed` and the key's pointer, for example
  `/configuration/profile`.
- **An unknown `objective` or access direction is a named request error.** `pack_from_dict`
  raised `UnknownObjectiveError` / `InvalidDirectionError` with no reason or field; it now raises
  `InvalidRequestError` with reason `not_allowed` and the value's pointer, like every other
  refusal. The typed `Packer` API still raises `UnknownObjectiveError`.
- **`Length` refuses a fractional float, as `Weight` already did.** `Length.mm(0.1)` silently
  became 1600 ticks and `Length.mm(1e-9)` became 0; both now raise `TypeError`. An integral float
  such as `100.0` is exact and still accepted.
- **Compressible items are no longer laid out as rigid blocks.** `HomogeneousBlockSolver` now
  hands them to the general solver, as `GridSolver` does.
- **Refusal messages match `docs/ERRORS.md`**, e.g. a fixed placement with unknown keys says it
  `cannot carry` them.

## [1.4.0]

Replanning a job that has already started: items already loaded stay where they are, and every
change is recorded against the plan it changed. A request the schema never allowed is now
refused (see *Fixed*).

### Added

- **`fixed_placements`** in a request, and `FixedPlacement` for typed requests. Each entry pins
  an item type to a container type and instance, at the origin a result reports, in one
  orientation. Fixed items keep their place, count toward weight, support and top load, and
  come back marked `"fixed": true`. A fixed set that is not a valid packing on its own raises
  `FixedPlacementError` (`invalid_fixed_placement: ...`) before any search.
- **`packvium.revisions`** — `root_revision`, `derive_revision`, `apply_events`,
  `verify_revision_chain`, `document_digest` and `canonical_revision_json`. A
  `packvium-plan-revision/v1` chain records what happened on the dock — `item_missing`,
  `container_substituted`, `placement_locked`, `placement_verified` — against the artifact it
  changed, linked by SHA-256, and carries the request the next plan solves. Every Packvium
  engine computes the same bytes from the same inputs.
- **`packvium.revision_outcomes`** — turns a chain's events into outcome events for the
  historical evaluation. Supported, not yet signature-frozen, like the rest of that surface.
- **`InvalidRequestError`.** A malformed request names what is wrong: `code` is
  `invalid_request`, `reason` one of a closed set (`missing_field`, `wrong_type`,
  `below_minimum`, `above_maximum`, `negative_measure`, `invalid_unit`, `duplicate_id`,
  `not_allowed`, `invalid_value`), `field` the JSON Pointer of the bad value, and the message
  reads `invalid_request: /items/0/quantity: must be at least 1`. It is a `ValueError`, so
  existing handlers still catch it, and `FixedPlacementError` is its subclass.
- `examples/revisions.py`.

### Changed

- **`packvium.revisions`, `FixedPlacement` and `FixedPlacementError` are in the frozen API
  snapshot.**

### Fixed

- **Limits below their floor are refused.** A zero or negative `max_items`, `max_containers`
  or effort-budget limit was accepted; each now raises `ValueError`.

## [1.3.0]

Portable operational artifacts: hand a packing result to a WMS, a TMS or a printer that runs
no engine. Nothing breaks 1.2.0.

### Added

- **`packvium.artifacts`** — `build_operational_artifact(request, result, loading_orders=)` and
  `canonical_artifact_json()`. One `packvium-operational-artifact/v1` document carries the
  execution plan, exact geometry, the values a work order shows, and the request that produced
  it. Every Packvium engine builds the same bytes from the same result.
- **`packvium.artifact_exports`** — `export_json`, `export_csv` (RFC 4180, 18 columns) and
  `export_work_order_html`: a printable work order in one HTML file with no scripts and no
  external resources.
- `examples/artifacts.py`.

### Changed

- **`packvium.execution`, `packvium.artifacts` and `packvium.artifact_exports` are in the frozen
  API snapshot**, with the same guarantee as the rest of the public surface.
- **`canonical_plan_json` writes RFC 8785.** Every plan the engine produces keeps its 1.2.0
  bytes. A float, U+2028 or a key outside the Basic Multilingual Plane is now spelled as the
  other engines spell it, and an integer beyond 2^53 − 1 raises instead of being written.
- **Faster commerce lookups, same answers.** A pinned catalog or tariff version resolves
  without scanning the history (1000 lookups over 16000 versions: 374 ms → 1.2 ms), a
  snapshot's SKU lookup builds its index on first use, and `packvium.pareto` finds a two-axis
  frontier with one sort instead of comparing every pair.

## [1.2.0]

Execution plans, operator locks, and the intelligence API. Nothing breaks 1.1.0.

### Added

- **`packvium.execution`** — `build_execution_plan()` and `canonical_plan_json()` turn a
  validated result into a work order: what to lift, why a carton was chosen, what was not
  packed. Step order is taken from `loading_orders` or reported as `"unavailable"`.
- **`packvium.locks`** — pin a placement and get a constrained re-solve beside the approved
  plan (`resolve_with_locks`, `locks_from_plan`). A lock can reserve its slot but never force a
  placement the engine would refuse; a lock that cannot be honoured is reported, not raised.
- **`packvium.simulation`, `.recommendations`, `.outcomes`, `.holdout`, `.pareto`** — compare
  two scenarios order by order, propose a carton or rule change only on enough paired
  evidence, publish it through an explicit approval, and replay it against held-out history.
  Supported, but not yet signature-frozen: pin the version if you rely on exact shapes.
- `pack_from_dict(..., extensions=)` — keyword-only, defaults to `None`.
- `examples/execution.py`, `examples/intelligence.py`.

### Fixed

- The new modules imported on Python 3.10+ only; they now import on 3.9, the declared minimum.
- A `NaN` metric is refused with a named error instead of being ranked Pareto-optimal.

## Earlier releases

Up to 1.1.0 one changelog covered every Packvium language. Those entries are kept in
this repository's GitHub Releases for each tag.
