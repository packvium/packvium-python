# Upgrading within 1.x

Every 1.x release keeps the request and result schemas compatible: a field never changes its
meaning. A release also keeps answering what the previous release's schema, documentation and
shared tests said was supported. That is not the same as "nothing changes". A release can change
four kinds of thing, and this page names each one it changes, newest first, with what to do:

- **Refused, never supported.** Input outside the published request schema or the documented
  type, which only worked because some engines did not look (`"tags": 5`), or which the engines
  answered in different ways. A release may refuse it.
- **Supported input narrowed.** Input the schema and the docs admitted, which a release refuses.
  This is the one kind 1.x does not do. Release 1.14.0 does it in three numeric guards and in
  two calls of Python's intelligence object API, and lists each by name, with what was
  supported and the route that remains.
- **Answered differently.** The same valid request gets another valid answer: a different
  packing, a different code for an item left out, a different exception class. Which valid
  packing is found is not part of the contract.
- **Accepted now.** A call that failed works.

Sections for 1.13.0 and earlier were written before this sorting and list each change as it was
recorded.

Pure additions, such as a new optional field or a new example, are left out. Each package's
`CHANGELOG.md` has the full list.

## How to upgrade safely

1. Read the sections for every release between your version and the new one.
2. Run your own requests through the new version and validate the answers with `validate`
   before you switch over.
3. If you store results, keep the version that produced them: some validator checks were
   added in later releases (see 1.10.0 and 1.14.0).

## 1.15.0

No request or result field is added or taken away. Rust gains exported types; no other call changes.

### Refused now, never supported

The engines answered these in different ways before.

| What 1.14.1 did, and what 1.15.0 does | Affects | What to do |
| --- | --- | --- |
| **A fraction with more than 4,300 digits on a side,** not counting leading zeros, in a measure. Python, Java, .NET and Go could not read it exactly. 1.15.0 refuses it as `wrong_type`. | PHP, Rust, JavaScript | Shorten the fraction. |
| **A made-to-measure box whose largest cut weighs too much.** Its tare, its board and the items together may not pass `2^63 - 1` weight ticks. Python and JavaScript answered; the other engines stopped with an error of their own. 1.15.0 refuses it with `above_maximum` at `/items`, or at `/containers` when the boxes of a billing objective pass it together. | All engines | Correct `tare_per_square_metre`. A box of one cubic metre reaches the limit near 190,000 tonnes of board per square metre. |
| **Commerce: `{}` where a list belongs, or `[]` where an object belongs.** | Java | Send the kind the document asks for. |

### Answered differently

- A request whose `effort_budget` ran out with units left can place more of them, in more containers.
  The result still says `effort_limit_reached`. Without a budget nothing changes.
- Rust fills a made-to-measure box as the other engines do when the budget is small.
- `top_load` in answers of Rust's block solver is the weight a piece bears. It was zero.
- A fraction with more than 64 digits on a side is read as its value in Python, Java, .NET and Go.
- Rust says `axle_overloaded` for a light item beside a very heavy tare, where it said
  `no_feasible_placement`.
- Commerce in Java: an object keyed `"0"` to `"n-1"` no longer equals a list in a policy predicate,
  and `in` looks at its keys.
- Commerce in PHP and Java: U+2028 and U+2029 are written literally in the canonical JSON, so a
  stored result that holds one has other bytes and another hash. Java writes an empty object as `{}`.

### Accepted now

- `12.0` for a whole number in an execution plan, within plus or minus `2^53 - 1`. JavaScript
  already read it.
- Commerce in PHP and Java: zones named `"0"` to `"n-1"`, an accessorial with a numeric id, a context
  field named `"0"`. PHP cannot tell such an object from a list, so it reads a list there too;
  [COMMERCE-API.md](COMMERCE-API.md) has the details.
- Commerce in Python, .NET and Go: `null` for `tariffs`, `policy_rules` or `catalogs`, which reads as
  absent.
- .NET: a made-to-measure box heavier than half the weight limit.

## 1.14.1

A patch: no request or result field and no call is added or taken away. `validate` reports one new
issue code, `duplicate_container_id`.

### Refused now, never supported

Outside the schema or the documented type before, and already refused by most engines.

