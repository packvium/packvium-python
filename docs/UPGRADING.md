# Upgrading within 1.x

Every 1.x release keeps the request and result schemas compatible: a field never changes its
meaning. That is not the same as "nothing changes". A release
may refuse a request the previous one accepted, return a different valid answer, or change a
typed API in one language. This page lists those changes, newest first, with what to do about
each.

Pure additions, such as a new optional field or a new example, are left out. Each package's
`CHANGELOG.md` has the full list.

## How to upgrade safely

1. Read the sections for every release between your version and the new one.
2. Run your own requests through the new version and validate the answers with `validate`
   before you switch over.
3. If you store results, keep the version that produced them: some validator checks were
   added in later releases (see 1.10.0).

## 1.13.0

| Change | Affects | What to do |
| --- | --- | --- |
| A commerce number with a fractional part in a policy predicate `value` or in `request.context`, at any depth, is refused with `expected an exact integer` at its path. A whole float (`2.0`) is read as that integer in every commerce field, so `2.0` equals `2` in a predicate and `tariff_version: 1.0` is version 1. Rust also refuses a non-integer `tariff_version` or `as_of` in a quote instead of answering `tariff_not_found`. | All engines | Send whole numbers; scale a fractional quantity to an integer unit (ticks, grams, permille). |
| The block solver no longer stacks `compressible` items as rigid blocks. Under `quality`, or with `solvers: ["homogeneous_blocks"]`, a column of foam could come back `feasible` with a crush violation that `validate` reported. | Rust, Node, browser | Expect different, valid answers. Re-validate results you stored from 1.12. |
| Rust honours `ground_contact_rule: "single"` when a later block would become a second supporter of a plank already resting on one. 1.12 answered a plan its own validation refused. | Rust, Node with the compiled addon, browser, the Rust Python binding | Expect different, valid answers. |
| A registered `CandidateScorer` now ranks a load of one item type. Before, the lattice fast path answered first and the scorer never ran. | Rust typed API | Check that your scorer returns 0 where it has no preference. |
| Under `shipping_cost` the JavaScript fallback picks a box by its projected billed weight, not its purchase cost, as the other engines do. | JavaScript fallback | Expect a cheaper-to-ship box. |
| Under `balanced`, Rust and the JavaScript fallback try one more start that keeps the leftover floor area small, and use it only when it beats every other start. | Rust, Node, browser | Expect some answers to change, never for the worse. A `balanced` request costs about 8 to 17% more CPU. |
| An execution plan refuses a coordinate or score entry that is not an exact integer with `ExecutionPlanError`. JavaScript used to truncate it (`"12.5"` became 12), and Python truncated `12.7` and raised a bare `ValueError` on `"12.5"`. A score past 2^53 - 1 stays a `BigInt` in JavaScript. | Python, Node | Catch `ExecutionPlanError`. Only a malformed result reaches this check. |
| `approve`, `approve_catalog` and `approve_policy` refuse a negative approval time before they publish. They used to append to the registry, or call the publisher, and then refuse with `approved_at cannot be negative`. | Python, Java, .NET, Go | Nothing, unless you relied on the half-done publish; pass a time of 0 or later. |
| PHP's `quality` plan beam keys plans by JSON, so an id that contains `\|` no longer makes two plans look the same, and ties break on the remaining and packed container ids as in Python. | PHP | Expect different answers only when ids contain `\|` or plans tie on every other key. |

## 1.12.0

| Change | Affects | What to do |
| --- | --- | --- |
| An unpacked item with no finer diagnosis is `no_feasible_placement` in every engine. Rust used to say `search_exhausted` or `exact_search_incomplete`, and the JavaScript fallback `search_exhausted`. | Rust, Node, browser | Also match `no_feasible_placement`. The old codes still validate. |
| `unpacked_items` follows request order, then instance number (`crate#2` before `crate#10`), in the answer and in every alternative. | Python, PHP, JavaScript fallback | Do not rely on the old order. |
| The dearest containers a request can open must cost at most `9007199254740991` minor units in all, and their rate tables' top brackets must bill at most that in all. Otherwise the request is `above_maximum` at `/containers`. | All engines | Lower the stated `quantity` of expensive containers, or split the order. |
| A commerce input integer outside ±(2^53 - 1), including a policy rule's `priority`, is refused with `expected an exact integer`. | Python, PHP, Rust | Keep commerce integers within that range. |
| PHP refuses U+00A0 as padding around a measure or before its unit (`"100\u00a0mm"`), as the other engines already did. | PHP | Trim the padding. A mixed fraction (`"12\u00a01/2"`) is still accepted. |
| A whole JSON-number length from `1e21` up is `above_maximum`, not `wrong_type`. | JavaScript fallback | Branch on `above_maximum`. |
| PHP's array path refuses `tag_limits: []`, an associative `hull_vertices` and a missing `prices_minor` as a request error, instead of a PHP warning. | PHP | Send `tag_limits` as an object and `hull_vertices` as a list. |
| `exact_small` pinned alone (`solvers: ["exact_small"]`) opens as many containers as the order needs, instead of leaving items unpacked. | Rust, Node with the compiled addon, browser | Expect more containers and fewer unpacked items. |
| The JavaScript fallback ranks `layer` and `maximal_spaces` candidates by Rust's far-corner key, and no longer places an item under the overhang of a `single` ground-contact item resting on one supporter. | JavaScript fallback | Expect different, still valid placements. |

