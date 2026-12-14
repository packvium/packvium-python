# Guarantees

This page says what the library promises and what it does not. Read it before you rely on a
result.

## What is guaranteed

These hold for every result that reports `feasible` or `optimal` and passes independent
validation.

### The packing is physically consistent

- No two placed items intersect, clearance included.
- Every placement lies inside the container's usable space.
- Every orientation is one the item allows.
- Every declared hard constraint holds: weight limits, floor-only and non-stackable items,
  top-load limits, the minimum support ratio, compatibility rules and obstacles.
- Every requested item instance appears exactly once, either placed or listed as unpacked
  with a reason code.

### The arithmetic is exact

All geometry is integer, in units of 1/16000 mm for length and 1/8 µg for weight. No
coordinate is ever a binary floating-point number, so no placement decision depends on
rounding.

### The answer is reproducible

For a fixed backend and version, the same input and seed give the same packing and the same
diagnostics, on every supported platform, when the search completes or stops on
`configuration.effort_budget`. Timing fields such as `duration_ms` and `elapsed_ms` are
excluded.

Two limits apply:
- Different backends may return different valid packings. Their known quality differences are
  documented.
- A search stopped by `time_limit_ms` stops wherever the host's speed let it get, so it can
  differ between runs. The result says which limit stopped it.

## What is not guaranteed

### A proven best packing

The `fast`, `balanced` and `quality` profiles are heuristics, and `exact_small` searches
exhaustively only up to its item limit. A returned packing is a good one, and it is the best
one only when the result says so.

Under every built-in objective, a result states `optimality.lower_bound`. A complete result
whose score attains that bound reports `status: optimal` and `code: proven_optimal`. That proves
no packing obeying the request's rules scores better on that objective. It says nothing about a
rule the request cannot express.

Any other result carries the gap to the bound, which is an upper limit on what a longer
search could still gain. Nothing is stated for a request with a made-to-measure container, or
when the gap would pass the portable integer ceiling of `2^53 - 1`. When the geometry makes a
request hard, expect a gap.

### Safety in transit

Nothing here models vibration, shock, acceleration, tipping, strapping or load shifting. A
geometrically valid packing can still be an unsafe shipment.

### That your inputs are right

Dimensions, weights and clearances are taken as given. Round item exteriors outward,
container interiors inward and clearances outward before you build the request.

### Arbitrary shapes

A container is an axis-aligned cuboid, a pallet that allows overhang, a box cut to size, or a
flat or gusseted bag. An item is a cuboid, a convex hull of vertices, or a cuboid that
compresses by a declared ratio. Obstacles are cuboids or unions of them. Concave meshes,
curved surfaces and free-form soft packaging are not modelled. Approximate them with a convex
hull or a bounding cuboid.

### A result before the deadline

With a time limit set, the search may return `time_limit` with a partial packing, or with
nothing placed at all.

## Not modelled at all

- Dynamic physics in transit. Static load is propagated down the stack by contact area, and
  nothing beyond that is computed.
- Route optimisation. Axle loads, the unloading order of a given stop sequence (`stop_index`,
  `access_directions`) and carrier rate tables are modelled, but choosing the route is not.
- Industry pallet standards. A pallet's overhang limit is whatever the request states.

None of these is approximated silently. If you need them, they belong in your own layer above
this library.

## Status of this release

Version `1.13.0` freezes the public API. Field names, status codes, the objective vector and
the numeric policy do not change without a major version. A caret or tilde constraint on `1.0`
is enough, and an exact pin is not required.

The freeze does not cover everything a caller can observe. A minor release may:
- refuse a request an earlier release accepted, when the request breaks a rule that was not
  enforced before, such as a money or size ceiling;
- return a different arrangement with the same or a better score, because which of several
  equally valid packings a solver returns is bounded by the objective vector, not by the
  placement list;
- add a check to `validate`, so a result an older version wrote can fail a newer validator.

[UPGRADING.md](UPGRADING.md) lists every such change, release by release.

The algorithm complexities Packvium states, in these docs and in the source, are design bounds
held by review, not per-release measurements. They are not a wall-clock performance contract:
constants, input shape and the host all move the real number. Use them to choose a solver
profile, not to predict a duration.
