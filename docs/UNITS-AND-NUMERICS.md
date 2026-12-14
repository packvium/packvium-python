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

A weight written as a JSON number past `2^53 - 1` is `invalid_value`. JavaScript has already
rounded such a number before any engine code reads it, so a weight that large must be written
as a string.

Inside the ceiling every engine is exact: Python's `int`, PHP's `int` and `BigInt`, Rust's `i64`
with `i128` products, and in JavaScript a `BigInt` for every weight sum. A JavaScript result
carries a weight's `ticks`, and a `shipping_cost` score position, as a `Number` while it is
exact and as a `BigInt` past `2^53 - 1`. `stringifyExact` and `parseExact` move such a result
through JSON text without rounding it, and `pack` uses them on both backends.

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
