# Units and numerics

## Length

One internal length tick is `1/16000 mm`.

- `1 mm = 16,000 ticks`
- `1 international inch = 25.4 mm = 406,400 ticks`
- common fractional inches through at least `1/128 in` are exact integers

### Accepted inputs

A length may be an integer, a decimal string, a fraction (`3/16`) or a mixed fraction
(`12 3/8`), in `mm`, `cm`, `m`, `in`, `ft` or ticks.

A binary float with a fractional part is rejected on purpose:
- The Python API refuses it with `TypeError`, in `Length` and `Weight` alike. An integral float
  such as `100.0` is exact, and it is what JavaScript sends for `100`, so it is accepted as that
  integer.
- PHP's `Length::parse()` and `Weight::parse()` accept a finite integer-valued float in range
  (1.12). A fractional float still needs a decimal string.

### The written grammar

The grammar is the same in all four engines (1.11). A measure is one of:
- an optional sign, ASCII digits, and an optional fraction part with at least one digit on each
  side of the point and at most 18 after it;
- a fraction `n/d`;
- a mixed fraction `w n/d`.

A unit suffix is matched ignoring ASCII case (`100 MM`, `1 KG`). Nothing else is a measure. `100.`,
`.5`, `0x64`, `1e2`, `1_0` and digits outside ASCII are each refused as `wrong_type`,
`must be a measure`. Until 1.11 each language's own number parser decided these edge cases,
and the engines disagreed.

`pack` reads a fraction exactly up to 4,300 digits on a side, not counting leading zeros (1.15.0).
Python reads those sides in bounded chunks, so the result is independent of the interpreter's
integer-string conversion limit.
A longer one is `wrong_type`, `must be a measure`. Two sides whose lengths differ by more than 40
digits need no such limit: the value is past every maximum or rounds to no tick, in every unit, and
gets that answer. PHP gives `must be a measure` for any text of some 50,000 characters or more that
ends in a unit. The result validators have readers of their own, and Rust's refuses a fraction
past 128-bit arithmetic. Until 1.15.0 Python, Java, .NET and Go capped each side
at `10^64` before dividing and read 5 mm written with 65 digits a side as 1 mm.

## Weight

One weight tick is `1/8 microgram`. That keeps the common metric units, and the international
avoirdupois conversions the package uses, exact.

## Rounding

Conversion supports floor, ceiling and ties-to-even nearest rounding. Before you build domain
objects, round item exterior dimensions outward, container usable dimensions inward, and safety
clearance outward.

## Geometry versus scores

### Feasibility is integer-only

This includes the support ratio. The requested fraction is converted once to parts per
million, `ratio_ppm = floor(ratio x 10^6 + 0.5)`, on the IEEE double the request carries. Each
step is correctly rounded, so every language gets the same integer. On about one in a hundred
seven-decimal halves it differs from rounding the exact decimal: `0.0001245` gives 124.

The check is then `supported_area >= floor(base_area x ratio_ppm / 10^6)`, never a float
division against an epsilon. Every result validator applies this same rule rather than the
exact rational.

`void_fill_reserve_ratio` goes through the same conversion and reserves
`floor(inner_volume x ratio_ppm / 10^6)` cubic ticks, which the validators recompute the same
way. The independent validator rechecks boundaries and intersections using exact integers.

Rust was the exception until 2026-09-02. Its solver and validator both compared
`area / base_area + 1e-12 < ratio` in `f64`. On a real-sized base (a square centimetre is
`2.56 x 10^10` square ticks), an area one square tick short of the requirement sits well inside
that epsilon, so Rust admitted a placement the shared validator refused. Both now go through
`support_area_sufficient`, the rule above. The `f64` ratio survives only as the reported
`support_ratio` on the placement record.

### Ordering keys are exact too

Two volumes that differ by one cubic tick must not collapse onto the same value. Otherwise two
implementations of one algorithm could order the same items differently.

## PHP integer limits

Coordinates remain 64-bit integers. Values that exceed that range are handled with a
decimal-string big-integer implementation rather than approximated:

| Quantity | Why it overflows | How it is handled |
| --- | --- | --- |
| Volume, for output and ordering | A one-metre cube is `4.096 x 10^21` cubic ticks | `BigInt::multiply`/`add`, compared as decimal integers; this includes exact-small's equal-count physical-volume tie-break |
| Objective keys 3 and 4 | `unused_volume_ppm`, per container `floor((V - used) x 10^6 / V)`, scales a volume by 10^6; `stack_height_ppm` is `floor(top x 10^6 / H)` | `BigInt::subtract` / `BigInt::divide` |
| Load shares, `weight x area / total_area` | Eighth-microgram counts times squared ticks | `Arithmetic::mulDiv`, exact and overflow-free |
| Serialized decimals | Ticks beyond `2^53` do not survive a `double` | long division on digits, rounded ties-to-even |

Python and the Rust core get the same results from native arbitrary-precision integers and
`i128`, subject to the rendering rule below.

The JavaScript fallback also distributes load in `BigInt`. Every
`weight * contact_area / total_area` floor and the accumulated remainder are exact, even when
the intermediate product exceeds `Number` precision. The final tick count is converted back to a
number only at the JSON boundary.

## The bound path's declared ceiling

The engines compute lower bounds on the objective during search. Their arithmetic is
integer-only, and the limit at which they refuse is **declared rather than inherited from the
language**. Every sum in that path must stay below `10^30`, and exceeding it is a structured
refusal in all four engines rather than a number.

The reason is the same one this document gives for coordinates, taken one step further.
Python's integers are unbounded, PHP's silently become doubles on overflow, JavaScript's
`Number` stops being exact past `2^53`, and Rust's `i128` wraps. Four engines refusing at four
native limits would disagree about which requests can be answered at all: a caller would get a
number from one engine and a refusal from another for the same input.

So each engine carries the guarded sums in a representation that holds `10^30` exactly:
Python's `int`, PHP's `BigInt` decimal strings, JavaScript's `BigInt` and Rust's `i128`.

### Areas in the search (1.9.0)

Areas follow the same rule in the search itself. Two lengths below `PHP_INT_MAX` ticks can
multiply past a native `int`: a 10 mm wide item longer than about 3,600 km already does. Python
and Rust hold that product exactly.

PHP forms every such product through `Packvium\Support\ExactInteger` and `ExactGeometry`. That
covers base and contact areas, their sums and the load they share, the centre-of-gravity hull,
lattice slot counts, and the candidate score's room-left term. Each is the native `int` while it
fits and an exact decimal string past it, so an ordinary request pays one `is_int` check.

The public `Dimensions::baseAreaTicks()` and `AxisAlignedBox::overlapAreaXY()` keep their `int`
contract. `support_ratio` and `volume_utilization` are Python's correctly rounded `int / int`,
not a quotient of two doubles.

### The admission ceiling (1.9.0)

Before any model is built, every engine refuses a JSON request with:
- a length past `2^53 - 1` ticks (about 563,000 km), or
- a box enclosing more than `10^30` cubic ticks (about 244 million cubic metres). A box here is
  an item, a container's inner or outer dimensions, an obstacle or a made-to-measure step.

Both are `invalid_request` with reason `above_maximum` at the offending pointer
([ERRORS.md](ERRORS.md)). The first limit is the largest tick count JavaScript's `Number` holds
exactly. The second is the bound path's own ceiling, which keeps `volume x 10^6` inside Rust's
`i128`.

Until 1.9.0 each engine failed past its own native limit:
- Rust and PHP refused a length past `2^63 - 1` ticks, with different errors.
- Python and JavaScript answered.
- Python died with `decimal.InvalidOperation` at `10^20` mm.
- Rust overflowed `i128` on a container past about `1.7 x 10^32` cubic ticks.

A whole JSON number past `2^53 - 1` is refused the same way however a parser stored it, and a
value past a native integer is read exactly to tell which way it is out of range.

### Weights (1.9.0)