| What 1.14.0 did, and what 1.14.1 does | Affects | What to do |
| --- | --- | --- |
| **`containers[].axles` other than one front and one rear axle, in that order, inside the container.** PHP ignored a third axle; other engines failed without naming the field. 1.14.1 refuses it at the field. | All engines | Send exactly two axles, front first. |
| **`outer_dimensions` smaller than the inner ones.** | JavaScript, Rust | Correct the outer size, or leave it out. |
| **An empty `items`, `containers` or `id`.** | JavaScript | Send at least one of each, with an id. |
| **A fraction written as a JSON number inside a measure,** `{"value": 1.5}`. A bare `1.5` was already refused. | PHP, Rust | Write it as text: `{"value": "1.5"}`. |
| **A measure whose `value` is a boolean or a list.** | PHP, JavaScript | Send an integer or text. |
| **A commerce `in` or `not_in` whose value is not a list or text,** once the rule is reached. `not_in 5` allowed the request in some engines. | Commerce, all engines | Send a list. |
| **`NaN` or an infinity at any depth of an outcome payload,** and a catalog version past `2^63 - 1` (JavaScript: past `2^53 - 1`). | All engines | Send a finite number. |

### Answered differently

- A load of one item type can use fewer or cheaper boxes, and `termination.starts` can list a
  second start, `homogeneous_blocks`. Under `fast`, `all_required_starts_completed` is false where
  the first start already settled the answer and the second did not run, as under `balanced`.
- An item too large only with its clearance is `no_compatible_container_dimensions`, not
  `no_feasible_placement`.
- A `lowest_cost` answer whose second plan was cut by a limit now says so in `termination`.
- `validate` can report `gross_weight_mismatch` and `duplicate_container_id`, and refuses a policy
  citation that does not name the whole `id@version`. It judges a stored result, so a result
  edited by hand can fail where it passed.

- A `max_restarts` budget of two or more pays for that second start, and
  `termination.any_start_truncated` is true where the budget cut it. The JavaScript fallback runs
  its own orderings first, so it needs a budget past `multi_start_orders`.
- JavaScript without WebAssembly throws `InvalidRequestError` (`invalid_request`) for a malformed
  request `policy`, as with it. It threw `PolicyError` (`policy_error`); a caller that catches only
  that one has to catch the other too.

### Accepted now

- `2.0` where an integer request field or a catalog version allows 2.
- `null` for `policy`, `applies_to`, `axles[].max_load`, `tare_per_square_metre` (Rust) and
  `catalog_versions_used` (JavaScript), which reads as absent.

## 1.14.0

### Supported input that 1.14.0 narrows

The 1.13.0 request schema types `configuration.seed` as an integer and an item's `quantity` as an
integer of at least 1, with no ceiling on either, and it has no bound on what a billing
objective's containers could bill. These three guards were added on purpose, for numeric safety,
and each refuses something 1.13.0 answered. They are exceptions, not a pattern. Two calls of
Python's intelligence object API are narrowed too; they are listed in their own section below,
each with the call that replaces it.