## 1.11.0

| Change | Affects | What to do |
| --- | --- | --- |
| Money has one ceiling, `9007199254740991` minor units. A rate table whose top bracket passes it is `above_maximum` at `/containers/<n>/rate_table`, a quote past it is refused, and so is a revision whose cut box is priced past it. | All engines | Keep amounts under the ceiling. |
| `RatingRejection::AmountOutOfRange` is now `AmountAboveCeiling(i128)`. | Rust | Update your match arms. |
| The measure grammar is stricter. `1e2`, `_`, non-ASCII digits, `.5`, `5.`, `0x64` and spelled-out units (`100 millimeters`) are `wrong_type`, `must be a measure`. At most 18 decimal places are allowed. | All engines | Send plain decimals or fractions with unit codes. |
| A `hull_vertices` list longer than 32 points is `above_maximum`, `must have at most 32 vertices`. | All engines | Simplify the hull. |
| Equally ranked container types open in code-point order of their ids. Policy citations and error lists use the same order. | PHP, JavaScript fallback | Do not rely on the old order. |
| Whether an unpacked item reads `insufficient_support` or `no_feasible_placement` no longer depends on host load, and PHP's `Packer::pack` no longer throws `TimeLimitReached`. | Python, PHP, JavaScript fallback | Remove any workaround for flaky reasons. |
| `Container.tag_limits` is read-only, `Item.metadata` and `Container.metadata` are copies, and commerce snapshots hold read-only values. | Python object API | Set values before you construct the object. |
| `shipping_cost` and `lowest_landed_cost` results carry `optimality.lower_bound`. An answer that attains it reports `status: optimal` and `code: proven_optimal`. | All engines | Treat `optimal` as success, like `feasible`. |
| `AccessorialCharge::chargeMinor()` takes and returns `int|string`. It returns a string only past `PHP_INT_MAX`. | PHP typed API | Handle a string if your amounts can be that large. |
| `GussetedBag` gains `bottom_gusset_depth` and `orientation`, and `Container` gains `upright_frame`. | Rust | Add the fields to struct literals and full patterns. |

## 1.10.0

| Change | Affects | What to do |
| --- | --- | --- |
| `units` accepts only `length`. Any other key, such as `units.weight`, is `not_allowed`, `is not a known field`, at `/units/<key>`. Before, a request with `"units": {"weight": "kg"}` silently read each bare weight as grams. | All engines | Write the unit on each weight (`"2.5 kg"`). |
| Container instance ids count per type: `pair#1`, `large#1`, not `pair#2`, `large#10`. | Rust, Node with the compiled addon, browser, the Rust Python binding | Do not match ids by a global number. |
| A `rate_table.currency` without a request `currency` is `missing_field` at `/currency`, and a different one is `not_allowed`. | All engines | Declare a matching top-level `currency`. |
| An unknown `deformable_boundary.kind` reads `must be one of ["flat_bag","gusseted_bag"]`. | All engines | Do not match the old message text. |
| A signed rotation code on an item that is not a `convex_hull` is `invalid_value`. | All engines and validators | Use the six legacy codes for boxes. |
| An explicit rotation list that leaves nothing after `keep_upright` is `invalid_value`, `must allow at least one rotation after keep_upright`. The JavaScript fallback used to answer with every item unpacked. | All engines | Allow at least one upright rotation. |
| Every placement carries a `placement_id`, and a 1.10 validator reports `placement_id_mismatch` on a result written by 1.9 or earlier. | All validators | Re-pack, or validate with the version that produced the result. |
| A made-to-measure fixed placement becomes stock `<type>@<revision>#<instance>` when a revision is derived, and `verify_revision_chain` needs the approved artifact. | All engines | Pass the artifact to `verify_revision_chain`. |
| A Rust nested `as_item` stays upright. | Rust | Re-check nested plans. |
| `Container`, `PackingRequest`, `RateTable`, `PackingResult`, `FixedPlacement`, `DeformableBoundary` and `Rotation` gained fields or variants. | Rust | Update struct literals and add wildcard arms. |