A weight is at most `2^63 - 1` ticks (about 1.15 million tonnes). So is every item's weight
times its quantity plus the heaviest container tare, so no container's payload or gross weight
can pass a signed 64-bit integer, which is how Rust and PHP add them. Past either limit, the
request is `invalid_request` / `above_maximum`, at the weight or at `/items`.

A made-to-measure container counts at its largest box: `tare_weight` plus
`tare_per_square_metre` over that box's inner surface (3). The billed weight below
reads the same tare. No shipment comes near it: a box of one cubic metre reaches the ceiling with
about 190,000 tonnes of board per square metre. Until 1.15.0 the sum read only the declared
`tare_weight`, and past the ceiling Python and JavaScript answered while the other five stopped,
each in its own words.

A weight written as a JSON number past `2^53 - 1` is `invalid_value`. JavaScript has already
rounded such a number before any engine code reads it, so a weight that large must be written
as a string.

Inside the ceiling every engine is exact: Python's `int`, PHP's `int` and `BigInt`, Rust's `i64`
with `i128` products, and in JavaScript a `BigInt` for every weight sum. A JavaScript result
carries a weight's `ticks`, and a `shipping_cost` score position, as a `Number` while it is
exact and as a `BigInt` past `2^53 - 1`. `stringifyExact` and `parseExact` move such a result
through JSON text without rounding it, and `pack` uses them on both backends.

### Request integers and the seed (D-5, 1.14.0)

Every integer a request writes as a JSON number, from a quantity to `configuration.seed`, is
read by one rule in all seven languages:
- it is an exact integer within plus or minus `2^53 - 1`;
- an integral float is the integer it equals, so `7.0` is 7;
- a whole number past the range is `above_maximum` or `below_minimum`;
- a fraction, a string or a boolean is `wrong_type`.

Each field has its own floor, 1 for most counts and limits. The seed's floor is `-(2^53 - 1)`,
because a negative seed is a seed. The ceiling stays in code, as every other integer
ceiling does, so the request schema still types the seed as a bare integer. Before 1.14.0 the seed
was the one configuration integer outside this rule, and each engine read it its own way; the
1.14.0 release notes list how.

#### What a seed outside the range becomes

Only a seed's residue modulo `2^31` steers the built-in orderings, in all seven languages, for a
seed of either sign. `seed % 2^31` is the non-negative residue in Python, and any in-range integer
with the same residue steers them alike. So a caller who sent a seed past the range gets the
orders it drew by sending its residue. Checked on one order-sensitive request stopped by counted
work: the chosen start, `candidates_evaluated`, `placements_attempted` and every placement agree
for a seed and its residue in Python, PHP, the JavaScript fallback, Rust, Java, .NET and Go.

The residue does not keep:
- the echoed `algorithm.seed`, which is the number sent;
- what a custom ordering strategy sees: Python hands `order(items, seed)` the seed itself, so a
  strategy that reads more than the residue sees different input;
- the ways 1.13 read an input outside the schema, such as `"7"`, `true` or `7.9`: they are now
  `wrong_type`.

Nothing rewrites a seed for the caller. `docs/UPGRADING.md` has the migration as a short program
that the Python suite runs.

### Integer literals of any length (1.14.0)

The rule above holds whatever the length of the literal in a request's JSON text. A megabyte of
digits at `items/0/quantity` is `above_maximum`, or `below_minimum` with a minus sign, in all
seven languages. Each field's own rule applies as for any whole number past the range, so a
negative side is still `negative_measure`.

No engine converts such a literal in full. Each reader stops at its own length, and every
integer past either length is past every bound a request has, so the answer does not change:

| Engine | Read exactly up to | Read past that as | Why that length |
| --- | --- | --- | --- |
| Python, Java, .NET, Go | 4,300 digits | plus or minus `10^4300` | Python's own limit for `int()` |
| PHP, Rust, JavaScript | 308 digits | plus or minus `10^308` | the longest a double holds |