| What 1.13.0 did, and what 1.14.0 does | Affects | What to do |
| --- | --- | --- |
| **A seed outside plus or minus `2^53 - 1`.** 1.13 packed `configuration.seed` of `9007199254740992`, `2^63 + 1` and `-(2^53)` in Python, PHP and JavaScript, and the typed call `PackingConfig(seed=2**63 + 1)` in Python. 1.14 refuses all of them before any solve with `above_maximum` or `below_minimum` at `/configuration/seed`, and the typed call raises `InvalidRequestError` the same way. | All engines, JSON and typed | Send the seed's residue, as in "Moving a seed into the range". A custom ordering that needs the whole number keeps it in its own object. |
| **More than 1,000,000 units in all.** 1.13 admitted any total (Python admitted 600,000 + 400,001 units). What was measured as answered was a total of 1,000,000 or less; above it nothing was measured, PHP exhausts its default memory near 100,000 units, and Rust aborted on the allocation at `2^52`. 1.14 refuses a total above 1,000,000 with `above_maximum` at `/items`, before any solve, whether it is one line or several. | All engines, JSON and typed | Keep a request at 1,000,000 units or fewer. Splitting a coupled shipment is not equivalent: the two halves are packed as two orders. See "Units in all" in [UNITS-AND-NUMERICS](UNITS-AND-NUMERICS.md#units-in-all-1140). |
| **A billing objective that could bill past `2^63 - 1` weight ticks.** Under `shipping_cost` or `lowest_landed_cost` with a `dimensional_weight_divisor`, 1.13 had no such ceiling. 1.14 sums the weight of the items and the dearest boxes that could open, at most as many boxes as there are items and at most `max_containers` when it is set, and refuses a sum past `2^63 - 1` with `above_maximum` at `/containers`. A request that 1.13 packed into one box is refused when the stock or the limit would let enough large boxes open (replay 3 below). | All engines, JSON and typed | Set `max_containers` to the boxes you can really use (1 or 2 admits the replay request), lower the stated `quantity` of the large boxes, or state the divisor and units so a box bills less. `max_containers` also limits what the packer may open, so choose it for that reason first. |

### Refused now, never supported

These were outside the schema or the documented type. Fix the request.

| What 1.13.0 did, and what 1.14.0 does | Affects | What to do |
| --- | --- | --- |
| **A seed that is not an integer.** `7.5`, `"7"` and `true` were packed by Python, PHP and JavaScript (Python and PHP read them as 7, 7 and 1). 1.14 refuses them with `wrong_type`, `must be an integer`, at `/configuration/seed`. `7.0` is 7 and `null` is the default 42, as before, except in Rust, which read `7.0` as 42 (see "Answered differently"). | All engines | Send the integer you meant. |
| **A tag list that is not a list of strings.** `items[].tags`, `items[].incompatible_tags`, `items[].eligible_container_tags` and `containers[].tags`. 1.13 packed `"tags": 5` in JavaScript (Rust did too, read from its source) but failed in Python (`TypeError`) and PHP, and packed `"tags": "ab"` in Python. Python, PHP and JavaScript all packed `"tags": {"a": 1}` and `"tags": [1]`. 1.14 refuses a non-list with `wrong_type`, `must be a list`, at the field, and a non-string entry with `wrong_type`, `must be a string`, at the entry (`/items/0/tags/0`). `null` is the default and `""` is a tag. The typed Python call refuses a non-string entry too. | All engines | Send each tag as a string, `"101"` where you sent `101`. Use the same spelling on the item and on the container. |
| **A list written as an object keyed `"0"`, `"1"`, ….** PHP's JSON entry point read `{"0": "LWH"}` as a list and packed `items`, `allowed_rotations`, `access_directions` and tag lists written so. Python and JavaScript already refused them. 1.14 refuses it in PHP with `wrong_type`, `must be a list`. A PHP array you decode yourself cannot tell the two apart and is read as before. | PHP | Send a JSON array. |
| **An integer literal of 309 digits or more.** 1.13 answered a 400-digit `quantity` with `above_maximum` in Python but `wrong_type` in PHP and JavaScript, stopped Python's `python -m packvium` with a `ValueError` at 5,000 digits, and failed Rust with a parse error (read from its source). 1.14 refuses it by sign, `above_maximum` or `below_minimum`, at its field in every engine, however long. `1e999` is still `wrong_type`. A literal in a field no rule reads, such as `metadata`, packs. | All engines | Nothing, unless you sent one by accident. |
| **`pack()` handed an infinity or `NaN`.** JavaScript's `pack()` of an already parsed request, with `quantity` `Infinity`, packed one item. `packJson` of the same text answered `wrong_type`. 1.14 refuses both with `wrong_type`, `must be an integer`. | JavaScript | Send a finite integer. |
| **A fixed coordinate past `2^53 - 1`.** A whole JSON number such as `2^60` in `fixed_placements[i].position` was refused in every engine, but PHP answered `malformed` (`is a measure`). 1.14 answers `outside_container` in all of them, with a negative one still `malformed`. | PHP, Java, .NET, Go, Rust | Branch on the code you now get. |
| **A metric that is not a number, in the intelligence layer.** `CandidateResult` of Python and JavaScript built one for `"bad"` and failed later in a comparison (Python with a `TypeError`), and Python read `True` as 1. 1.14 refuses it at construction with `NonFiniteMetricError`, "metric 'cost' is not a number". PHP refused it before. | Python, JavaScript | Send numbers. |
| **JavaScript `approveCatalog` or `approvePolicy` on a document with an invalid earlier version.** 1.13 read only the shape and published; 1.14 reads the whole document and refuses with `CommerceInputError`, as Python and PHP did. An approval costs O(document). | JavaScript | Validate and repair the stored document. |
| **A plan revision with a malformed event, handed to the outcome events.** `revisionOutcomeEvents` (JavaScript) and `revision_outcome_events` (Python) accepted a sequence written `"1"` and an event with an extra field, and failed with a `KeyError`, `TypeError` or `IndexError` on an event of unknown type, on `events` that is not a list and on an event that is not an object. 1.14 refuses all of them with `PlanRevisionError` (`invalid_revision`, `invalid_event`). A sequence written `1.0` now gives the id `...#1`; Python gave `...#1.0`. | Every engine; replayed in Python and JavaScript | A document the revision reader writes is unchanged. Replay an old `#1.0` id by reading its revision again. |
| **`validate` on a request with an item id or tag entry that is not a string, a list field written as an object, or a tag field that is not a list.** Python's `validate` and the .NET validator judged the result against such a request; the others refused it. 1.14 refuses it as `shape`: Python raises `TypeError` from `validate`, not `MalformedResult`, the other validators refuse in their own way (`MalformedResult` in PHP and JavaScript). No engine accepts such a request. | Python, .NET | Fix the request. |
| **A result `validate` reads as breaking the request's policy.** A result that breaks a participating `separate_tags`, `require_container_tag` or `limit_tag_per_container` rule of the request's `policy` validated clean before and now carries one `policy_rule_broken` issue per rule and container. An engine's own answer under that policy still validates: a 1.13 answer from Python, PHP and JavaScript under each of the three rule forms is clean under the 1.14 validators of all three. A rule an engine would refuse as written is skipped. | Every validator | Validate a result against the request it answers. Re-pack a result that someone assembled without the policy. |

### Answered differently

| What changed | Affects | What to do |
| --- | --- | --- |
| A seed written as a whole number with a decimal point, `7.0`, is 7 in the Rust engine, as it always was in the others. Rust 1.13 packed with the default 42 and echoed 42. | Rust, and the native packages built on it | Send `42` to keep the old orders, or nothing. The native packages were not re-run for this page. |
| Under `lowest_cost` a request with several box types can be answered by two cheaper boxes where 1.13 chose one dear one: two plans are built and the cheaper one kept. In replay 6, 1.13 opens `dear#1` (cost 1000) and 1.14 opens `cheap#1` and `cheap#2` (cost 200), in Python, PHP and JavaScript. | All engines | Expect different, valid and no costlier answers. |
| Under `quality`, the block start runs on all the time left and the starts after it share what it leaves, so a loaded host stops losing items to an even time slice. No answer under an effort budget changes. | Python, PHP, Java, .NET, Go | Expect different, valid answers. Not re-run for this page. |
| With more container types than a 64-bit total of their quantities can hold, Java and Go summed the stock past `2^63 - 1` and packed nothing; they now cap the sum and answer as the other engines. | Java, Go | Nothing. Not re-run for this page. |
| The ledger and the Pareto comparison test numbers by exact value. PHP used to refuse an event repeated as `1` then `1.0`, and JavaScript one repeated as `5` then `5n`, with a `DuplicateEventMismatch`; both are now the same event. PHP compared the integer `PHP_INT_MAX` with `2.0 ** 63` as equal, and now finds it smaller. | PHP, JavaScript | Do not rely on the old mismatch. |
| With more than one bad metric, `dominates` and `CandidateResult` name the first axis in code-point order, where the engines named the first in the order the mapping was built. | Python, PHP, JavaScript, Rust, Java | Do not match the axis in a message. |
| JavaScript's `OrderRunResult` keeps a `BigInt` metric, as Python keeps an `int`, where it used to refuse it. | JavaScript | Nothing. |
| Python's `python -m packvium` and `import packvium` no longer load `concurrent.futures.process`. | Python | Import `ProcessPoolExecutor` yourself if you took it from `packvium.solvers`; that module is implementation. |

### Accepted now

Each of these failed or was refused in 1.13 and works in 1.14. Nothing to do.

| What changed | Affects |
| --- | --- |
| `fixed_placements[i].container_instance: null` is instance 1 and `position: null` is the origin. 1.13 refused them as `malformed` ("counts from 1", "is a point object"). A `null` axis (`{"y": null}`) is still refused. | All engines |
| `"quantity": null` on an item is 1. Python raised a `TypeError`. | Python |
| `validate` reads a `null` optional request field (`configuration`, `fixed_placements`, an item's `quantity` or tag lists, a container's `tags`, and the others the validation contract lists) as left out. 1.13 refused the request as `shape`, or raised. A `null` required field and a `null` in the result are refused as before. | Every validator |
| JavaScript's `validate` accepts the fallback's own result when a weight or score is a `BigInt`. It threw `TypeError: Do not know how to serialize a BigInt`. | JavaScript fallback |
| Java's `ResultValidator.validate(Object, Object)` reads `Integer`, `Short`, `Byte`, `Double` and `Float`. They threw `ClassCastException`. | Java |
| A metric or an event payload number past `2^53 - 1` is admitted, as in 1.13, and compared by exact value, so the float `2.0 ** 53` is below the integer `2**53 + 1`: the one-box score `3628738960000000000` works as a `CandidateResult` metric, as `objective_score` of an `alternative_chosen` event, as an `int` and as a `float`. Infinities are admitted. | All engines (an integer past the range is exact in Python, PHP and JavaScript, where the metric type carries it; Rust, Java, .NET and Go hold a metric as a `double`) |
| A non-number metric in PHP is again the plain `\InvalidArgumentException`, so the 1.13 catch still catches it. For a bad `cost` metric, the constructor reports "test on profile fast: metric 'cost' is not a number" for that test and profile. `Pareto::dominates` uses "left candidate" or "right candidate" as the prefix. A `NaN` stays `NonFiniteMetricException`. | PHP |

### Python object API of the intelligence modules

| What changed | Affects | What to do |
| --- | --- | --- |
| `CandidateResult.metrics` and `OutcomeEvent.payload` are private, read-only `dict`s. Serialising, copying, pickling and `dataclasses.asdict` work as in 1.13; changing the mapping in place raises `TypeError`, and a dict you keep no longer changes the stored one. | Python | Build a new object instead of editing one. |
| The list fields of `ProfileReport`, `Recommendation`, `ValidationVerdict`, `DecisionOutcome` and `HoldoutEvaluation` are stored as tuples. `report.pareto_optimal == ["a"]` was true for a list passed in and is false now. | Python | Compare with tuples. |

### Replaying the 1.14.0 cases

Everything below needs only the installed package. Save the base request as `request.json`.

```json
{"units": {"length": "mm"},
 "items": [{"id": "a", "quantity": 1,
            "dimensions": {"length": "10", "width": "10", "height": "10"}}],
 "containers": [{"id": "box", "quantity": 1,
                 "inner_dimensions": {"length": "100", "width": "100", "height": "100"}}]}
```

Commands, one per package. A refusal is a non-zero exit or a thrown error that names the field.

| Package | Command |
| --- | --- |
| Python | `python -m packvium < request.json` |
| PHP | `vendor/bin/packvium < request.json` |
| JavaScript | `node --input-type=module -e "import {packJson} from '@packvium/engine'; let s=''; for await (const c of process.stdin) s+=c; console.log(packJson(s).slice(0,60))" < request.json` |

For Rust, Java, .NET and Go, send the same JSON through the package's own request entry point;
the shared request-error corpus holds them to the same refusals. The three commands above were run
on 1.13.0 and on the 1.14.0 tree, with the JavaScript fallback. The rows that name Rust, Java,
.NET and Go, and PHP's typed calls, are read from the 1.13.0 and 1.14.0 sources and the shared
corpora, and were not re-run for this page.

**Replay 1: edit the base request, run the commands on 1.13.0 and on 1.14.0.** "Packs" means a
`feasible` answer.

| Edit | 1.13.0 | 1.14.0 |
| --- | --- | --- |
| add `"configuration": {"seed": 9007199254740991}` | packs | packs |
| `"seed": 9007199254740992` or `9223372036854775809` | packs | `above_maximum` at `/configuration/seed` |
| `"seed": -9007199254740992` | packs | `below_minimum` at `/configuration/seed` |
| `"seed": 7.5`, `"7"` or `true` | packs | `wrong_type`, `must be an integer` |
| `"seed": 7.0` or `null` | packs | packs |
| `items[0].tags`: `5` | Python `TypeError`, PHP refuses, JavaScript packs | `wrong_type`, `must be a list`, `/items/0/tags` |
| `items[0].tags`: `"ab"` | Python packs, PHP and JavaScript fail | `wrong_type`, `must be a list` |
| `items[0].tags`: `{"a": 1}` or `{"0": "x"}` | all three pack | `wrong_type`, `must be a list` |
| `items[0].tags`: `[1]` | all three pack | `wrong_type`, `must be a string`, `/items/0/tags/0` |
| `items[0].tags`: `null` or `[""]` | packs | packs |
| `containers[0].tags`: `["a", 2]` | all three pack | `wrong_type`, `/containers/0/tags/1` |
| `items` written as `{"0": {…the item…}}` | PHP packs, Python and JavaScript refuse | all `wrong_type`, `must be a list` |
| `items[0].quantity`: `null` | Python `TypeError`, others pack | packs |
| `items[0].quantity`: a 5,000-digit integer | Python `ValueError`, PHP and JavaScript `wrong_type` | `above_maximum` at `/items/0/quantity` |
| `items[0].quantity`: `1e999` | `wrong_type` | `wrong_type` |
| add to the item `"metadata": {"n": <5,000-digit integer>}` | Python `ValueError`, PHP and JavaScript pack | packs |
| add `"fixed_placements": [{"item_type": "a", "container_type": "box", "orientation": "LWH", "container_instance": null}]` | `malformed`, `counts from 1` | packs |
| the same entry with `"position": null` instead | `malformed`, `is a point object` | packs |
| the same entry with `"position": {"x": 1152921504606846976}` | PHP `malformed`, Python and JavaScript refuse | `outside_container` in all three |

**Replay 2: the units guard.** Two items of `quantity` 600000 and 400001. On 1.14.0 the refusal is
immediate: `above_maximum`, `must hold at most 1000000 units in all`, at `/items`. On 1.13.0 the
same call starts to expand a million units, so run it under `timeout` and a memory limit.

**Replay 3: the billing ceiling.** Replace the base request with this one.

```json
{"items": [{"id": "cube", "quantity": 3, "weight": "1000",
            "dimensions": {"length": "100", "width": "100", "height": "100"}}],
 "containers": [{"id": "box", "quantity": 3,
                 "inner_dimensions": {"length": "1000", "width": "1000", "height": "1000"}}],
 "configuration": {"solver_profile": "fast", "objective": "shipping_cost", "max_containers": 1,
                   "dimensional_weight_divisor": 1, "dimensional_weight_length_unit": "mm",
                   "dimensional_weight_weight_unit": "lb"}}
```

| Edit | 1.13.0 | 1.14.0 |
| --- | --- | --- |
| none | packs in one box | packs in one box |
| `max_containers`: `2`, or `containers[0].quantity`: `1` | packs | packs |
| `max_containers`: `3`, or remove `max_containers` | packs | `above_maximum` at `/containers` |
| `dimensional_weight_divisor`: `139` and `dimensional_weight_length_unit`: `"in"` | packs | packs |

One box here bills 3,628,738,960,000,000,000 ticks. Two plus the cubes still fit in a signed
64-bit integer and three do not. The answer's second score component is that number, as an
integer, so keep it as one: in JavaScript it is a `BigInt`.

**Replay 4: `validate`.** In Python:

```python
import json
from packvium import pack_from_dict, validate

request = {"units": {"length": "mm"},
           "items": [{"id": "a", "quantity": 1, "tags": ["hazmat"],
                      "dimensions": {"length": "10", "width": "10", "height": "10"}},
                     {"id": "b", "quantity": 1, "tags": ["food"],
                      "dimensions": {"length": "10", "width": "10", "height": "10"}}],
           "containers": [{"id": "box", "quantity": 1,
                           "inner_dimensions": {"length": "100", "width": "100", "height": "100"}}]}
result = pack_from_dict(request)  # packed without a policy


def show(label, call):
    try:
        print(label, call())
    except Exception as error:
        print(label, type(error).__name__)


# 1.13 raises for a null optional field, 1.14 returns [].
show("null configuration:", lambda: validate({**request, "configuration": None}, result))

# 1.13 returns []; 1.14 returns one policy_rule_broken issue.
rule = {"id": "apart", "version": 1, "effective_at": 0, "priority": 0,
        "separate_tags": {"tag": "hazmat", "from_tag": "food"}}
policy = {"as_of": 100, "shipment": {"carrier": "ups"}, "rules": [rule]}
show("policy:", lambda: [(i.code, i.detail) for i in validate({**request, "policy": policy}, result)])

# 1.13 judges the result against an item named 5 and reports issues; 1.14 raises TypeError.
bad = json.loads(json.dumps(request))
bad["items"][0]["id"] = 5
show("item id 5:", lambda: validate(bad, result))
```

**Replay 5: the intelligence layer.** In Python, `CandidateResult("p", "e", {"cost": 3628738960000000000})`
builds in 1.13 and 1.14; `CandidateResult("p", "e", {"cost": "bad"})` builds in 1.13 and raises
`NonFiniteMetricError` in 1.14; `json.dumps(CandidateResult("p", "e", {"cost": 1.0}).metrics)` works in both, as does
`json.dumps(dict(...))`. In PHP,
`try { new \Packvium\Pareto\CandidateResult('fast', 'test', ['cost' => 'bad']); } catch (\InvalidArgumentException $e) {}`
catches in 1.13 and in 1.14. Each of these was run on both versions in Python and PHP, and the
JavaScript counterparts (`new CandidateResult({profile, engine, metrics})`) in JavaScript.

**Replay 6: `lowest_cost`.** Eight 100 mm cubes, one box type at cost 1000 and one at 100.

```json
{"units": {"length": "mm"},
 "configuration": {"solver_profile": "balanced", "objective": "lowest_cost",
                   "effort_budget": {"max_candidates_evaluated": 1000000,
                                     "max_placement_attempts": 1000000,
                                     "max_search_nodes": 1000000}},
 "items": [{"id": "cube", "quantity": 8,
            "dimensions": {"length": "100", "width": "100", "height": "100"}}],
 "containers": [{"id": "dear", "cost_minor": 1000,
                 "inner_dimensions": {"length": "200", "width": "200", "height": "200"}},
                {"id": "cheap", "cost_minor": 100,
                 "inner_dimensions": {"length": "200", "width": "200", "height": "100"}}]}
```

### Moving a seed into the range

Only a seed's residue modulo `2^31` steers the built-in orderings, so passing `seed % 2^31`
gives the orders the old seed drew. Three things the residue does not keep:
- the echoed `algorithm.seed` is the number you sent, so it reads differently;
- a custom ordering strategy is handed the seed itself (Python's `ItemOrderStrategy.order(items, seed)`),
  so it sees the residue where it used to see the large number. Anything it derives from the
  high bits changes, and nothing here can map the old behaviour onto the new;
- an input that only worked by accident, such as `"7"`, `true` or `7.9` in Python, PHP and
  JavaScript, is refused and has to be sent as the integer you meant.

Nothing is rewritten for you: the engine refuses and you choose to migrate. Any integer in the
range with the same residue steers the built-in orderings alike, so a seed already in range needs
nothing. The typed object call is held to the same range, so `Packer.pack` with
`PackingConfig(seed=2**63 + 1)` is refused too. A custom ordering that needs the whole number
is your own object: keep the wide number in it and send an admitted seed. The engine never
hands a strategy a seed past the range; it hands the one you sent.

```python
from packvium import ExtensionRegistry, Packer, PackingConfig

WIDE_SEED = 2**63 + 1


class RotatingOrder:
    """An ordering that reads every bit of its seed."""

    name = "rotating"

    def order(self, items, seed):
        turn = WIDE_SEED % 97 % max(len(items), 1)  # the strategy keeps the wide number itself
        return tuple(items[turn:]) + tuple(items[:turn])


config = PackingConfig.balanced(seed=WIDE_SEED % 2**31, multi_start_orders=4)
packer = Packer(config, ExtensionRegistry(item_order_strategies=(RotatingOrder(),)))
# packer.pack(items, containers) orders as 1.13 did with seed=WIDE_SEED
```

The migration below runs as written.

<!-- executed by packvium-python/tests/test_seed_migration.py -->
```python
SEED_RANGE = 2**53 - 1
SEED_MODULUS = 2**31


def migrate_seed(seed: int) -> int:
    """The seed to send in 1.14: the same one if it is admitted, else its residue."""
    if -SEED_RANGE <= seed <= SEED_RANGE:
        return seed
    return seed % SEED_MODULUS  # Python's % is never negative for a positive modulus


assert migrate_seed(7) == 7 and migrate_seed(-7) == -7
assert migrate_seed(2**63 + 1) == 1
assert migrate_seed(-(2**53)) == 0
assert migrate_seed(2**64 + 1) == 1
```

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
| `RatingRejection` gains `AmountAboveCeiling(i128)`. | Rust | Add the arm, or a wildcard. |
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
