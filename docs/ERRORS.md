# Errors

This page covers what a caller gets back when Packvium cannot answer, and how to handle it
without guessing. Every engine raises the same errors with the same fields, so the handling
below works the same whichever package you use.

## Two kinds of failure

**The request is wrong.** A value is missing, has the wrong type, is below its minimum, uses an
unknown unit, or names fixed placements that cannot hold. Nothing was solved. You get an
`InvalidRequestError` that names the value and the rule it broke. Fix the request: sending the
same request again gives the same error.

**The request is fine, but not every item fits.** This is not an error. The result says so in
its `status`, in `unpacked_items` (each with a `reason`) and in `termination`. The status values
are described in [PUBLIC-API.md](PUBLIC-API.md).

There is also a third case. `unsupported_feature` means the request uses a field this engine
does not implement yet. It has its own error type and code.

A request that an earlier release packed can be refused by a later one.
[UPGRADING.md](UPGRADING.md) names each such change by release, and says whether the input was
never supported or is a numeric guard added on purpose.

## The error object

| | Python | PHP | Rust | JavaScript |
| --- | --- | --- | --- | --- |
| Type | `packvium.InvalidRequestError` (a `ValueError`) | `Packvium\Serialization\InvalidRequestException` (an `InvalidArgumentException`) | `PackError::InvalidRequest(RequestError)` | `InvalidRequestError` (a `RangeError`) |
| Code | `error.code` | `$e->errorCode()` | `error.code()` | `error.code` |
| Reason | `error.reason` | `$e->reason()` | `error.reason()` | `error.reason` |
| Field | `error.field` | `$e->field()` | `error.field()` | `error.field` |
| Detail | `error.detail` | `$e->detail()` | `error.detail()` | `error.detail` |

Each type extends the error the engine raised before 1.4.0. Code that catches `ValueError`,
`InvalidArgumentException` or `RangeError` still catches it. `@packvium/engine` raises the same
`InvalidRequestError` whichever backend answers, JavaScript or native.

The browser package (`@packvium/browser`, WebAssembly) throws the same classes under the same
names: `InvalidRequestError`, `FixedPlacementError`, `UnsupportedFeatureError` and, for the
commerce API, `CommerceInputError`. The WebAssembly module raises an `Error` that carries the
core's `code`, `reason`, `field` and `detail`, and the package turns it into the matching class.
Before 1.7.0 it threw the message as a bare string.

### Its fields

- `code` is `invalid_request`. A subclass has its own code, such as `invalid_fixed_placement`.
- `reason` comes from a closed set. Branch on it in code.
- `field` is an [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901) JSON Pointer to the
  offending value in the request you sent. `/items/0/quantity` is the `quantity` of the first
  item. Inside a key, `~` is written `~0` and `/` is written `~1`. An empty string means the
  request as a whole.
- `detail` is the rule in words, for example `cannot be negative`.

The message is `invalid_request: <field>: <detail>`, identical in every engine, so a log line
reads the same whichever service wrote it. Show the message to a person, and branch on `reason`
and `field` in code.

### Reasons