The rule covers each engine's text entry point:
- `python -m packvium`;
- PHP's `RequestJson::decode`;
- Rust's `pack_json` and `rebalance_json`, and so the Node addon and the WebAssembly build;
- JavaScript's `packJson`;
- the Java, .NET and Go JSON readers.

A literal with a fraction or an exponent is not an integer literal. Past the largest finite
double, such as `1e999`, it is an infinity, as Python's `float()` reads it, and is refused by
the rule its field breaks: `wrong_type` where an integer is expected, `above_maximum` (or
`below_minimum`) for a ratio, and the pointer-less `invalid_value` where no rule names it. Inside
a `metadata` object it is never read, so the request packs. Rust's JSON reader holds no
infinity, so its text entry points rewrite such a literal as a fraction past every ratio's
ceiling before parsing, and refuse it as `invalid_value` if no rule did. Until 1.14.0 Rust and
Go refused it as JSON they could not parse. A request that is already a decoded object keeps
its reading. After `JSON.parse` or `json_decode(..., true)`,
a megabyte of digits is an infinity, the value `1e999` has, and an infinity is `wrong_type`
wherever an integer is expected. The conformance suite sends a megabyte-long quantity as text
through each engine's command line and requires the sign's answer within 10 seconds; before
1.14.0, Java took 29 s for it.

### Units in all (1.14.0)

The items' quantities sum to at most 1,000,000 units. Every engine solves one instance per unit
and lists each unpacked one, so a request past that would be expanded before anything could
refuse it; at 2^52 units Rust aborted the process on the allocation. Past the ceiling the request
is `invalid_request` / `above_maximum` at `/items`, checked after the weight and money totals and
before any solve, on the JSON path and on a request built from objects. The sum stops at the first
quantity that passes the ceiling, so no running total can wrap a 64-bit integer.

The scan reads each item row once and keeps one running total: O(i) time for i item rows and
O(1) extra space, with no unit ever expanded to decide it. It is the same whether the units are
one line or many: 999,999 and 1,000,000 are admitted as one line and across two or three lines,
and 1,000,001 is refused in every split. The refusal is `above_maximum` at `/items` after the
total weight and the money total, and before the billed weight, which is `/containers`.