## 1.9.0

| Change | Affects | What to do |
| --- | --- | --- |
| With `minimum_support_ratio` above 0, a placement whose centre of gravity is unsupported is refused. | Rust, JavaScript fallback | Expect different answers. |
| `validate` checks the centre of gravity and shared top load, adds `centre_of_gravity_unsupported` and `top_load_exceeded`, and names the overloaded bearer. | Every validator | Update code that matches issue text. |
| A weight past `2^63 - 1` ticks, or a payload that passes it, is `above_maximum`. A JSON-number weight past `2^53 - 1` is `invalid_value` and must be written as a string. In JavaScript, `ticks` and a `shipping_cost` score position become a `BigInt` past `2^53 - 1`. | All engines, `@packvium/engine`, `@packvium/browser` | Use `stringifyExact` and `parseExact` for such numbers. |
| A length past `2^53 - 1` ticks, or a box over `10^30` cubic ticks, is `above_maximum`. | All engines | Check your units. |
| A zero-size side and an obstacle outside its container are `invalid_value`. | All engines | Fix the dimensions. |
| With `container_plan_beam_width` above 1, the beam runs at least width × container-type trials. | All engines | Expect different answers under a low node limit. |
| PHP `quality` matches Python, and nested and compressible items under a clearance follow stricter rules. | PHP; all engines for nesting and crush | Expect different answers. |

## 1.8.0

| Change | Affects | What to do |
| --- | --- | --- |
| A complete answer that attains its bound reports `status: optimal` and `code: proven_optimal` instead of `feasible`. | All engines | Treat `optimal` as success. |
| `validate` checks the stated bound: `optimality_bound_mismatch`, `optimality_gap_mismatch`, `score_below_bound`, `unproven_optimality_claim`. | Every validator | Validate with the version that produced the result. |
| `keep_upright`, `stackable`, `must_be_on_floor` and `configuration.require_placement_coordinates` must be `true`, `false` or `null`. Anything else is `wrong_type`. | All engines | Send JSON booleans. |
| A start that finishes exactly on its effort budget reads `complete` instead of `effort_limit`. Under an `effort_budget`, Python and PHP no longer split `time_limit_ms` across starts. | All engines | Expect different termination flags. |
| `validate` on `@packvium/engine` works without the compiled addon, and `ValidatorUnavailableError` is deprecated. | Node | Remove the catch. |
| A named `homogeneous_blocks` solver outside `quality` now packs. | All engines | Expect it to place items. |

## 1.7.0

| Change | Affects | What to do |
| --- | --- | --- |
| Object constructors raise `InvalidRequestError` (PHP `InvalidRequestException`), a subclass of the old error. A `FixedPlacement` with `container_instance` below 1 is refused by `pack` instead. | Python, PHP | Existing catches still work. |
| A value outside an enum is `not_allowed`: `allowed_rotations`, `output.length_unit`, `output.weight_unit`, `shape_type`, `ground_contact_rule`, `configuration.solvers` and others. `ticks` is no longer an output unit. | All engines | Use a listed value. |
| A custom `CandidateScorer`'s value dominates the rank. | Rust | Return 0 where you have no preference. |

## 1.6.0

| Change | Affects | What to do |
| --- | --- | --- |
| `Item` gains `stacking_group` and `accepts_stacking_groups`, and `Container` gains `deformable_boundary` and `made_to_measure`. | Rust | Add the fields, or build with `..Item::new(...)`. |

## 1.5.0

The Rust Python binding raises `PackviumError`, a `ValueError` subclass with `code`, `reason`
and `field`. Existing catches still work.

## 1.4.0

| Change | Affects | What to do |
| --- | --- | --- |
| A malformed request raises `InvalidRequestError` (PHP `InvalidRequestException`) with the message `invalid_request: <field>: <detail>`. | Python, PHP | Branch on `reason`, not on message text. |
| A request below a schema minimum, such as a negative length or a zero quantity, is refused instead of answered or defaulted. | All engines | Fix the request. |
| Container instance ids count per type. | PHP `quality`, Rust and JavaScript multi-type answers | Do not match ids by a global number. |
| `PackError::InvalidRequest` replaces `InvalidInput`, `InvalidNumber` and `UnsupportedUnit`, and `PackError` is `#[non_exhaustive]`. | Rust | Add a wildcard arm. |

## 1.3.0

The execution plan's canonical JSON follows RFC 8785. Its output changes for U+2028, keys
outside the Basic Multilingual Plane and floats, and a number beyond ±(2^53 - 1) is refused.

## 1.1.0 and 1.2.0

`container.access_directions` is honoured instead of refused as `unsupported_feature` (1.1.0).
1.2.0 changed no behaviour an existing caller relies on.