| Reason | Detail | Example field |
| --- | --- | --- |
| `missing_field` | `is required` | `/items/0/dimensions/height` |
| `wrong_type` | `must be an integer` (or a number, a boolean, an object, a list, a string, a measure) | `/items/0/quantity` |
| `below_minimum` | `must be at least 1` | `/configuration/max_containers` |
| `below_minimum` | `must be at least -9007199254740991`, for a seed below `-(2^53 - 1)`: the seed is the one configuration integer that may be negative | `/configuration/seed` |
| `above_maximum` | `must be at most 9007199254740991`, for any integer field written past `2^53 - 1`, the seed included, and a literal of any length | `/configuration/seed` |
| `wrong_type` | `must be an integer`, for a seed written as a fraction (`7.5`), a string (`"7"`) or a boolean. Python, PHP and JavaScript accepted these until 1.13 (Python and PHP read them as 7, 7 and 1). `7.0` is the integer 7. To move a seed that is now past the range, see "Moving a seed into the range" in `docs/UPGRADING.md` | `/configuration/seed` |
| `above_maximum` | `must be at most 1` | `/items/0/minimum_support_ratio` |
| `above_maximum` | `must be at most 9007199254740991 ticks`, for any length past `2^53 - 1` ticks, about 563,000 km | `/containers/0/inner_dimensions/length` |
| `above_maximum` | `must enclose at most 10^30 cubic ticks`, for a box past about 244 million cubic metres | `/containers/0/inner_dimensions` |
| `above_maximum` | `must be at most 9223372036854775807 ticks`, for any weight past `2^63 - 1` ticks, about 1.15 million tonnes | `/items/0/weight` |
| `above_maximum` | `must weigh at most 9223372036854775807 ticks in all, with the heaviest tare`, when every item's weight times its quantity, plus the heaviest container tare, passes `2^63 - 1` ticks. A made-to-measure container counts at its largest box, board included | `/items` |
| `above_maximum` | `must price its top bracket at most 9007199254740991 minor units with the fuel surcharge`, when a rate table's highest price or its minimum charge, plus the fuel surcharge on it, passes `2^53 - 1` | `/containers/0/rate_table` |
| `above_maximum` | `must cost at most 9007199254740991 minor units in all across the containers the items can open`, or `must bill at most ...` for the rate tables' landed top brackets. This applies when the dearest containers the request can open (as many as it has items, each type up to its `quantity`) sum past `2^53 - 1`. A made-to-measure container counts at its largest box | `/containers` |
| `above_maximum` | `must hold at most 1000000 units in all`, when the items' quantities sum past one million. Every engine solves one instance per unit and lists each unpacked one, so this is checked before any solve. 1.13 admitted any total; a total of a million or less is what was measured as answered (1.14, see `docs/UPGRADING.md`) | `/items` |
| `above_maximum` | `must bill at most 9223372036854775807 weight ticks in all across the containers the items can open`, under `shipping_cost` or `lowest_landed_cost` with a `dimensional_weight_divisor`. It applies when the items' weight plus, for the dearest containers the request can open, each one's largest billable dimensional weight and its tare (a made-to-measure container's at its largest box) sum past `2^63 - 1` ticks. Boxes opened are at most the item count and at most `configuration.max_containers` when it is set, so a lower limit or a smaller stated `quantity` admits the request (1.14, see `docs/UPGRADING.md`) | `/containers` |
| `above_maximum` | `must have at most 32 vertices`, for a `hull_vertices` list of 33 or more points. It is read before any vertex, so it wins over a bad coordinate | `/items/0/hull_vertices` |
| `invalid_value` | `must be written as a string past 9007199254740991`, for a weight written as a JSON number past `2^53 - 1`, which JavaScript has already rounded before it reads it | `/items/0/weight` |
| `negative_measure` | `cannot be negative` | `/containers/0/inner_dimensions/width` |
| `invalid_unit` | `has an unknown unit "furlong"` | `/units/length` |
| `duplicate_id` | `repeats the id "box"` | `/containers/1/id` |
| `not_allowed` | `must be one of ["fast","balanced","quality","exact_small"]` | `/configuration/solver_profile` |
| `not_allowed` | `is not a known field` | `/configuration/top_k` |
| `not_allowed` | `cannot be combined with deformable_boundary`, for a wall-anchored field on a flat bag | `/containers/0/axles` |
| `invalid_value` | `must be positive` or `exceeds inner_dimensions width`, for a gusseted bag's `side_gusset_depth` that is zero ticks once read, or deeper than the bag is wide (1.10) | `/containers/0/deformable_boundary/side_gusset_depth` |
| `not_allowed` | `cannot be combined with made_to_measure`, for `outer_dimensions` on a made-to-measure container | `/containers/0/outer_dimensions` |
| `invalid_value` | `must not be empty`, for an empty stacking group name | `/items/0/accepts_stacking_groups/1` |
| `wrong_type` | `must be a list` for a tag list that is not one, and `must be a string` for an entry that is not a string, in `items[].tags`, `items[].incompatible_tags`, `items[].eligible_container_tags` and `containers[].tags`. An empty string is a tag. The request schema has always typed these as arrays of strings; 1.13 packed some other values in some engines (1.14, see `docs/UPGRADING.md`) | `/items/0/tags/1` |
| `invalid_value` | `must be positive`, for a side of an item, a container (inner or outer) or an obstacle that is zero ticks once read. `"0"` and `"0.00001"` mm both count | `/items/0/dimensions/width` |
| `invalid_value` | `lies outside inner_dimensions`, for an obstacle, or one of its `additional_boxes`, that does not fit inside its container | `/containers/0/obstacles/0/additional_boxes/1` |
| `invalid_value` | `must list exactly the front and the rear axle`, `must place the front axle nearer the origin than the rear axle` or `must lie within inner_dimensions length`, for a container's `axles`; a bad entry is named itself, for example `/containers/0/axles/1/position` | `/containers/0/axles` |
| `invalid_value` | `must be positive`, `exceeds inner_dimensions` or `does not divide inner_dimensions minus minimum`, for a made-to-measure axis | `/containers/0/made_to_measure/increment/width` |
| `invalid_value` | `prices the largest box above 9007199254740991` | `/containers/0/made_to_measure/cost_per_square_metre_minor` |
| `invalid_value` | `must be less than the item's height`, for a `nesting_height` that is not below the item's own `dimensions.height`, compared in ticks | `/items/0/nesting_height` |
| `wrong_type` | `must be a string`, for a `currency` that is not one (1.10) | `/currency`, `/containers/0/rate_table/currency` |
| `invalid_value` | `must be three capital letters (ISO 4217)`, for a `currency` outside `^[A-Z]{3}$`: lowercase, two or four letters, a trailing newline, a capital outside ASCII (1.10) | `/currency` |
| `missing_field` | `is required when a rate_table declares a currency`, for a `rate_table.currency` in a request that has none (1.10) | `/currency` |
| `not_allowed` | `must equal the request currency "USD"`, for a `rate_table.currency` other than the request's. The engines never convert (1.10) | `/containers/0/rate_table/currency` |
| `invalid_value` | the engine's own text, for anything the rules above do not name | `""` |

## The rules a request is checked against

The rules come from the request schema.

### Minimums and lists

Every `minimum` in the schema is a rule, and so is the physical one that no length or weight is
negative.

Every `enum` in the schema is a rule too. A solver profile, objective, solver name, rotation,
output or dimensional-weight unit, ground contact rule, shape type or access direction outside
its list is `not_allowed` at its own pointer, such as `/items/0/allowed_rotations/1`. The
detail gives the list.

### Rotations

Since 1.10 a rotation list uses the item's own vocabulary. A box has the six legacy codes, and a
`convex_hull` has all 24. One of the 18 signed codes on an item that is not a hull is
`invalid_value` at its pointer, with the detail
`a signed rotation code requires shape_type convex_hull`.

A fixed placement's orientation follows its item's vocabulary in the same way. An unknown code
is refused as `invalid_fixed_placement` with reason `malformed`, and a signed code on a non-hull
with reason `invalid_value`.

An explicit rotation list must leave at least one code after `keep_upright` is applied.
Otherwise the request is `invalid_value` at `/items/<i>/allowed_rotations`, with the detail
`must allow at least one rotation after keep_upright`. This check runs after the item's
rotation vocabulary, shape and boolean checks, so a malformed code or flag is reported first.

### Unknown keys

`configuration` and its `effort_budget` are closed, as the schema declares them. A key they do
not name, such as `profile` instead of `solver_profile` or `top_k` instead of `alternatives`, is
refused rather than silently ignored. When there are several, the first in code-point order is
named.

The schema closes the request's other objects too, but today the engines enforce that only for
`configuration`, `policy`, `fixed_placements`, and a container's `deformable_boundary` and
`made_to_measure`. An unknown key anywhere else is still ignored.

### Nulls, integers and booleans

A JSON `null` for an optional field means the default.

An integer is judged by its value, the way JavaScript has to judge it. `2.0` is `2`, while
`true`, `"2"` and `2.5` are not integers, and a whole number beyond 2^53 - 1 is
`above_maximum`.

A boolean is JSON `true` or `false` and nothing else. `"no"`, `"true"`, `0` and `1` are
`wrong_type` with the detail `must be a boolean`, at `keep_upright`, `stackable`,
`must_be_on_floor` and `configuration.require_placement_coordinates`.

### Units

`units` is an object or null. `units.length` is null (millimetres) or one of the schema's
codes. Because the schema types it by that list alone, any other value is `invalid_unit` at
`/units/length`, whether it is `25`, `true`, `{"unit": "mm"}` or `"furlong"`. The same holds for
a measure's own `unit`.

A null `units.length`, `output.length_unit` or `output.weight_unit` is the default in every
engine. Before 1.8.0 Python failed on each of the three with an `AttributeError`.

`units` is closed. Since 1.10.0 every engine refuses a key other than `length` as
`not_allowed`, `is not a known field`, at `/units/<key>`. It names the first such key
in code-point order, after the `units` type check and before `units.length`.

The key this rule was written for is `weight`. There is no request-wide weight unit: a weight
takes its unit from the measure (`"2.5 kg"`, `{"value": "2.5", "unit": "kg"}`), and a bare
number is grams. Until 1.10.0 a request with `"units": {"length": "cm", "weight": "kg"}` and
`"weight": 2` packed a 2 g item with no error and no warning. It is now refused, so write the
unit on each weight.

## When a request breaks several rules

Every engine reports the first broken rule, in one fixed order:

1. A field the engine does not implement yet (`unsupported_feature`, before any request error).
2. `units`.
3. `output`.
4. `currency` (1.10): its type, then its shape.
5. `configuration`: an unknown key first, then each field's value, with
   `require_placement_coordinates` just before `effort_budget`.
6. Each item in list order. Within an item, its fields in a fixed order: `id` before
   `quantity`, the tag lists (`tags`, `incompatible_tags`, `eligible_container_tags`) after
   `hull_vertices`, and the three booleans last, in schema order.
7. Repeated item ids, once every item is well formed, naming the later of the two.
8. Each container, in the same way, its `tags` straight after `tag_limits`. Two parts of a
   container have an order of their own:
   - A `rate_table`'s `currency` comes after the table's integers: its own type and shape
     first, then a missing request currency, then a different one.
   - A `deformable_boundary` reads top to bottom (1.10): its type, a missing `kind`, `kind`,
     an unknown key (first in code-point order; for a `flat_bag` that includes
     `side_gusset_depth`). For a `gusseted_bag` it then checks a missing `side_gusset_depth`,
     its measure rules, `must be positive` and `exceeds inner_dimensions width`, all before the
     container fields a bag refuses.
9. Repeated container ids.
10. The request's totals: weight in all with the heaviest tare, then money across the
    containers the items can open, then units in all, then the weight a billing objective can
    sum (1.14).
11. Fixed placements.

This order does not depend on the order the request was written in.

## A request built from objects

Python's and PHP's object API (`Packer(config).pack(items, containers)`, PHP
`(new Packer($config))->pack(...)`) refuses what the JSON path refuses, with the same type and
reason. It does so in two places.

### When an object is built

`Item.create(..., quantity=0)`, `Dimensions.mm("-1", 1, 1)` and `Length.of(1, "furlong")` each
raise an `InvalidRequestError` with the JSON rule's `reason` and an empty `field`. The object is
not part of a request yet, so it has no position. Its message is the text the constructor has
always used (`item quantity must be positive`), without the `invalid_request:` prefix.

Two cases are still a `TypeError` in Python: a mistyped measure (`Length.mm(1.5)`) and a flag
that is not a boolean (`Item.create(..., stackable="no")`, which is also `wrong_type`).
In PHP, `bool` parameters refuse a non-boolean with PHP's own `TypeError` under
`strict_types`. Without `strict_types`, PHP converts the value before the constructor runs.

### When `pack` is called

The objects are checked in the JSON order: the `currency` argument, configuration, items, item
ids, containers, container ids, then fixed placements. A refusal here carries the JSON `field`
and message. It covers:

- a quantity or limit beyond 2^53 - 1 (`/items/0/quantity`, `above_maximum`);
- a repeated id (`/items/1/id`, `duplicate_id`);
- an empty stacking-group name;
- a flat bag or a made-to-measure container combined with a field it cannot take;
- a fixed placement out of the schema's shape: `FixedPlacementError` with reason `malformed`,
  for an empty item or container type, or a `container_instance` below 1 or beyond 2^53 - 1 at
  `/fixed_placements/0/container_instance`.

A set the object holds, such as accepted stacking groups or tag limits, is walked in code-point
order. The index in `field` counts in that order, not in the order the values were written.

Because a constructor refuses while the object is being built, a request with two faults
reports the constructor's fault before any `pack` fault, whatever the JSON order says.

### Differences kept on purpose

- An unknown `objective` keeps its older `UnknownObjectiveError` on the object path.
- An unknown solver name keeps its `UnknownSolverError` (PHP `UnknownSolverException`).
- An unknown access direction keeps its `InvalidDirectionError`, with code
  `invalid_direction` ([PUBLIC-API.md](PUBLIC-API.md)).
- A fixed placement's position is a `Point` of integer ticks, which cannot hold a negative
  coordinate. Reading one with the measure factory (`Length.parse`) refuses it as
  `negative_measure`, where the JSON path names the placement (`invalid_fixed_placement`,
  `malformed`).
- A model rule the JSON rules do not have, such as a rate table out of order, is still
  `invalid_value` with no field on the JSON path, as every engine answers it.
- A nesting height that is not below the item's own height is a JSON rule with its own
  field. Built as an object, the constructor still refuses it with an empty
  field, like every constructor rule.


## Fixed placements

`FixedPlacementError` (PHP `FixedPlacementException`) is an `InvalidRequestError` with the code
`invalid_fixed_placement` and one of three reasons.

`malformed` means an entry does not have the schema's shape, or a coordinate is negative or not
a measure. `field` points at the bad value, for example `/fixed_placements/0/position/x`.

`cannot_hold` means the fixed set is well formed but is not a valid packing on its own: an
unknown item or container type, a collision, too much weight, or a flat bag past its girth
(`bag_girth_exceeded: mailer#1`). `field` is `/fixed_placements`.

`invalid_value` (1.10) covers two rules:

- An orientation that is one of the 18 signed codes fixes an item that is not a `convex_hull`.
  The field is `/fixed_placements/<i>/orientation`, with the detail
  `fixed_placements[<i>].orientation: a signed rotation code requires shape_type convex_hull`.
- A `placement_id` is not the entry's own. The entry's own id is the canonical JSON of
  `["<container_type>#<container_instance>", x, y, z, "<item_type>", "<orientation>"]`, with
  the position in ticks and instance 1 when absent or null. The same array written with spaces is a
  different string. The field is `/fixed_placements/<i>/placement_id`, and the detail is
  `fixed_placements[<i>].placement_id must be <the entry's id>`, quoting the id by its
  canonical JSON as every refusal quotes a value:
  `must be "[\"crate#1\",0,0,0,\"cube\",\"LWH\"]"`.

A `placement_id` that is not a string is `malformed`
(`fixed_placements[<i>].placement_id is a string`), and `null` counts as absent. It is checked
last in its entry, after the position it restates.

An entry with a coordinate past 2^53 - 1 ticks has no canonical id. Its id is not judged, and
admission refuses the entry as `cannot_hold` (`outside_container`), since no container is that
large.

The code and reason follow the orientation rule above. Every shape error of an entry is
`invalid_fixed_placement`, and `invalid_value` is the reason for a well-typed value that breaks
its rule.

The message keeps the form `invalid_fixed_placement: <detail>`, for example
`invalid_fixed_placement: collision: cube#1 with cube#2`.

## Handling it

Python:

```python
from packvium import InvalidRequestError, pack_from_dict

try:
    result = pack_from_dict(request)
except InvalidRequestError as error:
    if error.reason == "negative_measure":
        highlight(error.field)          # "/items/0/dimensions/width"
    log.warning(str(error))             # "invalid_request: /items/0/dimensions/width: cannot be negative"
```

PHP:

```php
use Packvium\Serialization\ArrayCodec;
use Packvium\Serialization\InvalidRequestException;

try {
    $result = ArrayCodec::pack($request);
} catch (InvalidRequestException $e) {
    $field = $e->field();               // "/items/0/quantity"
    $reason = $e->reason();             // "below_minimum"
}
```

Rust:

```rust
match packvium_core::pack_json(&request) {
    Ok(result) => use_result(result),
    Err(PackError::InvalidRequest(error)) => reject(error.reason(), error.field()),
    Err(other) => return Err(other.into()),
}
```

JavaScript:

```js
import { InvalidRequestError, pack } from '@packvium/engine';

try {
  const result = pack(request);
} catch (error) {
  if (!(error instanceof InvalidRequestError)) throw error;
  showFieldError(error.field, error.detail);
}
```

A Rust caller can also branch on `PackError::code()`, and a Python caller of the Rust binding
on `PackviumError.code`. Both use the same closed set.

## Through a native backend

`@packvium/engine`, `packvium-native` and `packvium/native-bridge` can put the Rust engine
behind a pure one. They re-raise its refusal as the pure engine's own class, with the same
`code`, `reason`, `field` and `detail`, so a caller never needs to know which backend answered.

A native failure that names no refusal, such as a panic caught at the boundary, is handled
differently by language. PHP answers it with the pure engine instead, while Python and
JavaScript re-raise it unchanged.


## Plan revisions and artifacts

The revision and artifact builders refuse with their own closed codes. `PlanRevisionError.code`
is one of `invalid_revision`, `invalid_event`, `event_conflict`, `invalid_artifact`, or one of
the canonical-form codes. Their messages quote the values they name as canonical JSON, so they
are identical in every engine too. The revision and artifact sections of
[PUBLIC-API.md](PUBLIC-API.md) describe both builders.