What 1.13.0 supported and what it merely admitted. Every engine admitted any total, since
nothing summed the quantities (Python's v1.13.0 admitted 600,000 + 400,001 units). What anyone
could rely on is what was measured: a total of 1,000,000 units answered in every engine, as
below. Past that, 1.13.0 gave no answer that was measured, and none that was promised: Rust
aborted on the allocation at 2^52 units, and PHP stops at about 100,000 units under its default
memory limit. So a request above a million units was admitted, and may have been answered on a
large enough host, but it was not a supported size. Such a request is now refused at once, with
no memory spent on it, instead of after minutes of work or an abort.

If your order is above the ceiling, the safe options are:
- stay on 1.13.0 for that order, with the memory and time of one instance per unit, at your own
  risk, since 1.13.0 does not bound them;
- send separate requests only for parts that do not share anything: a split gives each request
  its own container stock, `max_containers`, objective and stacking or routing context, so
  splitting a coupled shipment is not equivalent to packing it as one, and its totals must be
  added up by the caller;
- pack in two stages when the order is built from repeated cases: a request that packs the
  items into master cartons, then a request that packs the cartons as the items. That is a
  different problem with its own answer, not the same one divided.

A caller whose single, coupled order really is above a million units has no equivalent in 1.14.0;
that order is what the ceiling gives up, and it is owner-decided (2026-12-16).

A million units is an answer every engine gives, measured on 2026-12-16 with one cube type, on a
loaded 16 GB laptop. With every unit left unpacked: Python 55 s at 1.0 GB, Rust 6.7 s at 1.5 GB,
PHP 28 s at 1.7 GB. With every unit packed into ten containers: Python 74 s at 1.5 GB, Rust 21 s
at 2.0 GB, PHP 37 s at 2.0 GB. PHP needs a `memory_limit` to match: at its default 128 MB it
answers 50,000 units and stops with a fatal error at 100,000.

### Billed weight in all (1.14.0)

Under `shipping_cost` or `lowest_landed_cost` with a `dimensional_weight_divisor`, the weight the
answer can bill stays within `2^63 - 1` ticks, the same ceiling as any weight. The bound reads
only the request, so whether a request is refused never depends on which packing an engine
finds:
- a container bills at most its billable box's dimensional weight plus its tare, or its tare plus
  what it carries, so the items' weight is added once;
- the billable box is, per axis, the larger of the declared outer size and the inner size, a
  pallet's footprint widened by twice its overhang limit;
- at most as many containers open as there are units, and at most `max_containers` when the
  request sets one (a null limit is no limit), the dearest types first, each up to its
  `quantity`. The limit only caps how many boxes are charged: the stock of each type, the
  dearest-first order, the full item weight, the tare, the outer size and the overhang are
  unchanged. Three 1,000 mm boxes at a divisor of 1 in millimetres and pounds are
  refused together and admitted with `max_containers` of 1 or 2, since only that many can open.

Past the ceiling the request is `invalid_request` / `above_maximum` at `/containers`, after units
in all and before any solve, on the JSON path and on a request built from objects. The owner
chose a declared ceiling with a typed refusal on 2026-12-14, since no shipment reaches it and
three languages cannot hold a sum past it.

The ceiling is far from any real shipment. A 40 ft high-cube container (12,032 x 2,352 x 2,698 mm)
bills about 1.2 x 10^14 ticks at divisor 139 in inches and pounds, so it takes about 75,800 of
them to reach it. In the repository's own fixtures, examples and benchmarks, the 16 requests that
bill are refused by none, and the largest bound among them is about 4.4 x 10^13 ticks. A request
reaches the ceiling only with a divisor far below any carrier's, as the conformance cases do with
a divisor of 1 in millimetres and pounds.

Before 1.14.0 the engines disagreed past it. Python and JavaScript answered exactly, PHP and Rust
held the score's billed weight at `2^63 - 1` and answered anyway, and Java, .NET and Go stopped
with an untyped overflow. Each engine computes the bound exactly: Python's `int`, PHP's `BigInt`,
JavaScript's `BigInt`, Java, .NET and Go's big integers, and in Rust a 256-bit product, because a
billable box's volume times a weight unit can pass `u128`.

### The result ceiling

The intermediate ceiling is deliberately not the result ceiling. The five bound keys can cross
JSON and are returned as JavaScript `Number` values, so every engine also refuses a final key
above **`2^53 - 1` (`9,007,199,254,740,991`)**. This is the largest integer all four bindings can
return without changing its value.

In particular, an unlimited inventory does not make an expensive container count as one during
validation. The selected opening costs are summed exactly, checked against `10^30`, then checked
against the portable result ceiling before PHP or JavaScript converts them to a native integer.

The value `10^30` comes from the widest intermediate the formulas form, a summed volume times
`10^6`. That puts the largest product at `10^36`, about 170-fold inside an `i128`. It never
binds on a real request: `10^30` cubic ticks is 244 million cubic metres.

## Decimal rendering

`value` fields (for example `Length.decimal()`, `Weight.decimal()` and PHP's
`RationalParser::decimalString()`) render an exact `ticks / divisor` rational to a fixed number
of digits, 8 by default.

All four engines round the truncated remainder **ties-to-even**, matching Python's
`Decimal.quantize` under its default context. The last kept digit rounds up when the discarded
remainder is more than half the divisor, stays put when it is less, and on an exact half rounds
to whichever choice makes that digit even.

This was a one-way decision. PHP, Rust and the JavaScript fallback used to render differently:
PHP and Rust truncated the remainder outright, and the JavaScript fallback used a plain `Number`
float division with no fixed precision at all. All three now perform the same digit-by-digit
long division as Python's `Fraction`/`Decimal` path and apply the same ties-to-even rule. A caller
comparing rendered `value` strings across engines will therefore always agree, as will the
underlying `ticks` integers and the independent validator's geometry checks.
