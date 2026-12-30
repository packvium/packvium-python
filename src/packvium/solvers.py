from __future__ import annotations

from bisect import bisect_right
from dataclasses import replace
import heapq
from itertools import accumulate, islice

from ._compat import dataclass
from time import monotonic_ns
from typing import Callable, Iterable, Protocol, Sequence, cast

from .axle_load import axle_admits_alone, axle_balanced_origins
from .bounds import GEOMETRIC_TIE_BREAKS, OBJECTIVE_ORDERS
from .config import PackingConfig
from .effort import EffortBudget
# `_grams` rather than a local ceil-div: the round-up from ticks to whole grams is the
# published billing rule, and a second copy of it could drift a bracket.
from .extensions import UNPRICEABLE_MINOR, _grams, unpriceable_container
from .constraints import (AxleLoadConstraint, CompatibilityConstraint, ConstraintContext, ConstraintResult,
                          ContainerEligibilityConstraint, FloorConstraint, LoadUnit, PlacementConstraint,
                          RIDES_THE_WHOLE_ROUTE, RouteOrderConstraint,
                          StopAccessibilityConstraint, SupportConstraint,
                          TagCountConstraint, TopLoadConstraint, active_constraints, direct_support_view,
                          is_position_independent, load_units, top_loads, usable_volume)
from . import block_beam, hull, made_to_measure
from .geometry import (AxisAlignedBox, Dimensions, Point, Rotation, ShapeType,
                       dimensional_weight)
from .flat_bag import as_dimensions, fits_alone
from .pallet_overhang import centring_offset, deck_alone, floor_support_ratio
from .pallet_overhang import billed_dimensions as pallet_billed
from .lattice_summary import LatticeSummary
from .models import (Container, ItemInstance, PackedContainer, Placement, UnpackedItem,
                     carries_itself, hull_collision_is_exact, is_stack_sensitive)
from .nesting import (column_layer_z, column_layers, is_valid_nesting, item_occupied_volume,
                      occupied_volume, used_volume as nesting_used_volume, used_volume_delta)
from .result import SolverMetrics, StartRecord
from .spatial_index import SpatialIndex
from . import trace
from .units import Length, Weight

# A multi-start never gets less than this, otherwise a long start list would hand out
# slices too small for any solver to place a single item.
MINIMUM_SLICE_NS = 1_000_000


class TimeLimitReached(RuntimeError): pass


@dataclass(slots=True)
class SearchStats:
    candidates_evaluated: int = 0
    placements_attempted: int = 0
    candidate_points_considered: int = 0
    collision_checks: int = 0
    support_checks: int = 0
    space_partitions: int = 0
    search_nodes_expanded: int = 0
    # Times the exact hull test overruled an axis-aligned collision. Deliberately
    # absent from `to_metrics`: `algorithm.metrics` is serialised into every result, so a new
    # key there changes the bytes of every existing golden and has to land in all four engines
    # at once. This one stays internal, where tests can prove the refinement actually fired
    # rather than infer it from a placement that might have succeeded anyway.
    hull_refinements: int = 0

    def to_metrics(self) -> SolverMetrics:
        return SolverMetrics(
            candidate_points_considered=self.candidate_points_considered,
            orientations_considered=self.placements_attempted,
            feasible_candidates=self.candidates_evaluated,
            collision_checks=self.collision_checks,
            support_checks=self.support_checks,
            space_partitions=self.space_partitions,
            search_nodes_expanded=self.search_nodes_expanded,
        )


class Deadline:
    """Monotonic budget that can hand bounded sub-budgets to individual multi-starts.

    An attached `EffortBudget` is read against a live `SearchStats`, so `expired`/
    `check()` trip on whichever bound -- time or counted work -- is hit first. Every
    existing call site already polls `expired`/`check()`, so attaching an effort
    budget (via `with_effort`) needs no changes anywhere else; leaving it unattached
    (the default) reproduces the exact prior time-only behaviour.

    A spent budget answers `True` to a poll, and that poll is a search refusing further work:
    the deadline records it (`effort_stopped`), so the effort flag says the budget stopped the
    search, not that a counter equals its limit afterwards. A search that used exactly
    its budget and finished was not stopped. Code asking afterwards whether a search was cut
    reads `stopped`, which records nothing.
    """

    __slots__ = ("started", "limit_ns", "_clock", "_effort_budget", "_stats", "effort_stopped")

    def __init__(
        self,
        limit_ms: int,
        limit_ns: int | None = None,
        *,
        clock: Callable[[], int] = monotonic_ns,
        effort_budget: EffortBudget | None = None,
        stats: "SearchStats | None" = None,
    ):
        self._clock = clock
        self.started = clock()
        self.limit_ns = limit_ms * 1_000_000 if limit_ns is None else limit_ns
        self._effort_budget = effort_budget
        self._stats = stats
        # Per-solve state: set once a poll found the effort budget spent and the search
        # stopped there.
        self.effort_stopped = False

    @property
    def elapsed_ms(self) -> int: return int((self._clock() - self.started) / 1_000_000)
    @property
    def remaining_ns(self) -> int: return self.limit_ns - (self._clock() - self.started)
    @property
    def effort_exceeded(self) -> bool:
        """Whether the budget is spent; a query that records nothing."""
        return self._effort_budget is not None and self._stats is not None and self._effort_budget.exceeded(self._stats)

    def effort_stops(self) -> bool:
        """Whether the effort budget stops the search at this poll, recording that it did.

        Only a caller about to do more work asks: asking is refusing it."""
        if not self.effort_exceeded:
            return False
        self.effort_stopped = True
        return True

    @property
    def stopped(self) -> bool:
        """Whether the search was cut, by the effort budget at a poll or by the clock; records nothing."""
        return self.effort_stopped or self.remaining_ns <= 0
    @property
    def expired(self) -> bool:
        # `effort_stops()` inlined: this is polled per lattice group and per item.
        budget = self._effort_budget
        if budget is not None and self._stats is not None and budget.exceeded(self._stats):
            self.effort_stopped = True
            return True
        return self.limit_ns - (self._clock() - self.started) <= 0

    def slice(self, parts: int) -> "Deadline":
        return self.share(1, parts)

    def share(self, weight: int, total: int) -> "Deadline":
        """`weight / total` of what is left, never below the minimum slice; all of it when
        this is the last share."""
        remaining = self.remaining_ns
        if total <= weight:
            return Deadline(0, limit_ns=remaining, clock=self._clock, effort_budget=self._effort_budget, stats=self._stats)
        return Deadline(
            0,
            limit_ns=max(remaining * weight // total, min(remaining, MINIMUM_SLICE_NS)),
            clock=self._clock,
            effort_budget=self._effort_budget,
            stats=self._stats,
        )

    def _search_node_ceiling(self, stats: "SearchStats") -> int | None:
        """The `stats.search_nodes_expanded` at which the attached budget stops a search
        counting nodes on `stats`, or `None` when counting there can never trip it --
        no budget, no node bound, or a budget that reads another `SearchStats`."""
        budget = self._effort_budget
        if budget is None or budget.max_search_nodes is None or self._stats is not stats:
            return None
        return budget.max_search_nodes

    def placement_ceilings(self, stats: "SearchStats") -> tuple[int | None, int | None]:
        """The `placements_attempted` and `candidates_evaluated` values of `stats` at which the
        budget stops a search, `None` for a counter no limit reads. A scan compares a counter
        with its ceiling before each step, so the counter never passes its limit. O(1)."""
        budget = self._effort_budget
        if budget is None or self._stats is not stats:
            return None, None
        return budget.max_placement_attempts, budget.max_candidates_evaluated

    def effort_room(self, stats: "SearchStats", candidates: int, placements: int, nodes: int) -> bool:
        """Whether the budget leaves room for `candidates`, `placements` and `nodes` more counted
        steps on `stats`, so a solver that counts a run of steps at once never passes a limit;
        a query that records nothing. O(1)."""
        budget = self._effort_budget
        if budget is None or self._stats is not stats:
            return True
        return ((budget.max_candidates_evaluated is None
                 or stats.candidates_evaluated + candidates <= budget.max_candidates_evaluated)
                and (budget.max_placement_attempts is None
                     or stats.placements_attempted + placements <= budget.max_placement_attempts)
                and (budget.max_search_nodes is None
                     or stats.search_nodes_expanded + nodes <= budget.max_search_nodes))

    def with_effort(self, effort_budget: "EffortBudget | None", stats: "SearchStats") -> "Deadline":
        """Bind an effort budget to this start's own stats, keeping the same time bound."""
        return Deadline(0, limit_ns=self.remaining_ns, clock=self._clock, effort_budget=effort_budget, stats=stats)

    def check(self) -> None:
        # Polled once per candidate point; the same test as `expired`, without the three
        # chained property calls that made it measurable there.
        budget = self._effort_budget
        if budget is not None and self._stats is not None and budget.exceeded(self._stats):
            self.effort_stopped = True
            raise TimeLimitReached("packing time limit reached")
        if self.limit_ns - (self._clock() - self.started) <= 0:
            raise TimeLimitReached("packing time limit reached")

    @property
    def uses_real_clock(self) -> bool:
        """True only for the unmodified system monotonic clock.

        An injected test/simulation clock (a closure or bound object) has no
        meaning outside the process that owns it, so the concurrent portfolio
        path (`SolverOrchestrator`) only ever hands work to a worker
        process when this is true -- otherwise it falls back to the fully
        sequential path, which is the only one an injected clock can drive.
        """
        return self._clock is monotonic_ns

    @classmethod
    def until(cls, absolute_ns: int) -> "Deadline":
        """Rebuild a deadline bound to a shared absolute monotonic instant.

        `CLOCK_MONOTONIC` (what `time.monotonic_ns` reads) is machine-wide, not
        per-process, so an absolute instant computed in the parent before
        spawning a worker is a valid, directly comparable deadline in the child
        using its own fresh `monotonic_ns()` call -- no clock object needs to
        cross the process boundary. Only ever called with `uses_real_clock`
        deadlines; see that property.
        """
        return cls(0, limit_ns=absolute_ns - monotonic_ns())


@dataclass(frozen=True, slots=True)
class Candidate:
    point: Point
    position: Point
    rotation: Rotation
    dimensions: Dimensions
    envelope_dimensions: Dimensions
    score: tuple[int, ...]


def _extent(box: AxisAlignedBox) -> tuple[int, int, int, int, int, int]:
    return (box.origin.x, box.origin.y, box.origin.z, box.x2, box.y2, box.z2)


def _solids_collide(left: "hull.HullShape | None", left_origin: tuple[int, int, int],
                    left_extent: tuple[int, int, int],
                    right: "hull.HullShape | None", right_origin: tuple[int, int, int],
                    right_extent: tuple[int, int, int]) -> bool:
    """Exact overlap between two solids of which at least one is a hull.

    Reached only after the axis-aligned test has already said their envelopes overlap, so the
    cost is paid on the small set of pairs where a box answer would have been wrong.
    """
    return hull.collide(
        left if left is not None else hull.HullShape.box(*left_extent), left_origin,
        right if right is not None else hull.HullShape.box(*right_extent), right_origin,
    )


class ContainerState:
    """Placed boxes plus the candidate points they expose.

    Points are corner points of every solid in the container together with their
    projections onto the surfaces below, behind and to the left of them. Points are
    only ever discarded when they fall outside the container or inside a solid --
    a free point is never pruned for being "dominated", because a lower-left point
    can be blocked while the point it would dominate is perfectly usable.
    """

    __slots__ = ("container", "sequence", "placements", "points", "ordered_points", "payload_ticks", "used_volume_ticks",
                 "stack_sensitive", "route_sensitive", "compression_sensitive", "max_x", "max_y", "max_z", "occupied", "bounds", "index", "hull_shapes",
                 "lattice_summary", "lattice_items", "_placed")

    def __init__(self, container: Container, sequence: int):
        self.container = container
        self.sequence = sequence
        self.placements: list[Placement] = []
        self._placed: tuple[Placement, ...] | None = None
        self.payload_ticks = 0
        self.used_volume_ticks = 0
        self.stack_sensitive = False
        self.route_sensitive = False
        self.compression_sensitive = False
        # Largest envelope x2, y2 and z2 so far: a flat bag's running extents.
        self.max_x = self.max_y = self.max_z = 0
        # Set instead of appending to `placements` when GridSolver's quantity-
        # compression fast path applies -- see `lattice_summary.py`.
        self.lattice_summary: "LatticeSummary | None" = None
        self.lattice_items: tuple[ItemInstance, ...] = ()
        self.occupied: list[AxisAlignedBox] = [box for obstacle in container.obstacles for box in obstacle.boxes]
        # Plain integer extents of everything solid. The candidate scan tests these
        # millions of times, and recomputing box properties there dominated the search.
        self.bounds: list[tuple[int, int, int, int, int, int]] = [_extent(b) for b in self.occupied]
        # Parallel to `bounds`: the rotated hull of that solid, or `None` where the solid is
        # an ordinary box. Obstacles are always boxes, so every entry starts `None` and the
        # cuboid-only request never allocates anything beyond this list.
        self.hull_shapes: list["hull.HullShape | None"] = [None] * len(self.occupied)
        dims = container.inner_dimensions
        self.index = SpatialIndex(dims.length.ticks, dims.width.ticks, dims.height.ticks)
        for position, bound in enumerate(self.bounds):
            self.index.add(position, bound)
        self.points: dict[tuple[int, int, int], Point] = {}
        self.ordered_points: list[Point] = []
        self._absorb([Point(0, 0, 0)])
        for box in list(self.occupied):
            self._absorb(self._exposed_points(box))
        # Fixed items enter as real placements, so payload, support, top load and every
        # other rule that reads `placements` holds for them with no rule of its own.
        for placement in container.preloaded:
            self.add(placement)

    def copy(self) -> "ContainerState":
        other = ContainerState.__new__(ContainerState)
        other.container = self.container
        other.sequence = self.sequence
        other.placements = list(self.placements)
        # The same placements, so the same tuple: a copy that adds nothing keeps serving
        # the constraint caches keyed on it.
        other._placed = self._placed
        other.points = dict(self.points)
        other.ordered_points = list(self.ordered_points)
        other.payload_ticks = self.payload_ticks
        other.used_volume_ticks = self.used_volume_ticks
        other.stack_sensitive = self.stack_sensitive
        other.route_sensitive = self.route_sensitive
        other.compression_sensitive = self.compression_sensitive
        other.max_x, other.max_y, other.max_z = self.max_x, self.max_y, self.max_z
        other.occupied = list(self.occupied)
        other.bounds = list(self.bounds)
        other.hull_shapes = list(self.hull_shapes)
        other.index = self.index.copy()
        other.lattice_summary = self.lattice_summary
        other.lattice_items = self.lattice_items
        return other

    @property
    def frozen_placements(self) -> tuple[Placement, ...]:
        """`placements` as a tuple that keeps its identity until the next placement.

        The support and corridor caches in `constraints.py` key on the identity of the
        placement tuple they are handed. A fresh `tuple()` per candidate search made every
        search a miss, and the maximal-space solver searches once per free space.
        """
        if self._placed is None:
            self._placed = tuple(self.placements)
        return self._placed

    @property
    def placement_count(self) -> int:
        return self.lattice_summary.count if self.lattice_summary is not None else len(self.placements)

    def add_lattice(self, summary: "LatticeSummary", items: tuple[ItemInstance, ...]) -> None:
        """Record an entire `GridSolver` regular-lattice run in O(1) beyond the
        rotation search already paid for by `summary` -- no per-item `Placement` is
        built. `items` is the placed-instance slice, kept only so this container's
        specific instances remain accounted for (`expand_placements`, unplaced-item
        bookkeeping); it is a reference slice of what the caller already holds, not a
        new allocation per item."""
        self.lattice_summary = summary
        self.lattice_items = items
        self.payload_ticks += summary.total_weight_ticks
        self.used_volume_ticks += summary.used_volume_ticks
        self.stack_sensitive = self.stack_sensitive or any(
            is_stack_sensitive(item.item) for item in items
        )
        self.route_sensitive = self.route_sensitive or any(item.item.stop_index is not None for item in items)
        if summary.max_z_ticks > self.max_z: self.max_z = summary.max_z_ticks

    def add(self, placement: Placement) -> None:
        box = placement.envelope_box
        compression_sensitive = (
            self.compression_sensitive
            or placement.instance.item.shape_type is ShapeType.COMPRESSIBLE
        )
        if compression_sensitive:
            self.used_volume_ticks = _used_volume_with_current_loads((*self.placements, placement))
        else:
            self.used_volume_ticks += used_volume_delta(self.placements, placement)
        self.placements.append(placement)
        self._placed = None
        self.payload_ticks += placement.instance.weight.ticks
        item = placement.instance.item
        self.stack_sensitive = self.stack_sensitive or is_stack_sensitive(item)
        self.route_sensitive = self.route_sensitive or item.stop_index is not None
        self.compression_sensitive = compression_sensitive
        self.occupied.append(box)
        bound = _extent(box)
        self._extend_extent(bound[3], bound[4], bound[5])
        self.index.add(len(self.bounds), bound)
        self.bounds.append(bound)
        shape = placement.hull_shape
        self.hull_shapes.append(shape)
        # Retiring a point because it falls inside a solid's box assumes the box *is* the
        # solid. For a hull it is not: a placement origin is a corner of a bounding box, and
        # a hull leaves most of that box -- including, for a wedge, the origin itself --
        # available to the next item. Keeping those points alive is what lets the exact
        # collision test below actually decide something; pruning them first would mean the
        # engine could describe an interlocking pack it could never propose.
        if shape is None:
            x1, y1, z1, x2, y2, z2 = bound
            new_ordered = []
            points = self.points
            for point in self.ordered_points:
                px, py, pz = point.x, point.y, point.z
                if x1 <= px < x2 and y1 <= py < y2 and z1 <= pz < z2:
                    del points[(px, py, pz)]
                else:
                    new_ordered.append(point)
            self.ordered_points = new_ordered
        self._absorb(self._exposed_points(box))

    def add_direct(self, placement: Placement) -> None:
        """Record a placement when a solver will never query extreme points.

        GridSolver constructs a proven non-overlapping lattice directly. Updating the
        general solver's occupied-box and projected-point indexes for that path turned
        an otherwise linear placement loop into quadratic work.

        Only the lattice and the block loader place directly, and both admit rigid boxes
        alone (`_lattice_profile` keys on the shape), so no direct placement is ever
        compressed by the load above it and its volume is its own.
        """
        box = placement.envelope_box
        self.used_volume_ticks += used_volume_delta(self.placements, placement)
        self.placements.append(placement)
        self._placed = None
        self.payload_ticks += placement.instance.weight.ticks
        item = placement.instance.item
        self.stack_sensitive = self.stack_sensitive or is_stack_sensitive(item)
        self.route_sensitive = self.route_sensitive or item.stop_index is not None
        self._extend_extent(box.x2, box.y2, box.z2)

    def _extend_extent(self, x2: int, y2: int, z2: int) -> None:
        if x2 > self.max_x: self.max_x = x2
        if y2 > self.max_y: self.max_y = y2
        if z2 > self.max_z: self.max_z = z2

    def _absorb(self, points: Iterable[Point]) -> None:
        dims = self.container.inner_dimensions
        length, width, height = dims.length.ticks, dims.width.ticks, dims.height.ticks
        # A solid containing a point is registered in that point's cell, so only that
        # bucket has to be checked rather than every bound in the container.
        index, bounds = self.index, self.bounds
        cell_x, cell_y, cell_z, cells = index.cell_x, index.cell_y, index.cell_z, index.cells
        for point in points:
            x, y, z = point.x, point.y, point.z
            if x >= length or y >= width or z >= height: continue
            key = (x, y, z)
            if key in self.points: continue
            bucket = cells.get((x // cell_x, y // cell_y, z // cell_z), ())
            inside = False
            for position in bucket:
                bx1, by1, bz1, bx2, by2, bz2 = bounds[position]
                if bx1 <= x < bx2 and by1 <= y < by2 and bz1 <= z < bz2:
                    inside = True
                    break
            if inside: continue
            self.points[key] = point
            low, high = 0, len(self.ordered_points)
            while low < high:
                middle = (low + high) // 2
                current = self.ordered_points[middle]
                if current.z < z or (current.z == z and (current.y < y or (current.y == y and current.x <= x))): low = middle + 1
                else: high = middle
            self.ordered_points.insert(low, point)

    def _exposed_points(self, box: AxisAlignedBox) -> list[Point]:
        origin = box.origin
        corners = [
            Point(box.x2, origin.y, origin.z), Point(origin.x, box.y2, origin.z), Point(origin.x, origin.y, box.z2),
            Point(box.x2, box.y2, origin.z), Point(box.x2, origin.y, box.z2), Point(origin.x, box.y2, box.z2),
        ]
        projections = [
            Point(box.x2, origin.y, self._surface_z(box.x2, origin.y, origin.z)),
            Point(box.x2, self._surface_y(box.x2, origin.z, origin.y), origin.z),
            Point(origin.x, box.y2, self._surface_z(origin.x, box.y2, origin.z)),
            Point(self._surface_x(box.y2, origin.z, origin.x), box.y2, origin.z),
            Point(origin.x, self._surface_y(origin.x, box.z2, origin.y), box.z2),
            Point(self._surface_x(origin.y, box.z2, origin.x), origin.y, box.z2),
        ]
        return [*corners, *projections]

    # Each projection is the highest face at or below a ceiling among the solids whose
    # footprint covers the point on the other two axes. Such a solid ends inside the
    # ceiling, so it is registered in one of the cells of the ray below it: walking that
    # ray visits every solid that can contribute, and a maximum is indifferent to seeing
    # one twice.
    def _surface_z(self, x: int, y: int, ceiling: int) -> int:
        index, bounds = self.index, self.bounds
        ix, iy, cells = x // index.cell_x, y // index.cell_y, index.cells
        best = 0
        for iz in range(-(-ceiling // index.cell_z)):
            for position in cells.get((ix, iy, iz), ()):
                b = bounds[position]
                if best < b[5] <= ceiling and b[0] <= x < b[3] and b[1] <= y < b[4]: best = b[5]
        return best

    def _surface_y(self, x: int, z: int, ceiling: int) -> int:
        index, bounds = self.index, self.bounds
        ix, iz, cells = x // index.cell_x, z // index.cell_z, index.cells
        best = 0
        for iy in range(-(-ceiling // index.cell_y)):
            for position in cells.get((ix, iy, iz), ()):
                b = bounds[position]
                if best < b[4] <= ceiling and b[0] <= x < b[3] and b[2] <= z < b[5]: best = b[4]
        return best

    def _surface_x(self, y: int, z: int, ceiling: int) -> int:
        index, bounds = self.index, self.bounds
        iy, iz, cells = y // index.cell_y, z // index.cell_z, index.cells
        best = 0
        for ix in range(-(-ceiling // index.cell_x)):
            for position in cells.get((ix, iy, iz), ()):
                b = bounds[position]
                if best < b[3] <= ceiling and b[1] <= y < b[4] and b[2] <= z < b[5]: best = b[3]
        return best


@dataclass(frozen=True, slots=True)
class SingleContainerSolution:
    state: ContainerState
    unpacked: tuple[ItemInstance, ...]
    exhaustive: bool = False
    time_limit_reached: bool = False
    # True only when `GridSolver` actually built this container via its regular-lattice
    # arithmetic. `GridSolver.pack_one` silently delegates to `ExtremePointSolver` when a
    # specific container disqualifies the lattice (obstacles, tags, axles, stack density,
    # ground-contact rules, mixed item types when the caller names "grid" explicitly via
    # `config.solvers`) -- the delegated result is an ordinary beam-search answer, not the
    # provably-dominant one 's portfolio short-circuit assumes.
    dominant_lattice: bool = False


class SingleContainerSolver(Protocol):
    name: str
    def pack_one(self, container: Container, sequence: int, items: Sequence[ItemInstance], config: PackingConfig, stats: SearchStats, deadline: Deadline) -> SingleContainerSolution: ...


def default_constraints(config: PackingConfig, custom: Sequence[PlacementConstraint] = ()) -> tuple[PlacementConstraint, ...]:
    return (FloorConstraint(), ContainerEligibilityConstraint(), CompatibilityConstraint(),
            TagCountConstraint(), SupportConstraint(config.minimum_support_ratio), TopLoadConstraint(),
            RouteOrderConstraint(), StopAccessibilityConstraint(config.access_directions),
            AxleLoadConstraint(), *custom)


def _candidate_score(state: ContainerState, point: Point, dims: Dimensions) -> tuple[int, ...]:
    inner = state.container.inner_dimensions
    top = point.z + dims.height.ticks
    new_height = state.max_z if state.max_z > top else top
    rx = inner.length.ticks - (point.x + dims.length.ticks)
    ry = inner.width.ticks - (point.y + dims.width.ticks)
    rz = inner.height.ticks - (point.z + dims.height.ticks)
    return (point.z, new_height, rx * ry + rz, point.y, point.x)


def _axle_balanced_points(state: ContainerState, item: ItemInstance, forms: Sequence[tuple], limit_x: int) -> list[Point]:
    """Extra floor-level candidates that seat this item on an axle's own limit.

    Every other candidate point is flush against a wall or another placed box, which
    is complete for plain volume packing but not once axle limits are in play: the
    only feasible spot for an item can be floating in open floor space, away from
    every wall and every other box, purely to keep that item's own moment off one
    axle's limit (see `axle_balanced_origins`). Floor level only (z=0), since that is
    the one place `_support_ratio` grants full support with no lateral contact.
    """
    container = state.container
    other_units = load_units(tuple(state.placements))
    tare_ticks = container.tare_weight.ticks
    tare_doubled_x = container.inner_dimensions.length.ticks
    floor_ys = sorted({point.y for point in state.points.values() if point.z == 0}) or [0]
    points: list[Point] = []
    for _, _, _, dx, _, _, _ in forms:
        for x1 in axle_balanced_origins(container.axles, other_units, tare_ticks, tare_doubled_x, item.weight.ticks, dx):
            if 0 <= x1 <= limit_x - dx:
                points.extend(Point(x1, y, 0) for y in floor_ys)
    return points


def _append_unseen(points: Sequence[Point], extra: Sequence[Point]) -> list[Point]:
    """``points`` then the ``extra`` points not already offered, keeping their order (S20).

    A repeated point is the same candidate scanned twice: it can change nothing but the
    counted effort. O(k + a) for ``k`` offered and ``a`` extra points.
    """
    fresh = {(point.x, point.y, point.z) for point in extra}
    fresh.difference_update((point.x, point.y, point.z) for point in points)
    appended = [*points]
    for point in extra:
        key = (point.x, point.y, point.z)
        if key in fresh:
            fresh.discard(key)
            appended.append(point)
    return appended


def _nesting_points(state: ContainerState, item: ItemInstance) -> list[Point]:
    """Origins where ``item`` sinks into an existing identical footprint.

    These origins intentionally lie inside the existing envelope and therefore cannot
    live in the ordinary free-point set. At most one point is derived per placement;
    ordering and deduplication stay deterministic.
    """
    depth = item.item.nesting_height
    if depth is None:
        return []
    points = {
        (placement.envelope_origin.x, placement.envelope_origin.y,
         placement.envelope_box.z2 - depth.ticks)
        for placement in state.placements
        if placement.instance.item.id == item.item.id
    }
    return [Point(x, y, z) for x, y, z in sorted(points, key=lambda point: (point[2], point[1], point[0]))
            if z >= 0]


def _once_per_search(evaluate: Callable[[ConstraintContext], ConstraintResult]) -> Callable[[ConstraintContext], ConstraintResult]:
    """`evaluate`, asked on the first call and answered from that verdict afterwards.

    Only for a rule `is_position_independent` admits: its verdict reads the item, the
    container and the placements, which one candidate search holds fixed.
    """
    verdict: ConstraintResult | None = None

    def cached(context: ConstraintContext) -> ConstraintResult:
        nonlocal verdict
        if verdict is None:
            verdict = evaluate(context)
        return verdict

    return cached


def _prepare_candidate_search(
    state: ContainerState,
    item: ItemInstance,
    config: PackingConfig,
    constraints: Sequence[PlacementConstraint],
) -> tuple[Any, ...] | None:
    """Prepare the item-invariant rotation forms, bounds and constraint chain once per (state, item)."""
    container = state.container
    if container.max_items is not None and len(state.placements) >= container.max_items:
        return None
    if container.max_payload is not None and state.payload_ticks + item.weight.ticks > container.max_payload.ticks:
        return None
    compression_sensitive = (
        state.compression_sensitive or item.item.shape_type is ShapeType.COMPRESSIBLE
    )
    reserve_needs_candidate = (
        item.item.nesting_height is not None
        or item.item.shape_type is ShapeType.CONVEX_HULL
        or compression_sensitive
    )
    if container.void_fill_reserve_ratio > 0 and not reserve_needs_candidate:
        if state.used_volume_ticks + item.dimensions.volume > usable_volume(container):
            return None
    inner = container.inner_dimensions
    limit_x, limit_y, limit_z = inner.length.ticks, inner.width.ticks, inner.height.ticks
    # A bag also needs both loops of film round the running extents grown by the candidate:
    # lying flat 2(a + c) <= 2L + K and b + c <= W + G, standing 2(b + c) <= 2L + K and
    # a + b <= W + G (1.10 side gussets, bottom gussets; `flat_bag.Girth`).
    # O(1), and the extents only grow, so no admitted verdict flips. Both limits are summed
    # once per call.
    girth = container.girth
    bag = girth is not None
    bag_x, bag_y, bag_z = state.max_x, state.max_y, state.max_z
    along, across = (girth.along_limit, girth.across_limit) if bag else (0, 0)
    standing = bag and container.upright_frame
    clearance = config.clearance.ticks
    # Envelope and extents depend only on the rotation, so they are built once instead
    # of once per (point, rotation) pair.
    forms = []
    # A hull is not the same solid under two rotations that happen to give the same box, so
    # `unique_rotations` -- which keys on the box -- would silently drop orientations that
    # differ. Cuboids keep the deduplication they have always had.
    is_hull = item.item.shape_type is ShapeType.CONVEX_HULL
    exact_hull = hull_collision_is_exact(item.item, not clearance)
    rotation_forms = (
        tuple((rotation, item.dimensions.rotated(rotation)) for rotation in item.item.allowed_rotations)
        if is_hull else item.dimensions.unique_rotations(item.item.allowed_rotations)
    )
    for rotation, physical in rotation_forms:
        envelope = physical.expand(config.clearance) if clearance else physical
        # A clearance margin around a hull is not a hull, so the refined test is dropped and
        # the envelope stands -- over-reserving, which is the safe direction.
        shape = (hull.shape_for(item.item.hull_vertices, rotation.value)
                 if exact_hull else None)
        forms.append((rotation, physical, envelope, envelope.length.ticks, envelope.width.ticks,
                      envelope.height.ticks, shape))
    placed = state.frozen_placements
    stack_sensitive = (state.stack_sensitive
                       or is_stack_sensitive(item.item)
                       or container.max_stack_density is not None)
    route_sensitive = (item.item.stop_index is not None
                       or state.route_sensitive)
    bounds = state.bounds
    hull_shapes = state.hull_shapes
    index = state.index
    nesting = item.item.nesting_height is not None
    placement_offset = len(bounds) - len(placed)
    reserve_check = container.void_fill_reserve_ratio > 0 and reserve_needs_candidate
    usable = usable_volume(container) if reserve_check else 0
    # Everything that decides whether a rule can fire is fixed for this call, so the chain
    # is pruned once here rather than answered "allow" once per position. The support rule
    # stays in regardless: `support_checks` counts every time the chain reaches it.
    chain = active_constraints(constraints, container, item, stack_sensitive, route_sensitive)
    # A rule that reads no position answers the same at every (point, rotation) of this
    # search, so it is asked once, by the first position that reaches it.
    active = [(_once_per_search(constraint.evaluate) if is_position_independent(constraint) else constraint.evaluate,
               isinstance(constraint, SupportConstraint), type(constraint).__name__)
              for constraint in chain]
    # A built-in support rule that cannot apply to this item allows every position, so a
    # chain of nothing else would only count: each position adds one support check per
    # rule, and no context is built for it. Exact types, as in `active_constraints`.
    inert_chain = all(type(constraint) is SupportConstraint and not constraint.applies_to(item)
                      for constraint in chain)
    inert_support_checks = len(chain)
    tracing = trace.active()
    return (
        state, container, item, config, forms, placed, stack_sensitive, route_sensitive,
        bounds, hull_shapes, index, nesting, placement_offset, reserve_check, usable,
        compression_sensitive, active, inert_chain, inert_support_checks, tracing,
        limit_x, limit_y, limit_z, bag, bag_x, bag_y, bag_z, along, across, standing, clearance,
    )


def _scan_candidate_points(
    prepared: tuple[Any, ...],
    ordered: Sequence[Point],
    max_candidates: int | None,
    stats: SearchStats,
    deadline: Deadline,
) -> list[Candidate]:
    (
        state, container, item, config, forms, placed, stack_sensitive, route_sensitive,
        bounds, hull_shapes, index, nesting, placement_offset, reserve_check, usable,
        compression_sensitive, active, inert_chain, inert_support_checks, tracing,
        limit_x, limit_y, limit_z, bag, bag_x, bag_y, bag_z, along, across, standing, clearance,
    ) = prepared
    candidates: list[Candidate] = []
    best: Candidate | None = None
    retained: list[tuple[tuple[int, ...], int, Candidate]] = []
    bounded = max_candidates is not None and max_candidates > 1
    # Counters a deadline never reads are kept in locals and added once per point: every
    # (point, rotation) pair is one attempt, and `collision_checks` is flushed before the
    # next `deadline.check()` -- the only call here that can raise -- so a stop leaves
    # every counter exactly where the per-pair increments left it.
    form_count = len(forms)
    query = index.query
    collision_checks = 0
    # The point's check alone let a point's rotations run a counter past its limit, so a point
    # tries only the rotations the budget has room for, and a feasible candidate is compared
    # with its ceiling before it is counted; reaching either stops the scan through the same
    # check, which records the stop.
    attempt_ceiling, candidate_ceiling = deadline.placement_ceilings(stats)
    # Only this scan moves `placements_attempted` while it runs, so the room is kept locally.
    attempts_left = (attempt_ceiling - stats.placements_attempted
                     if attempt_ceiling is not None else form_count * len(ordered))
    for point in ordered:
        stats.collision_checks += collision_checks
        collision_checks = 0
        deadline.check()
        stats.candidate_points_considered += 1
        if attempts_left < form_count:
            point_forms = forms[:attempts_left]
            stats.placements_attempted += attempts_left
            attempts_left = 0
        else:
            point_forms = forms
            stats.placements_attempted += form_count
            attempts_left -= form_count
        x1, y1, z1 = point.x, point.y, point.z
        for rotation, physical, envelope, dx, dy, dz, shape in point_forms:
            x2, y2, z2 = x1 + dx, y1 + dy, z1 + dz
            # Conditional expressions rather than `max()` or a helper call: either made this
            # test several times dearer per bag candidate (75 ns against 309 ns for `max()`,
            # CPython 3.11).
            if x2 > limit_x or y2 > limit_y or z2 > limit_z or (bag and (
                    (2 * ((grown_y := y2 if y2 > bag_y else bag_y) + (grown_z := z2 if z2 > bag_z else bag_z)) > along
                     or (x2 if x2 > bag_x else bag_x) + grown_y > across) if standing else
                    (2 * ((x2 if x2 > bag_x else bag_x) + (grown_z := z2 if z2 > bag_z else bag_z)) > along
                     or (y2 if y2 > bag_y else bag_y) + grown_z > across))):
                if tracing:
                    trace.emit({"type": "filter", "item_id": item.id, "point": {"x": x1, "y": y1, "z": z1}, "rotation": rotation.value, "reason": "boundary"})
                continue
            tentative = None
            if nesting:
                position = Point(x1 + clearance, y1 + clearance, z1 + clearance)
                tentative = Placement(item, position, rotation, physical, point, envelope)
            blocked = False
            for candidate_index in query(x1, y1, z1, x2, y2, z2):
                bx1, by1, bz1, bx2, by2, bz2 = bounds[candidate_index]
                collision_checks += 1
                if x1 < bx2 and bx1 < x2 and y1 < by2 and by1 < y2 and z1 < bz2 and bz1 < z2:
                    placement_index = candidate_index - placement_offset
                    if tentative is not None and placement_index >= 0 and is_valid_nesting(placed[placement_index], tentative):
                        continue
                    blocker = hull_shapes[candidate_index]
                    # The axis-aligned test is the broad phase and stays mandatory. Only when
                    # a hull is one of the two solids does the exact test get to overrule it,
                    # so a request of ordinary boxes never reaches this branch at all.
                    if (shape is not None or blocker is not None) and not _solids_collide(
                            shape, (x1, y1, z1), (dx, dy, dz),
                            blocker, (bx1, by1, bz1), (bx2 - bx1, by2 - by1, bz2 - bz1)):
                        stats.hull_refinements += 1
                        continue
                    blocked = True
                    break
            if blocked:
                if tracing:
                    trace.emit({"type": "filter", "item_id": item.id, "point": {"x": x1, "y": y1, "z": z1}, "rotation": rotation.value, "reason": "collision"})
                continue
            if inert_chain:
                stats.support_checks += inert_support_checks
            else:
                context = ConstraintContext(container, placed, item, point, rotation, physical, envelope, stack_sensitive, route_sensitive)
                rejected = False
                for evaluate, counts_support, constraint_name in active:
                    if counts_support:
                        stats.support_checks += 1
                    result = evaluate(context)
                    if not result.allowed:
                        if tracing:
                            trace.emit({"type": "placement_rejection", "item_id": item.id, "point": {"x": x1, "y": y1, "z": z1}, "rotation": rotation.value, "constraint": constraint_name, "code": result.code})
                        rejected = True
                        break
                if rejected: continue
            position = tentative.position if tentative is not None else None
            if reserve_check:
                if position is None:
                    position = Point(x1 + clearance, y1 + clearance, z1 + clearance)
                reserve_placement = tentative or Placement(
                    item, position, rotation, physical, point, envelope
                )
                if compression_sensitive:
                    # Zero load gives the candidate its largest possible physical volume,
                    # while appending it can only compress existing supports. Therefore this
                    # is a safe upper bound: when it fits, the exact support-graph refresh
                    # cannot turn the candidate into a reserve violation. Only candidates
                    # close to the boundary pay the non-local calculation.
                    upper_bound = state.used_volume_ticks + occupied_volume(reserve_placement)
                    projected_volume = (
                        upper_bound
                        if upper_bound <= usable
                        else _used_volume_with_current_loads((*placed, reserve_placement))
                    )
                else:
                    projected_volume = state.used_volume_ticks + used_volume_delta(
                        placed, reserve_placement
                    )
                if projected_volume > usable:
                    continue
            if candidate_ceiling is not None and stats.candidates_evaluated >= candidate_ceiling:
                stats.collision_checks += collision_checks
                collision_checks = 0
                deadline.check()
            stats.candidates_evaluated += 1
            score: tuple[int, ...] | None = None
            if tracing:
                score = _candidate_score(state, point, envelope)
                trace.emit({"type": "score", "item_id": item.id, "point": {"x": x1, "y": y1, "z": z1}, "rotation": rotation.value, "score": list(score)})
            # Keep every check, counter and trace event, but materialize only candidates
            # that survive selection. Equal scores keep the earlier enumeration entry. A
            # score leads with the point's z, so a candidate above the one it has to beat
            # loses on that field alone and its score is never built.
            if max_candidates == 1 and best is not None:
                if z1 > best.score[0]:
                    continue
                if score is None:
                    score = _candidate_score(state, point, envelope)
                if score >= best.score:
                    continue
            elif bounded and len(retained) == max_candidates:
                worst = retained[0][2].score
                if z1 > worst[0]:
                    continue
                if score is None:
                    score = _candidate_score(state, point, envelope)
                if score >= worst:
                    continue
            if score is None:
                score = _candidate_score(state, point, envelope)
            if position is None:
                position = Point(x1 + clearance, y1 + clearance, z1 + clearance)
            candidate = Candidate(point, position, rotation, physical, envelope, score)
            if max_candidates == 1:
                best = candidate
            elif bounded:
                # Negate the full integer key and ordinal so heapq's root is the worst
                # retained entry, including the latest entry in a stable-sort tie.
                entry = (tuple(-value for value in score), -stats.candidates_evaluated, candidate)
                if len(retained) < max_candidates:
                    heapq.heappush(retained, entry)
                else:
                    heapq.heapreplace(retained, entry)
            else: candidates.append(candidate)
        if point_forms is not forms:
            stats.collision_checks += collision_checks
            collision_checks = 0
            deadline.check()
    stats.collision_checks += collision_checks
    if max_candidates == 1: return [] if best is None else [best]
    if bounded:
        return [entry[2] for entry in sorted(retained, reverse=True)]
    if max_candidates is not None: return []
    candidates.sort(key=lambda c: c.score)
    return candidates


def find_candidates(state: ContainerState, item: ItemInstance, config: PackingConfig, constraints: Sequence[PlacementConstraint], stats: SearchStats, deadline: Deadline, max_candidates: int | None = None, points: Sequence[Point] | None = None) -> list[Candidate]:
    prepared = _prepare_candidate_search(state, item, config, constraints)
    if prepared is None:
        return []
    forms = prepared[4]
    limit_x = prepared[20]
    container = state.container
    if points is None:
        if item.item.nesting_height is None:
            ordered = state.ordered_points[:config.max_candidate_points]
        else:
            merged = {(point.x, point.y, point.z): point
                      for point in (*state.ordered_points, *_nesting_points(state, item))}
            ordered = sorted(merged.values(), key=lambda point: (point.z, point.y, point.x))[:config.max_candidate_points]
        if container.axles is not None:
            ordered = _append_unseen(ordered, _axle_balanced_points(state, item, forms, limit_x))
    else:
        ordered = list(points) if len(points) <= 1 else sorted(points, key=lambda p: (p.z, p.y, p.x))
    return _scan_candidate_points(prepared, ordered, max_candidates, stats, deadline)


def _support_ratio(state: ContainerState, item: ItemInstance, candidate: Candidate) -> float:
    box = AxisAlignedBox(candidate.point, candidate.envelope_dimensions)
    if candidate.point.z == 0: return floor_support_ratio(state.container.deck, box)
    support = direct_support_view(state.frozen_placements, item, box)
    return support.supporting_area / candidate.envelope_dimensions.base_area


def _extended(state: ContainerState, item: ItemInstance, candidate: Candidate) -> ContainerState:
    child = state.copy()
    child.add(Placement(item, candidate.position, candidate.rotation, candidate.dimensions,
                        candidate.point, candidate.envelope_dimensions, _support_ratio(state, item, candidate)))
    return child


def group_batches(items: Sequence[ItemInstance]) -> list[tuple[ItemInstance, ...]]:
    """Items in a group share a container, so they are offered to a solver atomically.

    A batch that does not fit is rejected as a whole and leaves the rest of the order
    untouched -- an impossible group must never strand unrelated items.
    """
    batches: list[tuple[ItemInstance, ...] | list[ItemInstance]] = []
    groups: dict[str, list[ItemInstance]] = {}
    for item in items:
        group = item.item.group
        if group is None:
            batches.append((item,))
            continue
        members = groups.get(group)
        if members is None:
            members = [item]
            groups[group] = members
            batches.append(members)
        else:
            members.append(item)
    # Output slots follow first appearance, and members follow input order. Freeze
    # grouped buckets in place, releasing the lookup before allocating the tuples.
    if groups:
        groups.clear()
        for position, batch in enumerate(batches):
            if isinstance(batch, list):
                batches[position] = tuple(batch)
    return cast(list[tuple[ItemInstance, ...]], batches)


def _place_batch(state: ContainerState, batch: Sequence[ItemInstance], config: PackingConfig, constraints: Sequence[PlacementConstraint], stats: SearchStats, deadline: Deadline, width: int | None):
    """States reachable by placing every member of `batch`, best first.

    Yields lazily: the branch-and-bound search abandons most branches after the first
    child, and copying a state per candidate up front dominates its runtime.
    """
    if len(batch) == 1:
        for candidate in find_candidates(state, batch[0], config, constraints, stats, deadline, width):
            yield _extended(state, batch[0], candidate)
        return
    working = state
    for item in batch:
        candidates = find_candidates(working, item, config, constraints, stats, deadline, 1)
        if not candidates: return
        working = _extended(working, item, candidates[0])
    yield working


def _count_with_capacity(cumulative_costs: Sequence[int], capacity: int) -> int:
    """Optimistic cardinality bound for one additive resource, over the prefix sums of
    ascending costs.

    Choosing the cheapest remaining units first can only *overestimate* how many
    geometrically feasible items fit.  It is therefore safe for ordering/pruning a
    beam that minimises unpacked-item count; geometry, support and incompatibility can
    make the real answer worse, never better.  Costs are non-negative, so the prefix
    sums never decrease and the cheapest-first count is one binary search: `O(log f)`
    per node instead of `O(f)`.
    """
    return bisect_right(cumulative_costs, capacity)


@dataclass(frozen=True, slots=True)
class PrecomputedFuture:
    """Prefix sums of the future items' ascending volumes and weights, built once per step."""
    volumes: tuple[int, ...] | None
    weights: tuple[int, ...] | None
    count: int

    @classmethod
    def from_items(cls, future: Sequence[ItemInstance], has_max_payload: bool) -> "PrecomputedFuture":
        if not future:
            return _EMPTY_PRECOMPUTED_FUTURE
        volumes = None
        if not any(item.item.nesting_height is not None for item in future):
            # Occupied, not declared: the free space these are compared with is occupied
            # volume, and two wedges each declaring the whole crate both fit in it.
            volumes = tuple(accumulate(sorted(item_occupied_volume(item) for item in future)))
        weights = None
        if has_max_payload:
            weights = tuple(accumulate(sorted(item.weight.ticks for item in future)))
        return cls(volumes=volumes, weights=weights, count=len(future))


_EMPTY_PRECOMPUTED_FUTURE = PrecomputedFuture(volumes=None, weights=None, count=0)


def _unpacked_lower_bound(
    state: "ContainerState | _BeamChild",
    unplaced: Sequence[ItemInstance] | int,
    future: PrecomputedFuture = _EMPTY_PRECOMPUTED_FUTURE,
) -> int:
    """Admissible volume/weight lower bound on final unpacked cardinality.

    The bound deliberately ignores geometry and treats every future item as freely
    selectable, each counting the volume it occupies (a hull its solid, not its box).
    For nesting, nominal volumes are not additive, so the volume half is
    disabled rather than making an unsafe claim; weight remains additive.  This weak
    but sound bound is enough to keep a deliberate large-item skip alive when it can
    make room for several smaller future items.
    """
    unplaced_count = unplaced if isinstance(unplaced, int) else len(unplaced)
    if future.count == 0:
        return unplaced_count
    possible = future.count
    if future.volumes is not None:
        free_volume = max(0, state.container.inner_dimensions.volume - state.used_volume_ticks)
        possible = min(possible, _count_with_capacity(future.volumes, free_volume))
    if future.weights is not None:
        free_weight = max(0, state.container.max_payload.ticks - state.payload_ticks)
        possible = min(possible, _count_with_capacity(future.weights, free_weight))
    return unplaced_count + future.count - possible


def _ranks_by_volume(config: PackingConfig) -> bool:
    """Whether the request's objective fills volume before it counts pieces."""
    return config.objective == "maximum_volume"


def _reachable_volume(state: "ContainerState | _BeamChild", future: PrecomputedFuture) -> int:
    """An upper bound on the volume this node can still end with.

    What is placed, plus the future items' total volume capped by the free space. For
    nesting, nominal volumes are not additive, so the free space alone is the bound.
    """
    used = state.used_volume_ticks
    if future.count == 0:
        return used
    free = max(0, state.container.inner_dimensions.volume - used)
    return used + (free if future.volumes is None else min(free, future.volumes[-1]))


def _placement_signature(state: ContainerState) -> str:
    """The beam's final tie-break: every placement's id and envelope origin, in order."""
    return "|".join(f"{p.instance.id}@{p.envelope_origin.x},{p.envelope_origin.y},{p.envelope_origin.z}"
                    for p in state.placements)


def _rank_key(ranked: "ContainerState | _BeamChild", placed: int, signature: str,
              unplaced: int, future: PrecomputedFuture, by_volume: bool) -> tuple:
    used = ranked.used_volume_ticks
    if by_volume:
        return (-_reachable_volume(ranked, future), -used, unplaced, ranked.max_z, signature)
    return (_unpacked_lower_bound(ranked, unplaced, future), unplaced, -placed, ranked.max_z, -used, signature)


def _node_key(
    node: tuple[ContainerState, tuple[ItemInstance, ...]],
    future: PrecomputedFuture = _EMPTY_PRECOMPUTED_FUTURE,
    by_volume: bool = False,
) -> tuple:
    state, unplaced = node
    return _rank_key(state, len(state.placements), _placement_signature(state), len(unplaced),
                     future, by_volume)


@dataclass(slots=True)
class _BeamChild:
    """One expansion of a wide beam, known by the fields its node key reads.

    Most expansions are ranked and dropped. A child that places one candidate is therefore
    described by its parent and that candidate, and its state -- a copy of the parent plus
    the placement and its support scan -- is built only if the beam keeps it or it becomes
    the incumbent. Every field equals what the built state would report (see `pending`),
    so ranking a description and ranking the state give the same key.
    """

    container: Container
    used_volume_ticks: int
    payload_ticks: int
    max_z: int
    placed: int
    signature: str
    parent: ContainerState | None = None
    item: ItemInstance | None = None
    candidate: Candidate | None = None
    state: ContainerState | None = None

    @classmethod
    def built(cls, state: ContainerState, signature: str) -> "_BeamChild":
        return cls(state.container, state.used_volume_ticks, state.payload_ticks, state.max_z,
                   len(state.placements), signature, state=state)

    @classmethod
    def pending(cls, parent: ContainerState, signature: str, item: ItemInstance,
                candidate: Candidate) -> "_BeamChild":
        """`parent` extended by `candidate`, described without being built.

        `ContainerState.add` adds `used_volume_delta` (which reads no support ratio), the
        item's weight, one placement, and raises `max_z` to the envelope's top; the
        signature gains one entry. A compression-sensitive state recomputes its volume
        under the new loads, so that child is simply built.
        """
        tail = f"{item.id}@{candidate.point.x},{candidate.point.y},{candidate.point.z}"
        child_signature = f"{signature}|{tail}" if parent.placements else tail
        if parent.compression_sensitive or item.item.shape_type is ShapeType.COMPRESSIBLE:
            return cls.built(_extended(parent, item, candidate), child_signature)
        placement = Placement(item, candidate.position, candidate.rotation, candidate.dimensions,
                              candidate.point, candidate.envelope_dimensions)
        top = candidate.point.z + candidate.envelope_dimensions.height.ticks
        return cls(parent.container,
                   parent.used_volume_ticks + used_volume_delta(parent.placements, placement),
                   parent.payload_ticks + item.weight.ticks,
                   top if top > parent.max_z else parent.max_z,
                   len(parent.placements) + 1, child_signature, parent, item, candidate)

    def materialized(self) -> ContainerState:
        if self.state is None:
            assert self.parent is not None and self.item is not None and self.candidate is not None
            self.state = _extended(self.parent, self.item, self.candidate)
        return self.state


def _beam_children(state: ContainerState, signature: str, batch: Sequence[ItemInstance],
                   config: PackingConfig, constraints: Sequence[PlacementConstraint],
                   stats: SearchStats, deadline: Deadline, width: int) -> list[_BeamChild]:
    """`_place_batch`'s children, with a single item's left unbuilt (see `_BeamChild`)."""
    if len(batch) == 1:
        return [_BeamChild.pending(state, signature, batch[0], candidate)
                for candidate in find_candidates(state, batch[0], config, constraints, stats, deadline, width)]
    return [_BeamChild.built(child, _placement_signature(child))
            for child in _place_batch(state, batch, config, constraints, stats, deadline, width)]


def beam_pack(container: Container, sequence: int, items: Sequence[ItemInstance], config: PackingConfig, constraints: Sequence[PlacementConstraint], stats: SearchStats, deadline: Deadline) -> SingleContainerSolution:
    """Greedy placement widened into a beam by `max_candidates_per_item`.

    A width of one is plain best-fit greedy; wider settings keep that many partial
    packings alive so an early locally-best corner cannot dictate the whole layout.
    """
    branch_width = max(1, config.max_candidates_per_item)
    width = max(1, config.container_plan_beam_width)
    by_volume = _ranks_by_volume(config)
    if width == 1:
        # Preserve the historical fast/balanced path exactly.  The quality-only
        # anytime seed below intentionally performs a second rollout so a bounded
        # wider beam always has a complete incumbent; doing that at width one merely
        # doubled candidate work and trace events without adding a reachable state.
        batches = group_batches(items)
        beam: list[tuple[ContainerState, tuple[ItemInstance, ...]]] = [
            (ContainerState(container, sequence), ())
        ]
        for position, batch in enumerate(batches):
            expansions: list[tuple[ContainerState, tuple[ItemInstance, ...]]] = []
            exhausted = False
            for state, unplaced in beam:
                # A spent budget would stop this node before its first counted step, so it
                # is not counted either: a counter never passes its limit.
                if deadline.effort_stops():
                    exhausted = True
                    expansions.append((state, (*unplaced, *batch)))
                    continue
                stats.search_nodes_expanded += 1
                try:
                    children = list(
                        _place_batch(
                            state, batch, config, constraints, stats, deadline,
                            branch_width,
                        )
                    )
                except TimeLimitReached:
                    exhausted = True
                    children = []
                if children:
                    expansions.extend((child, unplaced) for child in children)
                else:
                    expansions.append((state, (*unplaced, *batch)))
            # A one-node beam has nothing to order, and its key builds an O(m) signature
            # string -- once per batch on every width-1 greedy solve.
            if len(expansions) > 1:
                expansions.sort(key=lambda node: _node_key(node, by_volume=by_volume))
            beam = expansions[:branch_width]
            if exhausted:
                state, unplaced = beam[0]
                pending = tuple(
                    item for later in batches[position + 1:] for item in later
                )
                return SingleContainerSolution(
                    state, (*unplaced, *pending), False, True
                )
        state, unplaced = beam[0]
        return SingleContainerSolution(state, unplaced)

    node_limit = config.container_plan_node_limit if width > 1 else None
    nodes = 0
    batches = group_batches(items)
    initial = ContainerState(container, sequence)
    beam: list[tuple[ContainerState, tuple[ItemInstance, ...]]] = [(initial, ())]
    # Seed the anytime search with a complete greedy rollout.  A deadline/node bound
    # can then stop improvement work without ever returning an unfinished beam prefix.
    greedy = ContainerState(container, sequence)
    greedy_unplaced: tuple[ItemInstance, ...] = ()
    for greedy_position, batch in enumerate(batches):
        try:
            children = list(
                _place_batch(greedy, batch, config, constraints, stats, deadline, 1)
            )
        except TimeLimitReached:
            pending = tuple(item for later in batches[greedy_position:] for item in later)
            greedy_unplaced = (*greedy_unplaced, *pending)
            break
        if children:
            greedy = children[0]
        else:
            greedy_unplaced = (*greedy_unplaced, *batch)
    incumbent: tuple[ContainerState, tuple[ItemInstance, ...]] = (greedy, greedy_unplaced)
    incumbent_key = _node_key(incumbent, by_volume=by_volume)
    for position, batch in enumerate(batches):
        expansions: list[tuple[_BeamChild, tuple[ItemInstance, ...]]] = []
        exhausted = False
        for state, unplaced in beam:
            if node_limit is not None and nodes >= node_limit:
                exhausted = True
                break
            if deadline.effort_stops():
                exhausted = True
                expansions.append((_BeamChild.built(state, _placement_signature(state)), (*unplaced, *batch)))
                continue
            nodes += 1
            stats.search_nodes_expanded += 1
            signature = _placement_signature(state)
            try:
                children = _beam_children(state, signature, batch, config, constraints, stats, deadline, branch_width)
            except TimeLimitReached:
                exhausted = True
                children = []
            if children:
                expansions.extend((child, unplaced) for child in children)
                # A feasible locally-best placement can still be globally harmful: an
                # awkward large item may exclude several smaller later items.  Keeping
                # an explicit skip child turns the candidate beam into an anytime
                # knapsack search instead of a collection of irrevocable greedy paths.
                expansions.append((_BeamChild.built(state, signature), (*unplaced, *batch)))
            else:
                expansions.append((_BeamChild.built(state, signature), (*unplaced, *batch)))
        future = tuple(item for later in batches[position + 1:] for item in later)
        precomputed_future = PrecomputedFuture.from_items(future, container.max_payload is not None)
        for child, unplaced in expansions:
            cand_unplaced_len = len(unplaced) + len(future)
            # A worse leading component loses whatever follows.
            leading = -child.used_volume_ticks if by_volume else cand_unplaced_len
            if leading > incumbent_key[0]:
                continue
            if by_volume:
                candidate_key = (leading, leading, cand_unplaced_len, child.max_z, child.signature)
            else:
                candidate_key = (cand_unplaced_len, cand_unplaced_len,
                                 -child.placed, child.max_z, -child.used_volume_ticks, child.signature)
            if candidate_key < incumbent_key:
                incumbent = (child.materialized(), (*unplaced, *future))
                incumbent_key = candidate_key
        if not expansions:
            break
        expansions.sort(key=lambda node: _rank_key(node[0], node[0].placed, node[0].signature,
                                                   len(node[1]), precomputed_future, by_volume))
        beam = [(child.materialized(), unplaced) for child, unplaced in expansions[:width]]
        if exhausted:
            # Return the best complete interpretation seen at any earlier prefix, not
            # whichever partial node happened to lead the beam when the bound fired.
            # Consequently a larger counted node limit replays the same prefix and can
            # only retain or improve this incumbent.
            state, unplaced = incumbent
            return SingleContainerSolution(state, unplaced, False, deadline.stopped)
    completed = min(beam, key=lambda node: _node_key(node, by_volume=by_volume)) if beam else incumbent
    state, unplaced = completed if _node_key(completed, by_volume=by_volume) <= incumbent_key else incumbent
    return SingleContainerSolution(state, unplaced)


class ExtremePointSolver:
    name = "extreme_points"
    def __init__(self, constraints: Sequence[PlacementConstraint] = ()): self.constraints = tuple(constraints)
    def pack_one(self, container, sequence, items, config, stats, deadline):
        return beam_pack(container, sequence, items, config, default_constraints(config, self.constraints), stats, deadline)


def ordering_lead(instance, config) -> tuple:
    """The keys every built-in item ordering starts with.

    Priority is a preference, not a guarantee: it leads so a caller can bias the search,
    but ties (the default, priority 0 for all items) fall through to the strategy's own
    key unchanged. Under `maximum_value` the objective's second key is the value left
    behind (docs/OBJECTIVE.md), so the most valuable item takes first refusal on the
    space -- behind an explicit priority bias, ahead of the strategy's own key. An
    undeclared value is zero, so a request that never sets `value` orders exactly as it
    did before this key existed.
    """
    item = instance.item
    # A route is unloaded last-in-first-out, so the later a stop, the earlier its items
    # must be loaded to end up underneath. Without this, `RouteOrderConstraint` refuses
    # the second item of a two-stop column and the answer costs a container it did not
    # need. Items with no stop ride the whole route and go to the bottom with the last
    # stop. Feasibility leads the objective's own key: an item that cannot be placed at
    # all loses key 0, which dominates every objective's key 1.
    stop = -RIDES_THE_WHOLE_ROUTE if item.stop_index is None else -float(item.stop_index)
    if config.objective != "maximum_value":
        return (-item.priority, stop)
    return (-item.priority, stop, -(item.value or 0))


class LayerSolver:
    name = "layer"
    # Every layer start re-sorts by a total key ending in item id, discarding whatever
    # order it is handed, so repeating it per ordering only burns portfolio budget.
    order_insensitive = True
    def __init__(self, constraints: Sequence[PlacementConstraint] = ()): self.constraints = tuple(constraints)
    def pack_one(self, container, sequence, items, config, stats, deadline):
        ordered = sorted(items, key=lambda i: (*ordering_lead(i, config), -i.dimensions.base_area, -i.dimensions.volume, -i.weight.ticks, i.id))
        return beam_pack(container, sequence, ordered, config, default_constraints(config, self.constraints), stats, deadline)


def _lattice_profile(item) -> tuple:
    """Everything about `item` that determines its behaviour in a regular lattice.

    Two declared item types are fungible for `GridSolver` purposes when this key
    matches -- e.g. one item's dimensions rotated 90 degrees from another's, with
    full rotation freedom making every achievable physical footprint identical
. Keyed by declared id historically, which meant twelve
    geometrically identical items split across two declared types (a natural
    catalog pattern -- the same carton under two SKUs) never reached the exact
    lattice tiling a single declared type would have found, and needed a second
    container the layout never actually required.
    """
    return (
        frozenset(
            (physical.length.ticks, physical.width.ticks, physical.height.ticks)
            for _, physical in item.dimensions.unique_rotations(item.allowed_rotations)
        ),
        item.weight.ticks,
        item.stackable,
        item.must_be_on_floor,
        None if item.max_top_load is None else item.max_top_load.ticks,
        item.tags,
        item.incompatible_tags,
        item.eligible_container_tags,
        item.ground_contact_rule,
        # Nesting overlap is valid only between instances of the same declared item
        # type. Keep ordinary, non-nesting catalog aliases fungible, but never let a
        # mixed-SKU lattice borrow the prototype's overlap allowance.
        item.id if item.nesting_height is not None else None,
        None if item.nesting_height is None else item.nesting_height.ticks,
        item.group,
        # Two items are only interchangeable in one lattice if they agree about how tall
        # a column may be and when they come off the truck. Fusing a limit of 1 with an
        # unlimited item, or stop 0 with stop 1, produces a tiling neither one allows.
        item.max_stacked_items,
        item.stop_index,
        # A lattice joins same-type items only, so two types may share one exactly when
        # they share the stacking rule as well.
        item.stacking_group,
        item.accepts_stacking_groups,
        # `pack_one` refuses a prototype that is not a rigid box, so the shape must be in the
        # key too: otherwise a compressible type of the same size and weight joins a rigid
        # prototype's lattice and is stacked with no crush check at all.
        item.shape_type,
    )


class GridSolver:
    """Regular lattice for a single, geometrically fungible item profile.

    The lattice cannot express per-item physical rules, so every rule that a regular
    stack could break is folded into the layer count and capacity before any placement
    is made. Anything the lattice cannot honour falls back to the general solver.
    """

    name = "grid"
    order_insensitive = True

    def supports(self, items: Sequence[ItemInstance]) -> bool:
        if not items: return False
        prototype = items[0].item
        profile = _lattice_profile(prototype)
        previous = prototype
        for instance in items:
            item = instance.item
            # Quantities reuse an immutable Item; only a different object can bring
            # a different profile. Keep one profile instead of materializing a set.
            if item is not prototype and item is not previous and _lattice_profile(item) != profile:
                return False
            previous = item
        return True

    def pack_one(self, container, sequence, items, config, stats, deadline):
        if container.obstacles or container.preloaded or not items or not self.supports(items):
            # A mixed-type list would otherwise place every item using the first
            # item's dimensions -- silently wrong geometry, not merely suboptimal.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        prototype = items[0].item
        if prototype.tags & prototype.incompatible_tags:
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if prototype.eligible_container_tags and not (prototype.eligible_container_tags & container.tags):
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if container.void_fill_reserve_ratio > 0:
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if container.is_flat_bag:
            # The lattice counts cells against the rigid frame alone; a bag's girth rule
            # couples the axes, which the per-candidate check applies exactly.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if container.deck is not None:
            # The lattice rests every floor cell on the whole floor; a pallet's frame bears
            # weight only on its deck, which the per-candidate support check reads.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if container.max_stack_density is not None:
            # The single-layer heuristic below only ever reasons about one item
            # resting on one other, never the cumulative load a tall column presses
            # through its own footprint -- defer to the general solver, which checks
            # the whole stack per candidate via stack_density_exceeded.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if container.axles is not None:
            # A regular lattice computes capacity without evaluating the longitudinal
            # reaction after each added item. The general solver already applies the
            # exact gross axle constraint per candidate, so use it instead of ever
            # constructing a packing that only the post-validator can reject.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        if prototype.shape_type is not ShapeType.RIGID_CUBOID:
            # The lattice is closed-form over boxes: it counts cells from envelope extents
            # and caps a column from `max_top_load` arithmetic alone. Neither step can see a
            # hull -- it would tile bounding boxes and call the result exact -- and neither
            # can see pressure, so a compressible column would be sized without ever asking
            # whether its bottom item survives. The general solver checks both per candidate
            #.
            return ExtremePointSolver().pack_one(container, sequence, items, config, stats, deadline)
        state = ContainerState(container, sequence)
        # Every non-floor lattice cell has one full-area direct supporter, including
        # an exact nesting predecessor. That satisfies ratio=1, covered and single;
        # multiple is satisfiable only on the floor and therefore caps the lattice to
        # one layer instead of delegating the otherwise exact grid.
        # Every lattice edge joins two items of this type, so the stacking-group rule
        # holds for the whole lattice exactly when the type carries itself.
        single_layer = (prototype.must_be_on_floor or not carries_itself(prototype)
                        or prototype.ground_contact_rule == "multiple")
        # How much less than the full height each layer above the first consumes:
        # zero (the ordinary lattice) unless the item declares it sinks into an
        # identical one beneath it. Reduces to the original nz/z formulas
        # exactly when nesting_height is unset.
        nesting_ticks = 0 if prototype.nesting_height is None else prototype.nesting_height.ticks
        best = None
        for rotation, physical in prototype.dimensions.unique_rotations(prototype.allowed_rotations):
            envelope = physical.expand(config.clearance) if config.clearance.ticks else physical
            nx = container.inner_dimensions.length.ticks // envelope.length.ticks
            ny = container.inner_dimensions.width.ticks // envelope.width.ticks
            # Turned on its side an item can be no taller than its nesting height, and then nothing
            # can sink into it: that orientation stacks as a plain column.
            sink = nesting_ticks if nesting_ticks < envelope.height.ticks else 0
            layer_step = envelope.height.ticks - sink
            nz = column_layers(container.inner_dimensions.height.ticks, envelope.height.ticks, sink)
            if single_layer: nz = min(nz, 1)
            if prototype.max_top_load is not None and prototype.weight.ticks > 0:
                # In a uniform column the bottom item bears every item above it, so
                # ``nz - 1`` item weights must fit its top-load allowance. This is
                # closed-form O(1) work per rotation and also caps the compact lattice.
                nz = min(nz, prototype.max_top_load.ticks // prototype.weight.ticks + 1)
            if prototype.max_stacked_items is not None:
                # A uniform column of `nz` identical items leaves `nz - 1` resting above
                # its bottom one, which is exactly the count `max_stacked_items` bounds.
                # The lattice can express this in its layer count, so it caps rather
                # than falling back to the general solver.
                nz = min(nz, prototype.max_stacked_items + 1)
            capacity = nx * ny * nz
            if container.max_items is not None: capacity = min(capacity, container.max_items)
            if container.max_payload is not None and prototype.weight.ticks:
                capacity = min(capacity, container.max_payload.ticks // prototype.weight.ticks)
            for tag in prototype.tags & container.tag_limits.keys():
                capacity = min(capacity, container.tag_limits[tag])
            score = (-capacity, envelope.volume, rotation.value)
            if best is None or score < best[0]: best = (score, rotation, physical, envelope, nx, ny, layer_step, capacity, sink)
        _, rotation, physical, envelope, nx, ny, layer_step, capacity, sink = best
        total = min(capacity, len(items))
        # A group is all-or-nothing: a lattice that cannot hold every member holds none.
        if prototype.group is not None and total < len(items):
            return SingleContainerSolution(state, tuple(items), dominant_lattice=True)
        clearance = config.clearance.ticks
        if (
            total > 0 and not config.require_placement_coordinates and nesting_ticks == 0
            and len({i.item.id for i in items[:total]}) == 1
            # The fast path counts the whole lattice in one step, so it is taken only when
            # the budget covers it; otherwise the per-item loop below places the same lattice
            # one counted item at a time and stops on the limit, never past it.
            and deadline.effort_room(stats, total, total, 1)
        ):
            # Quantity-compression fast path: the lattice parameters above
            # already fully determine every coordinate in O(r); skip the O(n) loop
            # that would otherwise build one `Placement` per instance purely to fill
            # them in. `nesting_ticks == 0` keeps this to the case
            # `used_volume`/`centre_of_mass` reduce to a plain per-item sum -- see
            # `LatticeSummary`. `LatticeSummary.item_type` is a single string, so this
            # path additionally requires every instance to share one *declared* id
            # (the fungibility rule widened `supports()` to admit geometrically fungible but
            # differently-declared types too; those still take the per-item loop
            # below, which tags each `Placement` from its own `ItemInstance`).
            summary = LatticeSummary(prototype.id, rotation, physical, envelope, nx, ny, layer_step, clearance, total, prototype.weight.ticks)
            state.add_lattice(summary, tuple(items[:total]))
            stats.search_nodes_expanded += 1
            stats.candidate_points_considered += total
            stats.candidates_evaluated += total
            stats.placements_attempted += total
            return SingleContainerSolution(state, tuple(items[total:]), dominant_lattice=True)
        target_footprint = (physical.length.ticks, physical.width.ticks, physical.height.ticks)
        placed = 0
        for index in range(total):
            if deadline.expired: break
            stats.search_nodes_expanded += 1
            stats.candidate_points_considered += 1
            x, y, z = index % nx, (index // nx) % ny, index // (nx * ny)
            point = Point(x * envelope.length.ticks, y * envelope.width.ticks,
                          column_layer_z(z, envelope.height.ticks, sink))
            position = Point(point.x + clearance, point.y + clearance, point.z + clearance)
            # A mixed-declared-type lattice group is only reached when every
            # item shares the same *achievable footprint set*, not necessarily the same
            # rotation labels reaching it -- item A's own "LWH" and item B's own "WLH"
            # can both be `physical` while meaning different things relative to each
            # item's own declared base dimensions, so the rotation stored on each
            # `Placement` must be looked up per item, never copied from `prototype`.
            own_rotation = physical_rotation = None
            for candidate_rotation, candidate_dims in items[index].item.dimensions.unique_rotations(
                items[index].item.allowed_rotations
            ):
                if (
                    candidate_dims.length.ticks,
                    candidate_dims.width.ticks,
                    candidate_dims.height.ticks,
                ) == target_footprint:
                    own_rotation, physical_rotation = candidate_rotation, candidate_dims
                    break
            assert own_rotation is not None, "supports() guarantees a matching rotation exists"
            state.add_direct(Placement(items[index], position, own_rotation, physical_rotation, point, envelope, 1.0))
            placed += 1
            stats.candidates_evaluated += 1
            stats.placements_attempted += 1
        if prototype.group is not None and placed < len(items):
            return SingleContainerSolution(ContainerState(container, sequence), tuple(items), False, deadline.expired, dominant_lattice=True)
        return SingleContainerSolution(state, tuple(items[placed:]), False, placed < total and deadline.expired, dominant_lattice=True)


@dataclass(frozen=True, slots=True)
class Space:
    origin: Point
    dimensions: Dimensions

    @property
    def box(self) -> AxisAlignedBox: return AxisAlignedBox(self.origin, self.dimensions)


#: Adversarial item mixes can carve far more surviving maximal spaces than any real
#: request needs -- growth is roughly linear in placement count once size variety
#: defeats the dominance filter below, and every extra space multiplies the per-item
#: choose() scan, the carve and the O(new * s) dominance check. Past this many
#: surviving spaces, the smallest (least likely to fit a future item) are dropped
#: first; well under any request this library's tests or fixtures exercise.
MAX_MAXIMAL_SPACES = 256


def _slabs(
    s: tuple[int, int, int, int, int, int],
    bx1: int, by1: int, bz1: int, bx2: int, by2: int, bz2: int,
) -> list[tuple[tuple[int, int, int, int, int, int], Space | None]]:
    x1, y1, z1, x2, y2, z2 = s
    out: list[tuple[tuple[int, int, int, int, int, int], Space | None]] = []
    if (nx2 := bx1 if bx1 < x2 else x2) > x1:
        out.append(((x1, y1, z1, nx2, y2, z2), None))
    if x2 > (nx1 := bx2 if bx2 > x1 else x1):
        out.append(((nx1, y1, z1, x2, y2, z2), None))
    if (ny2 := by1 if by1 < y2 else y2) > y1:
        out.append(((x1, y1, z1, x2, ny2, z2), None))
    if y2 > (ny1 := by2 if by2 > y1 else y1):
        out.append(((x1, ny1, z1, x2, y2, z2), None))
    if (nz2 := bz1 if bz1 < z2 else z2) > z1:
        out.append(((x1, y1, z1, x2, y2, nz2), None))
    if z2 > (nz1 := bz2 if bz2 > z1 else z1):
        out.append(((x1, y1, nz1, x2, y2, z2), None))
    return out


def subtract_all(
    spaces: Sequence[Space],
    boxes: Sequence[AxisAlignedBox],
    stats: SearchStats | None = None,
) -> list[Space]:
    # Precondition: `spaces` is containment-free -- every call site passes either a
    # single whole space or this function's own output. A survivor untouched by every
    # carve can therefore neither contain nor be contained by another survivor, and a
    # new slab cannot contain it either (the slab's own parent could not), so only
    # new slabs need the dominance check below: O(new * s) instead of O(s^2).
    #
    # Slabs stay integer extents until they survive dominance filtering; a `Space`
    # is constructed only for a new slab that is kept.
    current: list[tuple[tuple[int, int, int, int, int, int], Space | None]] = [
        ((space.origin.x, space.origin.y, space.origin.z,
          space.origin.x + space.dimensions.length.ticks,
          space.origin.y + space.dimensions.width.ticks,
          space.origin.z + space.dimensions.height.ticks), space)
        for space in spaces
    ]
    for box in boxes:
        if stats is not None:
            stats.space_partitions += len(current)
        bx1, by1, bz1, bx2, by2, bz2 = box.origin.x, box.origin.y, box.origin.z, box.x2, box.y2, box.z2
        carved: list[tuple[tuple[int, int, int, int, int, int], Space | None]] = []
        for entry in current:
            e = entry[0]
            if e[0] < bx2 and e[3] > bx1 and e[1] < by2 and e[4] > by1 and e[2] < bz2 and e[5] > bz1:
                carved.extend(_slabs(e, bx1, by1, bz1, bx2, by2, bz2))
            else:
                carved.append(entry)
        current = carved
    unique: dict[tuple[int, int, int, int, int, int], tuple[tuple[int, int, int, int, int, int], Space | None]] = {}
    for entry in current:
        unique[entry[0]] = entry
    kept = sorted(
        unique.values(),
        key=lambda pair: (
            pair[0][2], pair[0][1], pair[0][0],
            -(pair[0][3] - pair[0][0]) * (pair[0][4] - pair[0][1]) * (pair[0][5] - pair[0][2]),
        ),
    )
    # Without this filter every placement multiplies the space list and the solver
    # degenerates into an exponential scan of overlapping duplicates.
    extents = [pair[0] for pair in kept]
    result: list[Space] = []
    for index, (e, space) in enumerate(kept):
        if space is not None:
            result.append(space)
        elif not _is_contained(extents, index):
            result.append(Space(
                Point(e[0], e[1], e[2]),
                Dimensions(Length(e[3] - e[0]), Length(e[4] - e[1]), Length(e[5] - e[2])),
            ))
    if len(result) > MAX_MAXIMAL_SPACES:
        result = sorted(result, key=lambda s: -s.dimensions.volume)[:MAX_MAXIMAL_SPACES]
        result.sort(key=lambda s: (s.origin.z, s.origin.y, s.origin.x))
    return result


def _is_contained(extents: Sequence[tuple[int, int, int, int, int, int]], index: int) -> bool:
    """Whether another extent contains `extents[index]`, for extents ordered by
    `(z1, y1, x1, -volume)`.

    A containing extent starts at or before `extents[index]` on every axis and has strictly
    larger volume when origins match, so it always appears at a position `< index` with
    `other[2] <= z1` already guaranteed.
    """
    x1, y1, _, x2, y2, z2 = extents[index]
    for position in range(index):
        other = extents[position]
        if other[3] >= x2 and other[4] >= y2 and other[5] >= z2 and other[0] <= x1 and other[1] <= y1:
            return True
    return False


class MaximalSpaceSolver:
    """Maximal free spaces plus the common feasibility engine.

    Candidates are evaluated *at* each space origin. Asking the shared finder for its
    globally best point and then testing whether it happens to equal a space origin
    would reject almost every space, which is why the point set is passed explicitly.
    """

    name = "maximal_spaces"

    def __init__(self, constraints: Sequence[PlacementConstraint] = ()): self.constraints = tuple(constraints)

    def pack_one(self, container, sequence, items, config, stats, deadline):
        state = ContainerState(container, sequence)
        constraints = default_constraints(config, self.constraints)
        spaces = subtract_all(
            [Space(Point(0, 0, 0), container.inner_dimensions)],
            [
                *(box for obstacle in container.obstacles for box in obstacle.boxes),
                *(placement.envelope_box for placement in container.preloaded),
            ],
            stats,
        )
        unplaced: list[ItemInstance] = []
        batches = group_batches(items)
        for position, batch in enumerate(batches):
            # A failed single-item batch never mutates `state`/`spaces` in place --
            # `_choose` only reads them and a rejection is decided before `_extended`/
            # `subtract_all` ever rebind those names -- so only a multi-item batch
            # that can be left half-applied needs the pre-batch snapshot.
            snapshot, saved = (state.copy(), list(spaces)) if len(batch) > 1 else (state, spaces)
            placed = True
            try:
                for item in batch:
                    # An item past a full container reaches no check of its own, so a spent
                    # budget is checked before its node is counted.
                    if deadline.effort_stops():
                        raise TimeLimitReached("effort budget spent")
                    stats.search_nodes_expanded += 1
                    chosen = self._choose(state, spaces, item, config, constraints, stats, deadline)
                    if chosen is None:
                        placed = False
                        break
                    state = _extended(state, item, chosen)
                    spaces = subtract_all(
                        spaces,
                        [AxisAlignedBox(chosen.point, chosen.envelope_dimensions)],
                        stats,
                    )
            except TimeLimitReached:
                pending = tuple(item for later in batches[position:] for item in later)
                return SingleContainerSolution(snapshot, (*unplaced, *pending), False, True)
            if not placed:
                state, spaces = snapshot, saved
                unplaced.extend(batch)
        return SingleContainerSolution(state, tuple(unplaced))

    @staticmethod
    def _choose(state, spaces, item, config, constraints, stats, deadline) -> Candidate | None:
        if not spaces:
            return None
        prepared = _prepare_candidate_search(state, item, config, constraints)
        if prepared is None:
            for _ in spaces:
                deadline.check()
            return None
        for space in spaces:
            deadline.check()
            for candidate in _scan_candidate_points(prepared, (space.origin,), None, stats, deadline):
                if candidate.envelope_dimensions.fits_inside(space.dimensions): return candidate
        return None


@dataclass(frozen=True, slots=True)
class _HomogeneousBlock:
    """A completely filled rectangular lattice of one declared item type."""

    space: Space
    item_id: str
    rotation: Rotation
    physical: Dimensions
    envelope: Dimensions
    nx: int
    ny: int
    nz: int
    count: int
    used_volume: int
    score: tuple

    @property
    def box(self) -> AxisAlignedBox:
        return AxisAlignedBox(
            self.space.origin,
            Dimensions(
                Length(self.nx * self.envelope.length.ticks),
                Length(self.ny * self.envelope.width.ticks),
                Length(self.nz * self.envelope.height.ticks),
            ),
        )


#: Distinct group shapes one block solve remembers. The memo only saves arithmetic, so a
#: full one is simply not added to; the br7 frontier requests meet 770-1240.
_LATTICE_MEMO_LIMIT = 4096


def _lattice(columns: int, rows: int, layers: int, capacity: int) -> tuple[int, int, int, int, int]:
    """One (space, type, rotation) group's `(nx, ny)` enumeration, summarised.

    Returns how many nodes it has and its first largest count in `(nx, ny)` order with
    that count's `(nx, ny, nz)` (all zero when no node has a layer). Its nodes are `nx`
    in `1..columns` and `ny` in `1..min(rows, capacity // nx)`, counted whether or not
    `nz` is positive; `columns` already folds in the capacity. Within a group every key
    field but the lead is equal, and the lead improves strictly with the count in both
    modes (fill and volume are proportional to it), so this first largest count is the
    only node that can win. The answer depends on these four integers alone -- not on
    where the space is or which type fills it -- which is what lets it be memoised.
    O(columns * rows) time, O(1) space.
    """
    nodes = count = best_nx = best_ny = best_nz = 0
    for nx in range(1, columns + 1):
        maximum_ny = min(rows, capacity // nx)
        nodes += maximum_ny
        for ny in range(1, maximum_ny + 1):
            nz = min(layers, capacity // (nx * ny))
            if nz > 0 and nx * ny * nz > count:
                count = nx * ny * nz
                best_nx, best_ny, best_nz = nx, ny, nz
    return nodes, count, best_nx, best_ny, best_nz


class HomogeneousBlockSolver:
    """Pack deterministic, solid single-type blocks into maximal free spaces.

    The ordinary extreme-point solver makes one irrevocable geometric decision per
    instance.  That is deliberately general, but it is a poor search unit for large
    unrestricted carton-loading requests: hundreds of equivalent copies of one SKU
    describe a regular block much more compactly than hundreds of independent nodes.
    This strategy enumerates bounded rectangular lattices, commits the best solid
    block, subtracts its bounding box from the free-space set, and repeats.  It runs
    both cardinality-first and occupied-volume-first orderings and returns the better
    canonical objective vector.

    A block is used only for the plain-box subset no per-placement business rule can
    distinguish, and only when no support is required: a block set on a smaller one
    overhangs it, so the members of its bottom layer report the support they really
    have.  Requests outside that subset fall back to ``ExtremePointSolver`` rather than
    weakening a constraint.  Candidate enumeration is O(B*S*T*R*X*Y) time and O(S+n) space, where
    B is the number of committed blocks, S the capped maximal-space count, T item
    types, R unique rotations, and X/Y the grid extents.  Both the wall-clock/effort
    deadline and ``container_plan_node_limit`` bound the product explicitly.
    """

    name = "homogeneous_blocks"
    order_insensitive = True
    MODES = ("count", "volume")

    def __init__(self, constraints: Sequence[PlacementConstraint] = (), *,
                 modes: tuple[str, ...] = MODES, node_limit: int | None = None):
        self.constraints = tuple(constraints)
        self.modes = modes
        # Every profile but `quality` leaves `container_plan_node_limit` at one, which would
        # stop the lattice enumeration before its first block, so under them the solver
        # carries its own bound (`_node_limit`); the start `fast` and `balanced` add passes it.
        self.node_limit = node_limit

    def pack_one(self, container, sequence, items, config, stats, deadline):
        if not self._supports(container, items, config):
            return ExtremePointSolver(self.constraints).pack_one(
                container, sequence, items, config, stats, deadline
            )
        if (node_limit := self._node_limit(config)) != config.container_plan_node_limit:
            config = replace(config, container_plan_node_limit=node_limit)
        best: SingleContainerSolution | None = None
        # Group enumerations are pure arithmetic, so `balanced`'s second mode and every
        # later round reuse them (see `_lattice`).
        lattices: dict[tuple[int, int, int, int], tuple[int, int, int, int, int]] = {}
        for mode in self.modes:
            if deadline.expired:
                break
            solution = self._pack_mode(
                container, sequence, items, config, stats, deadline, mode, lattices
            )
            if config.profile.value == "quality" and not deadline.expired:
                solution = self._lookahead(
                    container, sequence, items, config, stats, deadline, mode, lattices, solution
                )
            by_volume = _ranks_by_volume(config)
            if best is None or self._solution_key(solution, by_volume) < self._solution_key(best, by_volume):
                best = solution
        # Only the deadline or the effort budget marks the answer as stopped by a limit: the
        # node limit is a search bound, and the answer it leaves is the search's own.
        if best is None:
            return SingleContainerSolution(
                ContainerState(container, sequence), tuple(items), False, deadline.stopped
            )
        return SingleContainerSolution(best.state, best.unpacked, False, deadline.stopped)

    def _node_limit(self, config: PackingConfig) -> int:
        """Lattice nodes one mode may enumerate: the start's own bound, `quality`'s
        `container_plan_node_limit`, or `BLOCK_START_NODE_LIMIT` under any other profile."""
        if self.node_limit is not None:
            return self.node_limit
        if config.profile.value == "quality":
            return config.container_plan_node_limit
        return BLOCK_START_NODE_LIMIT

    def _supports(self, container, items, config) -> bool:
        if (self.constraints or container.obstacles or container.preloaded
                or container.axles is not None or config.minimum_support_ratio > 0
                or container.is_flat_bag or container.deck is not None):
            return False
        if (
            container.tag_limits
            or container.max_stack_density is not None
            or container.void_fill_reserve_ratio > 0
        ):
            return False
        # A quantity's instances share one immutable `Item`, so each is asked once.
        return all(
            item.shape_type is ShapeType.RIGID_CUBOID
            and item.group is None
            and not item.tags
            and not item.incompatible_tags
            and not item.eligible_container_tags
            and item.stackable
            and not item.must_be_on_floor
            and item.max_top_load is None
            and item.max_stacked_items is None
            and item.minimum_support_ratio == 0
            and item.ground_contact_rule in (None, "free")
            and item.nesting_height is None
            and item.stop_index is None
            # Block-on-block contacts would need a second implementation of the
            # stacking-group rule; the general solver already walks every edge.
            and not item.accepts_stacking_groups
            for item in {id(instance.item): instance.item for instance in items}.values()
        )

    @staticmethod
    def _solution_key(solution: SingleContainerSolution, by_volume: bool = False) -> tuple:
        state = solution.state
        signature = tuple(
            (p.instance.id, p.envelope_origin.x, p.envelope_origin.y, p.envelope_origin.z)
            for p in state.placements
        )
        if by_volume:
            return (-state.used_volume_ticks, len(solution.unpacked), state.max_z, signature)
        return (len(solution.unpacked), -state.used_volume_ticks, state.max_z, signature)

    @staticmethod
    def _score(mode, space, space_volume, item_id, rotation, used_volume, nx, ny, nz, count):
        """The key the mode ranks a group's winning block by, smaller first."""
        space_fill_ppm = used_volume * 1_000_000 // space_volume
        if mode == "count":
            lead = (-count, -space_fill_ppm, -used_volume)
        else:
            lead = (-used_volume, -space_fill_ppm, -count)
        return (*lead, space.origin.z, space.origin.y, space.origin.x, item_id, rotation.value,
                nx, ny, nz)

    @classmethod
    def _block(cls, mode, space, space_volume, item_id, rotation, physical, envelope,
               nx, ny, nz, count):
        """A group's winning block with the key the mode ranks it by, smaller first."""
        used_volume = count * physical.volume
        score = cls._score(mode, space, space_volume, item_id, rotation, used_volume, nx, ny, nz, count)
        return _HomogeneousBlock(space, item_id, rotation, physical, envelope,
                                 nx, ny, nz, count, used_volume, score)

    @classmethod
    def _can_lead(cls, mode, last, space, space_volume, item_id, rotation, count, volume,
                  nx, ny, nz):
        """Whether a group's block would rank before `last`, the last kept block's key.

        The same answer as comparing the built block's key, reached field by field so the
        common loser is decided by its first or second field and never has a block or a key
        built: `-count` or `-used_volume` first, then the space fill, then the whole key."""
        used_volume = count * volume
        first = -count if mode == "count" else -used_volume
        if first != last[0]:
            return first < last[0]
        fill = -(used_volume * 1_000_000 // space_volume)
        if fill != last[1]:
            return fill < last[1]
        return cls._score(mode, space, space_volume, item_id, rotation, used_volume,
                          nx, ny, nz, count) < last

    @staticmethod
    def _forms(prototype: ItemInstance, config: PackingConfig) -> tuple[tuple, ...]:
        """Each unique rotation of a type with its envelope extents and physical volume."""
        forms = []
        for rotation, physical in prototype.dimensions.unique_rotations(prototype.item.allowed_rotations):
            envelope = physical.expand(config.clearance) if config.clearance.ticks else physical
            forms.append((rotation, physical, envelope, envelope.length.ticks,
                          envelope.width.ticks, envelope.height.ticks, physical.volume))
        return tuple(forms)

    @staticmethod
    def _capacity(container: Container, state: ContainerState, available: list[ItemInstance]) -> int:
        """How many of a type one block may still take: stock, item limit and payload."""
        capacity = len(available)
        if container.max_items is not None:
            capacity = min(capacity, container.max_items - state.placement_count)
        weight = available[0].weight.ticks
        if container.max_payload is not None and weight > 0:
            capacity = min(capacity, (container.max_payload.ticks - state.payload_ticks) // weight)
        return capacity

    def _pack_mode(self, container, sequence, items, config, stats, deadline, mode, lattices):
        state = ContainerState(container, sequence)
        spaces = [Space(Point(0, 0, 0), container.inner_dimensions)]
        remaining: dict[str, list[ItemInstance]] = {}
        for instance in items:
            remaining.setdefault(instance.item.id, []).append(instance)
        forms = {item_id: self._forms(available[0], config) for item_id, available in remaining.items()}
        solution, _, reached = self._complete(
            container, state, spaces, remaining, forms, config, stats, deadline, mode,
            lattices, 0,
        )
        return SingleContainerSolution(
            solution.state, solution.unpacked, False, reached or deadline.stopped
        )

    def _complete(self, container, state, spaces, remaining, forms, config, stats, deadline,
                  mode, lattices, nodes):
        """Commit each round's leading block until nothing more fits; mutates its inputs.

        Returns the solution, the mode's node count after it, and whether a limit stopped
        it (a stopped round commits nothing)."""
        reached = False
        while spaces and any(remaining.values()):
            leading, nodes, reached = self._leading_blocks(
                container, state, spaces, remaining, forms, config, stats, deadline, mode,
                lattices, nodes, 1,
            )
            if not leading or reached:
                break
            if not self._commit(state, leading[0], remaining, config, stats, deadline):
                reached = True
                break
            spaces = subtract_all(spaces, [leading[0].box], stats)
        unpacked = tuple(
            instance
            for item_id in sorted(remaining)
            for instance in remaining[item_id]
        )
        return SingleContainerSolution(state, unpacked, False, reached), nodes, reached

    def _lookahead(self, container, sequence, items, config, stats, deadline, mode, lattices,
                   greedy):
        """`greedy`, or a better answer from completing each round's leading blocks.

        Each round ranks its `BLOCK_LOOKAHEAD_WIDTH` leading blocks, completes each one
        greedily on a copy, and commits the block whose completion ranks best. The greedy
        answer is the first completion, so the result is never worse than it. The round's
        first block is the greedy choice after the block committed last, so its completion is
        the one already known and is not recomputed -- unless the greedy pass was stopped by
        `container_plan_node_limit`, when the first round completes it under the lookahead's
        larger budget. The work is counted against its own
        budget of `BLOCK_LOOKAHEAD_NODE_FACTOR * container_plan_node_limit` lattice nodes;
        when that runs out the best completion so far stands, and only the deadline or the
        effort budget marks the answer as stopped by a limit.
        """
        budget = replace(config, container_plan_node_limit=(
            config.container_plan_node_limit * BLOCK_LOOKAHEAD_NODE_FACTOR))
        by_volume = _ranks_by_volume(config)
        state = ContainerState(container, sequence)
        spaces = [Space(Point(0, 0, 0), container.inner_dimensions)]
        remaining: dict[str, list[ItemInstance]] = {}
        for instance in items:
            remaining.setdefault(instance.item.id, []).append(instance)
        forms = {item_id: self._forms(available[0], config) for item_id, available in remaining.items()}
        best, best_key = greedy, self._solution_key(greedy, by_volume)
        known: SingleContainerSolution | None = None if greedy.time_limit_reached else greedy
        nodes = 0
        while spaces and any(remaining.values()):
            leading, nodes, reached = self._leading_blocks(
                container, state, spaces, remaining, forms, budget, stats, deadline, mode,
                lattices, nodes, BLOCK_LOOKAHEAD_WIDTH,
            )
            if not leading or reached:
                break
            chosen: tuple[tuple, SingleContainerSolution, _HomogeneousBlock] | None = (
                None if known is None else (self._solution_key(known, by_volume), known, leading[0])
            )
            for block in leading if known is None else leading[1:]:
                trial, nodes, reached = self._completion(
                    container, state, spaces, remaining, forms, budget, stats, deadline, mode,
                    lattices, nodes, block,
                )
                if reached:
                    break
                trial_key = self._solution_key(trial, by_volume)
                if chosen is None or trial_key < chosen[0]:
                    chosen = (trial_key, trial, block)
            if reached or chosen is None:
                break
            chosen_key, known, block = chosen
            if chosen_key < best_key:
                best, best_key = known, chosen_key
            if not self._commit(state, block, remaining, config, stats, deadline):
                break
            spaces = subtract_all(spaces, [block.box], stats)
        return SingleContainerSolution(
            best.state, best.unpacked, False, best.time_limit_reached or deadline.stopped
        )

    def _completion(self, container, state, spaces, remaining, forms, config, stats, deadline,
                    mode, lattices, nodes, block):
        """The greedy completion after committing `block`, on copies of the round's state."""
        trial_state = state.copy()
        trial_remaining = {item_id: list(available) for item_id, available in remaining.items()}
        if not self._commit(trial_state, block, trial_remaining, config, stats, deadline):
            return None, nodes, True
        return self._complete(
            container, trial_state, subtract_all(spaces, [block.box], stats), trial_remaining,
            forms, config, stats, deadline, mode, lattices, nodes,
        )

    def _leading_blocks(self, container, state, spaces, remaining, forms, config, stats, deadline,
                        mode, lattices, nodes, leaders):
        """One round's `leaders` leading blocks, best first, the mode's node count after them,
        and whether a limit stopped the round (which then commits nothing)."""
        node_limit = config.container_plan_node_limit
        node_ceiling = deadline._search_node_ceiling(stats)
        leading: list[_HomogeneousBlock] = []
        # Capacity reads only the committed state, so it is fixed for the whole round.
        types = []
        for item_id in sorted(remaining):
            if remaining[item_id] and (capacity := self._capacity(container, state, remaining[item_id])) > 0:
                types.append((item_id, capacity, forms[item_id]))
        for space in spaces:
            space_dimensions = space.dimensions
            length = space_dimensions.length.ticks
            width = space_dimensions.width.ticks
            height = space_dimensions.height.ticks
            space_volume = space_dimensions.volume
            for item_id, capacity, type_forms in types:
                for rotation, physical, envelope, step_x, step_y, step_z, volume in type_forms:
                    columns = min(length // step_x, capacity)
                    rows = width // step_y
                    if not columns or not rows:
                        continue
                    # The group's nodes are counted at once, so the stop that the per-node
                    # loop made is reproduced here: its first node polls the deadline as
                    # that loop did, and a counted limit falling inside the group is
                    # charged exactly the nodes that loop would have expanded before
                    # stopping. Only a wall-clock expiry inside a group is seen at the next
                    # group instead, and any stop discards the whole round anyway.
                    if nodes >= node_limit or deadline.expired:
                        return leading, nodes, True
                    key = (columns, rows, height // step_z, capacity)
                    lattice = lattices.get(key)
                    if lattice is None:
                        lattice = _lattice(*key)
                        if len(lattices) < _LATTICE_MEMO_LIMIT:
                            lattices[key] = lattice
                    group_nodes, count, nx, ny, nz = lattice
                    budget = node_limit - nodes
                    if node_ceiling is not None:
                        budget = min(budget, node_ceiling - stats.search_nodes_expanded)
                    if group_nodes > budget:
                        stats.search_nodes_expanded += budget
                        deadline.effort_stops()
                        return leading, nodes + budget, True
                    nodes += group_nodes
                    stats.search_nodes_expanded += group_nodes
                    if not count:
                        continue
                    if len(leading) == leaders and not self._can_lead(
                        mode, leading[-1].score, space, space_volume, item_id, rotation,
                        count, volume, nx, ny, nz,
                    ):
                        continue
                    block = self._block(
                        mode, space, space_volume, item_id, rotation, physical,
                        envelope, nx, ny, nz, count,
                    )
                    leading.append(block)
                    leading.sort(key=lambda kept: kept.score)
                    del leading[leaders:]
        return leading, nodes, False

    def _commit(self, state, best, remaining, config, stats, deadline) -> bool:
        """Place the chosen block's members, bottom layer first; `False` when the budget stopped it.

        Each member is one counted candidate and placement. When the effort budget has room
        for fewer than the whole block, the members it has room for are placed, the budget
        records the stop, and the search ends here: a counter never passes its limit.
        Members go x fastest, then y, then z, so a layer is filled before the one above it and
        a member above the bottom layer rests on the member beneath it."""
        members = best.count
        attempt_ceiling, candidate_ceiling = deadline.placement_ceilings(stats)
        if attempt_ceiling is not None:
            members = min(members, attempt_ceiling - stats.placements_attempted)
        if candidate_ceiling is not None:
            members = min(members, candidate_ceiling - stats.candidates_evaluated)
        members = max(0, members)
        chosen = remaining[best.item_id][:members]
        del remaining[best.item_id][:members]
        clearance = config.clearance.ticks
        per_layer = best.nx * best.ny
        dx = best.envelope.length.ticks
        dy = best.envelope.width.ticks
        dz = best.envelope.height.ticks
        base_z = best.space.origin.z
        base_area = best.envelope.base_area
        supporters: list[tuple[int, int, int, int]] = []
        if base_z > 0 and members > 0:
            bx1 = best.space.origin.x
            by1 = best.space.origin.y
            bx2 = bx1 + best.nx * dx
            by2 = by1 + best.ny * dy
            for existing in state.placements:
                e_origin = existing.envelope_origin
                e_dims = existing.envelope_dimensions
                if e_origin.z + e_dims.height.ticks != base_z:
                    continue
                ox1 = e_origin.x
                ox2 = ox1 + e_dims.length.ticks
                if ox2 <= bx1 or ox1 >= bx2:
                    continue
                oy1 = e_origin.y
                oy2 = oy1 + e_dims.width.ticks
                if oy2 <= by1 or oy1 >= by2:
                    continue
                supporters.append((ox1, oy1, ox2, oy2))
        for index in range(members):
            x, y, z = index % best.nx, (index // best.nx) % best.ny, index // per_layer
            px1 = best.space.origin.x + x * dx
            py1 = best.space.origin.y + y * dy
            pz1 = base_z + z * dz
            point = Point(px1, py1, pz1)
            position = Point(px1 + clearance, py1 + clearance, pz1 + clearance)
            if z == 0 and base_z > 0:
                px2 = px1 + dx
                py2 = py1 + dy
                area = 0
                for ox1, oy1, ox2, oy2 in supporters:
                    ix = (px2 if px2 < ox2 else ox2) - (px1 if px1 > ox1 else ox1)
                    if ix <= 0:
                        continue
                    iy = (py2 if py2 < oy2 else oy2) - (py1 if py1 > oy1 else oy1)
                    if iy > 0:
                        area += ix * iy
                support_ratio = area / base_area
            else:
                support_ratio = 1.0
            state.add_direct(
                Placement(
                    chosen[index], position, best.rotation, best.physical, point, best.envelope,
                    # Above its bottom layer a member rests on an identical footprint; the
                    # bottom layer rests on whatever is there.
                    support_ratio,
                )
            )
            stats.candidates_evaluated += 1
            stats.placements_attempted += 1
        if members < best.count:
            deadline.effort_stops()
            return False
        return True


class BlockBeamSolver:
    """Beam search over single-type blocks, the start `BLOCK_BEAM_START` adds.

    `block_beam.BlockBeamSearch` chooses the blocks on integers; this class counts its nodes
    against the budget and sets the members through `HomogeneousBlockSolver`, whose scope it
    shares. `max_nodes` bounds each container, so an effort budget is not spent on the first
    one alone; the clock is a safety cutoff, and a search it stops still returns its best
    load. Not a name a caller may pass, so it is not in `SOLVER_FACTORIES`.
    """

    name = "block_beam"
    order_insensitive = True

    def __init__(self, max_nodes: int):
        self.max_nodes = max_nodes
        self._blocks = HomogeneousBlockSolver()

    def supports(self, container: Container, items: Sequence[ItemInstance], config: PackingConfig) -> bool:
        return self._blocks._supports(container, items, config)

    def pack_one(self, container, sequence, items, config, stats, deadline):
        remaining: dict[str, list[ItemInstance]] = {}
        for instance in items:
            remaining.setdefault(instance.item.id, []).append(instance)
        item_ids = sorted(remaining)
        forms = [self._blocks._forms(remaining[item_id][0], config) for item_id in item_ids]
        state = ContainerState(container, sequence)
        node_ceiling = stats.search_nodes_expanded + self.max_nodes

        def spend() -> bool:
            if deadline.expired or stats.search_nodes_expanded >= node_ceiling:
                return False
            stats.search_nodes_expanded += 1
            return True

        inner = container.inner_dimensions
        # Rank only loads the remaining placement and candidate budgets can commit.
        attempts, candidates = deadline.placement_ceilings(stats)
        limits = [container.max_items]
        if attempts is not None:
            limits.append(attempts - stats.placements_attempted)
        if candidates is not None:
            limits.append(candidates - stats.candidates_evaluated)
        blocks = block_beam.BlockBeamSearch(
            (inner.length.ticks, inner.width.ticks, inner.height.ticks),
            [
                block_beam.BlockType(
                    tuple((step_x, step_y, step_z) for _, _, _, step_x, step_y, step_z, _ in type_forms),
                    type_forms[0][6], remaining[item_id][0].weight.ticks, len(remaining[item_id]),
                )
                for item_id, type_forms in zip(item_ids, forms)
            ],
            max_pieces=min((limit for limit in limits if limit is not None), default=None),
            max_weight=None if container.max_payload is None else container.max_payload.ticks,
            by_volume=_ranks_by_volume(config),
            spend=spend,
        ).run()
        # Lowest first, so a block finds everything it rests on already set.
        for block in sorted(blocks, key=lambda block: (block.box[2], block.box[1], block.box[0])):
            item_id = item_ids[block.type_index]
            rotation, physical, envelope, *_, volume = forms[block.type_index][block.form_index]
            nx, ny, nz = block.counts
            x1, y1, z1, x2, y2, z2 = block.box
            count = nx * ny * nz
            lattice = _HomogeneousBlock(
                Space(Point(x1, y1, z1), Dimensions(Length(x2 - x1), Length(y2 - y1), Length(z2 - z1))),
                item_id, rotation, physical, envelope, nx, ny, nz, count, count * volume, (),
            )
            if not self._blocks._commit(state, lattice, remaining, config, stats, deadline):
                break
        unpacked = tuple(instance for item_id in item_ids for instance in remaining[item_id])
        if unpacked and (stats.placements_attempted == attempts or stats.candidates_evaluated == candidates):
            deadline.effort_stops()
        return SingleContainerSolution(state, unpacked, False, deadline.stopped)


def _placed_volume(state: ContainerState) -> int:
    return sum(p.dimensions.volume for p in state.placements)


def _is_better_state_values(
    candidate_count: int,
    candidate_volume: int,
    incumbent_count: int,
    incumbent_volume: int,
) -> bool:
    if candidate_count != incumbent_count:
        return candidate_count > incumbent_count
    return candidate_volume > incumbent_volume


def is_better_container_state(candidate: ContainerState, incumbent: ContainerState) -> bool:
    """True if `candidate` should replace `incumbent` as a best-so-far.

    More items placed always wins; among equal counts, higher placed volume wins.
    Without the second key, `ExactSmallSolver`'s branch-and-bound never looked past item
    count at all, so a longer-running search reaching an equal-count-but-worse-arranged
    state later in traversal order would silently replace a better-arranged one found
    earlier -- how more search time made the chosen packing *worse* under the outer
    objective despite placing no fewer items. The two extra keys the outer
    scorer cares about (unused volume, stack height) were never considered here at all.
    """
    return _is_better_state_values(
        len(candidate.placements),
        _placed_volume(candidate),
        len(incumbent.placements),
        _placed_volume(incumbent),
    )


class ExactSmallSolver:
    """Depth-first branch and bound over whole group batches.

    The search is exact only for the discrete candidate model and item-count objective;
    it deliberately does not publish a global optimality claim.
    """

    name = "exact_small"

    def __init__(self, constraints: Sequence[PlacementConstraint] = ()): self.constraints = tuple(constraints)

    def pack_one(self, container, sequence, items, config, stats, deadline):
        if len(items) > config.exact_item_limit: raise ValueError("exact-small item limit exceeded")
        constraints = default_constraints(config, self.constraints)
        batches = group_batches(items)
        batch_volumes = tuple(
            sum(item.dimensions.volume for item in batch) for batch in batches
        )
        suffix_volumes = [0] * (len(batches) + 1)
        for index in range(len(batches) - 1, -1, -1):
            suffix_volumes[index] = batch_volumes[index] + suffix_volumes[index + 1]
        best = ContainerState(container, sequence)
        best_volume = 0
        by_volume = _ranks_by_volume(config)

        def state_rank(state: ContainerState, state_volume: int) -> tuple[int, ...]:
            """The exact solver's incumbent order for this one container.

            Landed cost precedes unused volume in the public objective. A promotional
            bracket may make a heavier equal-count subset cheaper, so the historical
            count/volume rank was wrong for this objective (second review).
            `maximum_volume` fills volume before it counts pieces, so there the two swap.
            """
            count = len(state.placements)
            if by_volume:
                return (-state_volume, -count)
            if config.objective != "lowest_landed_cost":
                return (-count, -state_volume)
            billed_ticks = max(container.tare_weight.ticks + state.payload_ticks,
                               _billed_dimensional_weight(state, config))
            table = container.rate_table
            charge = None if table is None else table.charge_minor_or_none(_grams(billed_ticks))
            return (-count, UNPRICEABLE_MINOR if charge is None else charge, -state_volume)

        best_rank = state_rank(best, best_volume)

        def dfs(index: int, state: ContainerState, reachable: int, state_volume: int) -> None:
            nonlocal best, best_volume, best_rank
            if deadline.expired:
                return
            stats.search_nodes_expanded += 1
            state_count = len(state.placements)
            candidate_rank = state_rank(state, state_volume)
            if candidate_rank < best_rank:
                best = state
                best_volume = state_volume
                best_rank = candidate_rank
            if index >= len(batches): return
            potential_count = state_count + reachable
            best_count = len(best.placements)
            if by_volume:
                # Fewer pieces can still be more volume, so only the volume bound cuts;
                # an equal bound wins only on a strictly larger count.
                reachable_volume = state_volume + suffix_volumes[index]
                if reachable_volume < best_volume or (
                        reachable_volume == best_volume and potential_count <= best_count):
                    return
            elif potential_count < best_count:
                return
            elif (config.objective != "lowest_landed_cost"
                    and potential_count == best_count
                    and state_volume + suffix_volumes[index] <= best_volume):
                return
            batch = batches[index]
            remaining = reachable - len(batch)
            for child in _place_batch(state, batch, config, constraints, stats, deadline, None):
                dfs(index + 1, child, remaining, state_volume + batch_volumes[index])
                if len(best.placements) == len(items) or deadline.expired: return
            dfs(index + 1, state, remaining, state_volume)

        try:
            dfs(0, ContainerState(container, sequence), len(items), 0)
        except TimeLimitReached:
            # `dfs` itself only ever backs out gracefully via `deadline.expired`, but
            # `_place_batch` -> `find_candidates` still checks the same deadline with
            # the raising `deadline.check()`, and nothing between there and here caught
            # it. Left unguarded, a deadline that expires mid-scan discards `best`
            # entirely (a local variable, lost with the unwound stack) rather than
            # keeping whatever was already found -- the exact mechanism the lattice proof gate
            # describes, just one call deeper than the `is_better_container_state` fix
            # above addresses: a *longer* budget that reaches this point instead of
            # completing first returns nothing, which reads as the search getting
            # worse with more time. Swallowing it here restores the invariant that more
            # search time can only add to `best`, never erase it.
            pass
        packed = {p.instance.id for p in best.placements}
        # This search proves only the maximum number of items reachable through the
        # generated discrete candidate points. It stops after the first full packing
        # and does not minimize the remaining keys of the public objective vector, so
        # it must not advertise global optimality.
        return SingleContainerSolution(
            best,
            tuple(i for i in items if i.id not in packed),
            False,
            deadline.stopped,
        )


@dataclass(frozen=True, slots=True)
class RawSolution:
    solver_name: str
    containers: tuple[PackedContainer, ...]
    unpacked: tuple[UnpackedItem, ...]
    stats: SearchStats
    time_limit_reached: bool = False
    effort_limit_reached: bool = False
    exhaustive: bool = False


@dataclass(frozen=True, slots=True)
class PortfolioRun:
    solutions: tuple[RawSolution, ...]
    starts: tuple[StartRecord, ...]

    def __iter__(self):
        return iter(self.solutions)

    def __len__(self):
        return len(self.solutions)

    def __getitem__(self, index):
        return self.solutions[index]


class DeterministicRandom:
    """Seeded linear congruential generator.

    Only the high bits are published: the low bits of a power-of-two modulus have
    tiny periods, and `next_int` is called with very small bounds by the shuffle.
    Draws outside the largest whole multiple of `upper` are rejected so the result
    carries no modulo bias.
    """

    MODULUS = 1 << 31
    MULTIPLIER = 1_103_515_245
    INCREMENT = 12_345
    DRAW_LIMIT = 1 << 32

    def __init__(self, seed: int): self.state = seed % self.MODULUS

    def _bits(self) -> int:
        self.state = (self.MULTIPLIER * self.state + self.INCREMENT) % self.MODULUS
        return self.state >> 15

    def next_int(self, upper: int) -> int:
        if upper <= 1: return 0
        bound = self.DRAW_LIMIT - (self.DRAW_LIMIT % upper)
        while True:
            draw = self._bits() * 65536 + self._bits()
            if draw < bound: return draw % upper

    def shuffled(self, values):
        out = list(values)
        for index in range(len(out) - 1, 0, -1):
            other = self.next_int(index + 1)
            out[index], out[other] = out[other], out[index]
        return out


def _with_top_loads(placements: Sequence[Placement]) -> tuple[Placement, ...]:
    loads = top_loads(load_units(placements))
    return tuple(
        Placement(p.instance, p.position, p.rotation, p.dimensions, p.envelope_origin,
                  p.envelope_dimensions, p.support_ratio, Weight(load), p.fixed)
        for p, load in zip(placements, loads)
    )


def _fits_alone(container: Container, dimensions: Dimensions) -> bool:
    """Whether one box of these dimensions fits this container empty: the frame, and for a
    bag the girth rule too, so a bag too thin for an item proves it unplaceable."""
    girth = container.girth
    if girth is not None:
        return fits_alone(container.inner_dimensions, dimensions, girth)
    return dimensions.fits_inside(container.inner_dimensions)


def _billed_dimensional_weight(state: ContainerState, config: PackingConfig) -> int:
    """The dimensional weight, in weight ticks, a carrier bills for this container as filled.

    A flat bag is billed on its running extents, the parcel a carrier measures; an empty bag
    has no parcel yet and bills nothing by volume. A pallet is billed at the footprint its load
    reached. A rigid container is billed on its declared outer size, else its inner size. O(1)
    but for a pallet, O(p).
    """
    container = state.container
    if container.is_flat_bag:
        if not state.placements:
            return 0
        dimensions = as_dimensions((state.max_x, state.max_y, state.max_z))
    elif container.deck is not None:
        # A pallet is billed at the footprint its load reached. O(p): the state
        # tracks no lowest corner, and pallets are deck-first trials of few boxes each.
        dimensions = pallet_billed(container, container.deck, (p.envelope_box for p in state.placements))
    else:
        dimensions = container.outer_dimensions or container.inner_dimensions
    return dimensional_weight(
        dimensions,
        config.dimensional_weight_divisor,
        config.dimensional_weight_length_unit,
        config.dimensional_weight_weight_unit,
    ).ticks


def _used_volume_with_current_loads(placements: Sequence[Placement]) -> int:
    """Physical volume after this scene's support loads have been propagated.

    Compression makes appending one placement non-local: a new upper item changes the
    occupied height of existing supports. The rigid-item path keeps its O(1) delta; this
    composite path rebuilds the support graph and nesting total in
    O(n log n + q + e) time and O(n + e) graph space, where q is broad-phase work and e
    is the contact-edge count; both become O(n^2) in a physically dense worst case. This
    is the bound of one refresh, not one solve. The whole-solve sum over candidates and
    search nodes is stated in docs/ALGORITHMS-AND-COMPLEXITY.md.
    """
    return nesting_used_volume(_with_top_loads(placements))


def _fabricated(declared: Container, one: SingleContainerSolution,
                rung: "made_to_measure.Triple | None" = None) -> SingleContainerSolution:
    """A rung trial as the box cut for it: the achieved extent of its placements, envelope
    far faces with clearance, rounded up onto the machine grid (D14); or, given `rung`, the
    rung itself, which is already on the grid. O(p)."""
    state = one.state.copy()
    achieved = (0, 0, 0)
    for placement in state.placements:
        box = placement.envelope_box
        achieved = (max(achieved[0], box.x2), max(achieved[1], box.y2), max(achieved[2], box.z2))
    state.container = made_to_measure.fabricate(declared, achieved if rung is None else rung)
    return replace(one, state=state, exhaustive=False, dominant_lattice=False)


def _moved(frame: Container, one: SingleContainerSolution, dx: int, dy: int) -> SingleContainerSolution:
    """A trial's whole load moved by `(dx, dy)` on the frame, rebuilt so the state's points and
    index describe the frame. Relative geometry is unchanged, so only a floor placement's
    support -- its overlap with the deck -- is measured again. O(p) adds."""
    state = ContainerState(frame, one.state.sequence)
    for placement in one.state.placements:
        moved = replace(placement, position=_shifted(placement.position, dx, dy),
                        envelope_origin=_shifted(placement.envelope_origin, dx, dy))
        if moved.envelope_origin.z == 0:
            moved = replace(moved, support_ratio=floor_support_ratio(frame.deck, moved.envelope_box))
        state.add(moved)
    return replace(one, state=state, dominant_lattice=False)


def _seated(frame: Container, one: SingleContainerSolution, config: PackingConfig) -> SingleContainerSolution:
    """A frame trial moved to the least overhang (`centring_offset`), kept where the solver
    left it if the move would leave a floor placement short of support. O(p)."""
    dx, dy = centring_offset(frame.deck, (placement.envelope_box for placement in one.state.placements))
    if dx == 0 and dy == 0:
        return one
    seated = _moved(frame, one, dx, dy)
    support = SupportConstraint(config.minimum_support_ratio)
    for placement in seated.state.placements:
        if placement.envelope_origin.z:
            continue
        context = ConstraintContext(frame, (), placement.instance, placement.envelope_origin, placement.rotation,
                                    placement.dimensions, placement.envelope_dimensions)
        if not support.evaluate(context).allowed:
            return one
    return seated


def _shifted(point: Point, dx: int, dy: int) -> Point:
    return Point(point.x + dx, point.y + dy, point.z)


def _keeps_reserve(state: ContainerState) -> bool:
    """Whether a fabricated box keeps its void-fill reserve. The reserve is a share of
    the box that ships, so a box cut tight to its load can break a reserve the rung kept: the
    trial then cuts the rung itself, on the grid by construction and solved under its reserve."""
    container = state.container
    return container.void_fill_reserve_ratio == 0 or state.used_volume_ticks <= usable_volume(container)


class DefaultContainerSelector:
    """Prefers the container that holds the most items, then the cheapest, then the tightest."""

    def score(self, container: Container, solution: SingleContainerSolution) -> tuple:
        state = solution.state
        used = state.used_volume_ticks
        return (-state.placement_count, container.cost_minor, container.inner_dimensions.volume - used, container.id)


@dataclass(slots=True)
class _ContainerPlan:
    packed: tuple[PackedContainer, ...]
    remaining: tuple[ItemInstance, ...]
    inventory: dict[str, int | None]
    sequences: dict[str, int]
    exhaustive: bool = True
    dominant_lattice: bool = True


def _runs_greedy(order_name: str) -> bool:
    """Whether a start keeps one candidate per item: the greedy orderings and their
    late-type neighbourhoods. A `:beam` refinement of a winning neighbourhood still
    carries `:late_` in its name, yet it is the one start meant to search wide."""
    if order_name.endswith(":beam"):
        return False
    return order_name.endswith(":greedy") or ":late_" in order_name


#: Beam width and candidates per item for the `best:beam` refinement of a winning late-type
#: ordering (`...:late_<type>:beam`). Since that refinement searches wide, and at the
#: profile's 16 it cost 5-25 s and about 33 MB per request without changing the final answer
#: on any of the 43 OR-Library instances (of 67) that reach it; at 4 the answer is identical
#: on 43/43 for 21% of the time (98 s against 472 s), and the br5 `quality` frontier went from
#: 49.4 s back to 30.8 s against 1.5.0's 26.4 s. Other refinements keep the profile's width.
LATE_TYPE_REFINEMENT_WIDTH = 4


def _start_config(order_name: str, config: PackingConfig, solver: object = None) -> PackingConfig:
    """The configuration one portfolio start searches with."""
    if ((_is_added_block_start(solver) or isinstance(solver, BlockBeamSolver))
            and config.profile.value == "quality"):
        # One plan, as `balanced` runs it by default: this start is there to be cheap, and a
        # beam over container plans made it cost ten times the lattice it follows.
        return replace(config, container_plan_beam_width=1, container_plan_node_limit=1)
    if _runs_greedy(order_name):
        return replace(
            config,
            max_candidates_per_item=1,
            container_plan_beam_width=1,
            container_plan_node_limit=1,
        )
    if order_name.endswith(":beam") and ":late_" in order_name:
        return replace(
            config,
            max_candidates_per_item=min(config.max_candidates_per_item, LATE_TYPE_REFINEMENT_WIDTH),
            container_plan_beam_width=min(config.container_plan_beam_width, LATE_TYPE_REFINEMENT_WIDTH),
        )
    return config


#: Leading blocks the `quality` block lookahead completes in each round. Four
#: improved 71 of 73 BR answers and worsened none at 12% more Python CPU; two improved 60 at
#: 6%, eight 72 at 24% (docs/PERFORMANCE-PRACTICE.md).
BLOCK_LOOKAHEAD_WIDTH = 4
#: The lookahead's lattice-node budget per mode, as a multiple of `container_plan_node_limit`.
#: The largest BR7 instance measured needed 47 times the `quality` default.
BLOCK_LOOKAHEAD_NODE_FACTOR = 64

#: Lattice nodes the block start added to `fast` and `balanced` may enumerate per mode --
#: the bound `quality` gives the same solver through `container_plan_node_limit`.
BLOCK_START_NODE_LIMIT = 100_000

#: The most `items x containers` a block start after a complete lattice may scan. Every
#: container a start opens walks the items still left, so 10,000 items at six a box cost
#: seconds in some engines; past this the lattice's own answer stands rather than spending the deadline.
BLOCK_START_SCAN_LIMIT = 2_000_000

#: Whether the `quality` profile, and `balanced` under `maximum_volume`, also start
#: `BlockBeamSolver`. Off: an experiment with no key in the request, because switching it on
#: moves answers and has to land in every engine at once.
BLOCK_BEAM_START = False
#: Search nodes one container's block beam may spend. On the eleven
#: BR instances 3 000 load 94.8 % of the volume on average, 10 000 95.5 % and 30 000 95.7 %.
BLOCK_BEAM_NODE_LIMIT = 10_000
#: The same under `balanced`, which is chosen for its speed: on 80 BR instances not used to
#: build the search, a tenth of the nodes keeps 84 % of the volume it adds.
BALANCED_BLOCK_BEAM_NODE_LIMIT = 1_000

#: Container types a round of finishing an order may try.
FINISHING_TYPES = 8

#: Solver names a caller may pass in `PackingConfig.solvers`, in the order they will run.
SOLVER_FACTORIES = {
    "grid": lambda constraints: GridSolver(),
    "extreme_points": lambda constraints: ExtremePointSolver(constraints),
    "homogeneous_blocks": lambda constraints: HomogeneousBlockSolver(constraints),
    "layer": lambda constraints: LayerSolver(constraints),
    "maximal_spaces": lambda constraints: MaximalSpaceSolver(constraints),
    "exact_small": lambda constraints: ExactSmallSolver(constraints),
}


class UnknownSolverError(ValueError):
    """`PackingConfig.solvers` named a solver this library does not implement."""


def _run_concurrent_start(solver, order, containers, config, container_selector, effort_budget, absolute_deadline_ns, preloaded=()):
    """One portfolio start's worker body, run in its own process.

    Module-level, not a bound method, so `ProcessPoolExecutor` can pickle it
    without pulling in the whole orchestrator (custom constraints/orders/solvers
    are never on this path -- see `SolverOrchestrator._eligible_for_concurrent_execution`).
    A throwaway `SolverOrchestrator` carrying only the (picklable, stateless by
    construction here) container selector is enough to reach `_across_containers`;
    everything else this start needs -- its own `SearchStats`, its own
    `ContainerState`s, its own view of the shared deadline -- is built fresh
    inside this process and never touches any other worker's state.
    """
    stats = SearchStats()
    budget = Deadline.until(absolute_deadline_ns)
    if effort_budget is not None:
        budget = budget.with_effort(effort_budget, stats)
    orchestrator = SolverOrchestrator(container_selector=container_selector)
    packed, unpacked, exhaustive, reached, dominant_lattice = orchestrator._across_containers(
        solver, order, containers, config, stats, budget, preloaded
    )
    return packed, unpacked, exhaustive, reached, dominant_lattice, stats, budget.effort_stopped


def _slice_weights(starts: Sequence[tuple]) -> list[int]:
    """Each start's weight in the time slicing. The late-type neighbourhoods are greedy re-runs
    of one order, so together they weigh one start: with T of them, each weighs 1 and every
    other start T. Without neighbourhoods every start weighs 1, the even share it always had.
    Otherwise twenty item types would halve every other start's time, the first start's
    lattice included (1.9.0 release frontier, br7 `quality`)."""
    neighbourhoods = sum(1 for _, name, _ in starts if name.startswith("neighborhood:"))
    if neighbourhoods == 0:
        return [1] * len(starts)
    return [1 if name.startswith("neighborhood:") else neighbourhoods for _, name, _ in starts]


def _projected_cost_can_beat(packed: Sequence[PackedContainer], containers: Sequence[Container]) -> bool:
    """Whether the projected-cost greedy plan could cost less than `packed`.

    Not when every type costs the same: the projected cost then orders trials as the pieces
    they seat do, so the plan would be the same. Not when `packed` already costs no more than
    the cheapest type, since any plan opens at least one container. O(c + p).
    """
    costs = {container.cost_minor for container in containers}
    # A made-to-measure box is priced as fabricated, so its trials differ in cost.
    if len(costs) < 2 and all(container.made_to_measure is None for container in containers):
        return False
    return sum(container.container.cost_minor for container in packed) > min(costs)


def _runs_unsliced(solver: object) -> bool:
    """Whether a start runs on all the time left rather than its share of it.

    The block solver's lattice is cheap in counted work and is often the whole answer: on
    br7-20 `quality` it alone places all 120 items, in about a quarter of the candidates one
    extreme-point start evaluates. Its even share of a 20 s limit is about one second, which a
    loaded host does not give it, so the answer lost items to the machine's load. Run to its
    end it finishes, and the starts after it share what it leaves. Under an effort budget every
    start already gets all that is left, so no budgeted answer changes. O(1).
    """
    return getattr(solver, "name", "") == "homogeneous_blocks"


def _is_added_block_start(solver: object) -> bool:
    """Whether a start is the block start the portfolio adds (`_block_start`), which carries
    its own node bound, rather than one the profile or the caller named. O(1)."""
    return getattr(solver, "node_limit", None) is not None


def _lattice_settles(solution: RawSolution, config: PackingConfig,
                     objective_bound: "tuple[int, ...] | None") -> bool:
    """Whether the search ends at a complete lattice answer.

    It does where the score attains the request's lower bound on every position that decides
    what is shipped and what it costs. The two geometric tie-breaks after them, unused volume
    and stack height, are not asked: no search runs for those alone. Without a bound nothing is
    proven. It also ends where the block start would scan past `BLOCK_START_SCAN_LIMIT`, which
    settles the time and not the question. `O(n + c)`, the cost of scoring the answer.
    """
    placed = sum(container.placement_count for container in solution.containers)
    if placed * len(solution.containers) > BLOCK_START_SCAN_LIMIT:
        return True
    if objective_bound is None:
        return False
    from .extensions import resolve_objective_scorer
    score = resolve_objective_scorer(config.objective, config).score(solution)
    return all(
        achieved <= least
        for position, achieved, least in zip(OBJECTIVE_ORDERS[config.objective], score, objective_bound)
        if position not in GEOMETRIC_TIE_BREAKS
    )


def _start_budget(deadline: Deadline, effort_budget: EffortBudget | None, stats: SearchStats,
                  starts_left: int, weight: int = 1) -> Deadline:
    """The deadline one start runs under.

    Without an effort budget each start gets an even share of what is left, so a slow start
    cannot starve the rest. Under one the clock is only the request's fuse: every start gets
    all that is left, and the clock stops the search only as a whole, so the portfolio-wide
    deadline and `time_limit_reached` say it did. A slice would let a start the clock cut
    lose quietly, making a budgeted answer depend on the machine's speed.
    """
    if effort_budget is None:
        return deadline.share(weight, starts_left)
    return deadline.with_effort(effort_budget, stats)


def _limits_reached(reached: bool, effort_stopped: bool, remaining_ns: int) -> tuple[bool, bool]:
    """Which limit cut a start, as `(wall clock, effort budget)`: at most one, and only for a
    start that was cut. The effort budget is named only when a poll found it spent and the
    search stopped there, not when a finished start used exactly its budget."""
    effort_reached = reached and effort_stopped
    return reached and not effort_reached and remaining_ns <= 0, effort_reached


def _effort_limited(unpacked: tuple[UnpackedItem, ...], effort_reached: bool) -> tuple[UnpackedItem, ...]:
    if not effort_reached:
        return unpacked
    return tuple(
        UnpackedItem(item.instance, "effort_limit", item.details)
        if item.reason == "time_limit" else item
        for item in unpacked
    )


def _frozen_clock() -> int:
    return 0


class _SupportDiagnostic:
    """The verdicts and replayed container states of one final layout.

    Scoped to the layout it was built for: a different `packed` or `config` starts a fresh one.
    """

    __slots__ = ("config", "packed", "verdicts", "_states")

    def __init__(self, config: PackingConfig, packed: Sequence[PackedContainer]):
        self.config = config
        self.packed = packed
        self.verdicts: dict[str, bool] = {}
        self._states: dict[int, ContainerState] = {}

    def state(self, index: int, packed_container: PackedContainer) -> ContainerState:
        state = self._states.get(index)
        if state is None:
            state = ContainerState(packed_container.container, packed_container.sequence)
            for placement in packed_container.placements:
                state.add(placement)
            self._states[index] = state
        return state


class SolverOrchestrator:
    def __init__(self, custom_constraints=(), custom_orders=(), custom_solvers=(), container_selector=None):
        self.custom_constraints = tuple(custom_constraints); self.custom_orders = tuple(custom_orders); self.custom_solvers = tuple(custom_solvers)
        self.container_selector = container_selector or DefaultContainerSelector()
        self._support_diagnostic: "_SupportDiagnostic | None" = None

    def _solvers(self, items, config):
        if config.solvers:
            unknown = [name for name in config.solvers if name not in SOLVER_FACTORIES]
            if unknown:
                raise UnknownSolverError(
                    f"unknown solver name(s) {unknown}; expected one of {sorted(SOLVER_FACTORIES)}"
                )
            base = [SOLVER_FACTORIES[name](self.custom_constraints) for name in config.solvers]
            return [*self.custom_solvers, *base]
        grid = GridSolver()
        if grid.supports(items) and not self.custom_constraints:
            base = [grid] if config.profile.value == "fast" else [grid, ExtremePointSolver()]
        elif config.profile.value == "fast": base = [LayerSolver(self.custom_constraints)]
        elif config.profile.value == "exact_small" and len(items) <= config.exact_item_limit: base = [ExactSmallSolver(self.custom_constraints), ExtremePointSolver(self.custom_constraints)]
        elif config.profile.value == "quality":
            base = [
                HomogeneousBlockSolver(self.custom_constraints),
                ExtremePointSolver(self.custom_constraints),
                MaximalSpaceSolver(self.custom_constraints),
                LayerSolver(self.custom_constraints),
            ]
            if len(items) <= config.exact_item_limit: base.insert(0, ExactSmallSolver(self.custom_constraints))
        else: base = [ExtremePointSolver(self.custom_constraints), LayerSolver(self.custom_constraints)]
        return [*self.custom_solvers, *base]

    def _orders(self, items, config):
        # Every strategy is keyed behind `ordering_lead`, which carries priority and,
        # under `maximum_value`, the item's own value.
        small_first = [
            ("small_edge", lambda i: (i.dimensions.max_edge, i.dimensions.volume, i.id)),
            ("small_volume", lambda i: (i.dimensions.volume, i.dimensions.max_edge, i.id)),
        ] if config.profile.value == "quality" else []
        large_first = [
            ("volume", lambda i: (-i.dimensions.volume, -i.dimensions.max_edge, -i.weight.ticks, i.id)),
            ("base_area", lambda i: (-i.dimensions.base_area, -i.dimensions.volume, i.id)),
            ("weight", lambda i: (-i.weight.ticks, -i.dimensions.volume, i.id)),
            ("constrained", lambda i: (len(i.item.allowed_rotations), -i.item.minimum_support_ratio, -i.dimensions.volume, i.id)),
        ]
        # Small items first places the most pieces; large items first fills the most space.
        # The objective decides which family gets the early, fully funded starts.
        strategies = [*large_first, *small_first] if _ranks_by_volume(config) else [*small_first, *large_first]
        limit = 1 if config.profile.value == "fast" else config.multi_start_orders
        out = []; seen = set()
        for name, key in strategies:
            order = tuple(sorted(items, key=lambda i, key=key: (*ordering_lead(i, config), *key(i))))
            signature = tuple(i.id for i in order)
            if signature not in seen: out.append((name, order)); seen.add(signature)
            if len(out) >= limit: return out
        for strategy in self.custom_orders:
            order = tuple(strategy.order(items, config.seed)); signature = tuple(i.id for i in order)
            if signature not in seen: out.append((strategy.name, order)); seen.add(signature)
            if len(out) >= limit: return out
        rng = DeterministicRandom(config.seed); attempts = 0
        while len(out) < limit and attempts < max(32, limit * 16):
            attempts += 1; order = tuple(rng.shuffled(items)); signature = tuple(i.id for i in order)
            if signature not in seen: out.append((f"seeded_{len(out)}", order)); seen.add(signature)
        return out

    def _block_start(self, items, config, containers):
        """The block start `fast` and `balanced` add to their own, or `None`.

        Single-type blocks fill a carton load in milliseconds where a per-item search
        spends its whole budget, so the low-latency profiles run them as one more start
        and let the score decide. Only where the lattice can express the whole request:
        a start that fell back to the per-item solver would repeat one already in the
        portfolio. Every profile adds it to a request `GridSolver` takes: one lattice per
        container is not always the densest packing of a type that is not a cube, and the
        strip it leaves can hold turned copies.
        """
        if config.solvers or self.custom_solvers or self.custom_constraints:
            return None
        fungible = GridSolver().supports(items)
        if config.profile.value not in ("fast", "balanced") and not fungible:
            return None
        # A lattice takes whichever type fills best; it cannot honour a caller's say over
        # which item goes first, so it stays out when the items do not all lead alike.
        if len({ordering_lead(i, config) for i in items}) > 1:
            return None
        modes = HomogeneousBlockSolver.MODES
        if config.profile.value == "fast" or fungible:
            # One enumeration, the one the objective ranks by: `fast` is latency-bound, and
            # where every item is the same box the most pieces are also the most volume.
            modes = ("volume",) if _ranks_by_volume(config) else ("count",)
        solver = HomogeneousBlockSolver(modes=modes, node_limit=BLOCK_START_NODE_LIMIT)
        if not containers or not all(solver._supports(c, items, config) for c in containers):
            return None
        return solver

    def _block_beam_start(self, items, config, containers):
        """The block beam `BLOCK_BEAM_START` adds, or `None`: under the same conditions as
        `_block_start`, for the searches that are given time to look for a denser load."""
        if not BLOCK_BEAM_START or config.solvers or self.custom_solvers or self.custom_constraints:
            return None
        if config.profile.value != "quality" and not (
                config.profile.value == "balanced" and _ranks_by_volume(config)):
            return None
        if len({ordering_lead(i, config) for i in items}) > 1:
            return None
        solver = BlockBeamSolver(
            BLOCK_BEAM_NODE_LIMIT if config.profile.value == "quality" else BALANCED_BLOCK_BEAM_NODE_LIMIT)
        if not containers or not all(solver.supports(c, items, config) for c in containers):
            return None
        return solver

    def _starts(self, items, config, containers=()):
        orders = self._orders(items, config)
        starts = []
        for solver in self._solvers(items, config):
            # A lattice ignores item order, so repeating it per ordering only burns budget.
            chosen = orders[:1] if getattr(solver, "order_insensitive", False) else orders
            starts.extend((solver, name, order) for name, order in chosen)
        blocks = self._block_start(items, config, containers) if orders else None
        # Last, so a restart budget drops it first and the profile's own starts keep theirs.
        added = [] if blocks is None else [(blocks, *orders[0])]
        if orders and (beam := self._block_beam_start(items, config, containers)) is not None:
            added.append((beam, *orders[0]))
        if config.container_plan_beam_width <= 1 or config.profile.value != "quality":
            return [*starts, *added]
        greedy = [
            (solver, name, order)
            if getattr(solver, "name", "") == "homogeneous_blocks"
            else (solver, f"{name}:greedy", order)
            for solver, name, order in starts
        ]
        extreme = next(
            (start for start in starts if getattr(start[0], "name", "") == "extreme_points"),
            None,
        )
        if extreme is None:
            return [*greedy, *added]
        item_types = sorted({item.item.id for item in items})
        neighborhoods = [
            (extreme[0], f"neighborhood:{item_type}", extreme[2])
            for item_type in item_types
        ]
        refinement = (extreme[0], "best:beam", extreme[2])
        return [*greedy, *neighborhoods, refinement, *added]

    def solve(self, items, containers, config, deadline, preloaded=(), objective_bound=None):
        """Search for placements of `items`.

        `objective_bound` is the request's lower bound in the objective's score order
        (`bounds.for_request`), or `None` where none is stated. A complete lattice that attains
        it ends the search (`_lattice_settles`).

        `preloaded` are the containers a request's fixed placements name, each holding only
        its fixed items, in the order they open (`fixed_placements.FixedLoad`). Every start
        fills them first and keeps them, whatever else it does.
        """
        starts = self._starts(items, config, containers)
        effort_budget = config.effort_budget
        cut_blocks = None
        if effort_budget is not None and effort_budget.max_restarts is not None:
            cut_blocks = next(
                (start for start in starts[effort_budget.max_restarts:] if _is_added_block_start(start[0])), None)
            starts = starts[:effort_budget.max_restarts]
        if self._eligible_for_concurrent_execution(deadline, config):
            run = self._solve_concurrent(items, containers, config, deadline, starts, effort_budget, preloaded, objective_bound, cut_blocks)
        else:
            run = self._solve_sequential(items, containers, config, deadline, starts, effort_budget, preloaded, objective_bound, cut_blocks)
        return self._without_a_block_start_that_only_ties(run, starts, config)

    @staticmethod
    def _without_a_block_start_that_only_ties(run, starts, config):
        """Drop an added block start's answer unless it strictly beats the profile's own.

        Such a start is there to improve an answer, not to replace an equal one: on a tie
        the ranking falls to the solver name, which would hand the result to a lattice
        that knows nothing of the orderings the profile's own starts honour.
        """
        added = {
            f"{solver.name}:{name}" for solver, name, _ in starts
            if _is_added_block_start(solver) or isinstance(solver, BlockBeamSolver)
        }
        if not added:
            return run
        from .extensions import resolve_objective_scorer
        scorer = resolve_objective_scorer(config.objective, config)
        own = [scorer.score(solution) for solution in run.solutions if solution.solver_name not in added]
        if not own:
            return run
        best_own = min(own)
        kept = tuple(
            solution for solution in run.solutions
            if solution.solver_name not in added or scorer.score(solution) < best_own
        )
        return PortfolioRun(kept, run.starts)

    def _eligible_for_concurrent_execution(self, deadline, config) -> bool:
        """Gate for the worker-process path.

        Concurrency is opt-in (`parallel_starts > 1`, default `1`) and only
        engages when every input crossing the process boundary is known-safe to
        pickle and re-run in a fresh process: the real system clock (an injected
        test/simulation clock has no cross-process meaning, see
        `Deadline.uses_real_clock`) and no caller-supplied extensions (custom
        constraints/orders/solvers/container selector), which may legitimately
        close over unpicklable state. Ineligible calls fall back to the exact
        original sequential path -- silently, since correctness never depends on
        this gate, only whether this particular call gets the parallel speed-up.
        """
        return (
            config.parallel_starts > 1
            and config.container_plan_beam_width == 1
            and deadline.uses_real_clock
            and not self.custom_constraints
            and not self.custom_orders
            and not self.custom_solvers
            and isinstance(self.container_selector, DefaultContainerSelector)
        )

    @staticmethod
    def _restore_block_start(starts, records, cut_blocks):
        """Give the last slot to the block start a restart budget cut, after a complete lattice.

        No other start runs then, so the slot is free, and the budget buys the one start that
        can still improve the answer. A budget of one has no slot left.
        """
        if cut_blocks is not None and len(starts) > 1:
            starts[-1] = cut_blocks
            records[-1] = StartRecord(f"{cut_blocks[0].name}:{cut_blocks[1]}", False, False, False)

    def _solve_sequential(self, items, containers, config, deadline, starts, effort_budget, preloaded=(), objective_bound=None, cut_blocks=None):
        results = []
        weights = _slice_weights(starts)
        completed_orders: dict[str, tuple] = {}
        only_blocks_left = False
        records = [
            StartRecord(f"{solver.name}:{order_name}", False, False, False)
            for solver, order_name, _ in starts
        ]
        for position, (solver, order_name, order) in enumerate(starts):
            if deadline.expired: break
            if only_blocks_left and not _is_added_block_start(solver):
                continue
            if order_name.startswith("neighborhood:") or order_name.endswith(":beam"):
                from .extensions import resolve_objective_scorer
                scorer = resolve_objective_scorer(config.objective, config)
                eligible = [
                    result for result in results
                    if isinstance(completed_orders[result.solver_name][0], ExtremePointSolver)
                    and (
                        not order_name.startswith("neighborhood:")
                        or result.solver_name.endswith(":greedy")
                    )
                ]
                if not eligible:
                    continue
                ranked = sorted(
                    eligible,
                    key=lambda result: (scorer.score(result), result.solver_name),
                )
                best_result = ranked[0]
                solver, base_name, order = completed_orders[best_result.solver_name]
                if order_name.startswith("neighborhood:"):
                    item_type = order_name.split(":", 1)[1]
                    order = tuple(
                        [item for item in order if item.item.id != item_type]
                        + [item for item in order if item.item.id == item_type]
                    )
                    order_name = f"{base_name}:late_{item_type}"
                else:
                    order_name = f"{base_name}:beam"
            stats = SearchStats()
            starts_left = sum(weights[position:])
            weight = starts_left if _runs_unsliced(solver) else weights[position]
            budget = _start_budget(deadline, effort_budget, stats, starts_left, weight)
            start_config = _start_config(order_name, config, solver)
            packed, unpacked, exhaustive, reached, dominant_lattice = self._across_containers(solver, order, containers, start_config, stats, budget, preloaded)
            wall_reached, effort_reached = _limits_reached(reached, budget.effort_stopped, budget.remaining_ns)
            unpacked = _effort_limited(unpacked, effort_reached)
            start_id = f"{solver.name}:{order_name}"
            results.append(RawSolution(
                start_id, packed, unpacked, stats, wall_reached, effort_reached, exhaustive
            ))
            completed_orders[start_id] = (solver, order_name, order)
            records[position] = StartRecord(start_id, True, not reached, reached)
            # A complete lattice ends the search where it attains the request's bound, and
            # elsewhere leaves the added block start alone to run: it can fill the strip a lattice
            # leaves, and it is bounded, where a per-item search spends what is left of the
            # deadline.
            #
            # `dominant_lattice` is true only when every container this start packed went
            # through the lattice. `GridSolver.pack_one` delegates to `ExtremePointSolver` where
            # the lattice cannot express a container's rules, and a delegated result is an
            # ordinary search answer whose completion depends on the budget: stopping on it
            # chose a *worse* packing from a *larger* time budget.
            if dominant_lattice and not unpacked:
                if _lattice_settles(results[-1], config, objective_bound):
                    break
                only_blocks_left = True
                self._restore_block_start(starts, records, cut_blocks)
        return self._finish_portfolio(items, containers, config, deadline, results, records, preloaded)

    def _solve_concurrent(self, items, containers, config, deadline, starts, effort_budget, preloaded=(), objective_bound=None, cut_blocks=None):
        """Runs every start after the first one concurrently, in separate processes.

        The first start always runs in-process, exactly as `_solve_sequential`
        would run it: `_solvers` always places the order-insensitive lattice
        first when it is eligible at all, so the grid short-circuit below
        can only ever fire on this one start, and running it in-process first
        keeps that short-circuit -- and every sequential-mode test that depends
        on it -- byte-for-byte unchanged.

        Every remaining start is submitted to a `ProcessPoolExecutor` bound to
        one shared absolute deadline (`Deadline.until`) computed once, right
        here, from however much of the portfolio's own deadline is left. Because
        `CLOCK_MONOTONIC` is machine-wide rather than per-process, every worker
        can independently compare its own fresh `monotonic_ns()` reading against
        that same instant -- the combined budget is honoured (no worker can run
        past it) without dividing it among workers the way sequential slicing
        does, since these workers genuinely run at the same time rather than
        waiting on one another.

        Each worker owns a private `SearchStats` and constructs its own
        `ContainerState` from scratch; nothing is shared between workers or with
        the parent process while a start is running. A start's outcome is
        therefore a pure function of (solver, item order, containers, config,
        effort budget, shared deadline instant) alone -- never of which worker
        the OS scheduled first or when its result happened to arrive back in the
        parent. Results are placed into `results`/`records` by each start's fixed
        position in `starts`, not by completion order, so the final list handed
        to the (order-independent, full-key) ranking in `Packer.pack` is
        identical no matter how the pool interleaves the work.
        """
        if not starts or deadline.expired:
            return self._finish_portfolio(items, containers, config, deadline, [], [
                StartRecord(f"{solver.name}:{order_name}", False, False, False)
                for solver, order_name, _ in starts
            ], preloaded)
        # `ProcessPoolExecutor` checks the host's semaphore limits in its
        # constructor. Sandboxed and otherwise restricted runtimes may deny that
        # query even though importing multiprocessing succeeds. Concurrency is an
        # optimisation, so detect that failure before doing any start-specific
        # work and preserve the exact sequential result and deadline semantics.
        # The probe does not submit work (and therefore starts no child process);
        # it only exercises the platform capability check used by the real pool.
        # Imported here, not at module top: `concurrent.futures.process` cost 41-141 ms of
        # every `import packvium`, and only a parallel run needs it.
        from concurrent.futures import ProcessPoolExecutor
        try:
            probe = ProcessPoolExecutor(max_workers=1)
        except (NotImplementedError, OSError):
            return self._solve_sequential(
                items, containers, config, deadline, starts, effort_budget, preloaded, objective_bound, cut_blocks
            )
        else:
            probe.shutdown(wait=True)
        records = [
            StartRecord(f"{solver.name}:{order_name}", False, False, False)
            for solver, order_name, _ in starts
        ]
        results = [None] * len(starts)

        solver0, order_name0, order0 = starts[0]
        stats0 = SearchStats()
        budget0 = _start_budget(deadline, effort_budget, stats0, len(starts),
                                len(starts) if _runs_unsliced(solver0) else 1)
        packed0, unpacked0, exhaustive0, reached0, dominant_lattice0 = self._across_containers(solver0, order0, containers, config, stats0, budget0, preloaded)
        wall_reached0, effort_reached0 = _limits_reached(reached0, budget0.effort_stopped, budget0.remaining_ns)
        unpacked0 = _effort_limited(unpacked0, effort_reached0)
        start_id0 = f"{solver0.name}:{order_name0}"
        results[0] = RawSolution(start_id0, packed0, unpacked0, stats0, wall_reached0, effort_reached0, exhaustive0)
        records[0] = StartRecord(start_id0, True, not reached0, reached0)

        remaining = list(enumerate(starts))[1:]
        # The sequential path's rule: see `_solve_sequential`.
        if dominant_lattice0 and not unpacked0:
            settled = _lattice_settles(results[0], config, objective_bound)
            if not settled:
                self._restore_block_start(starts, records, cut_blocks)
            remaining = [] if settled else [
                entry for entry in enumerate(starts) if _is_added_block_start(entry[1][0])
            ]
        if remaining and not deadline.expired:
            absolute_deadline_ns = monotonic_ns() + deadline.remaining_ns
            container_selector = self.container_selector
            worker_count = min(config.parallel_starts, len(remaining))
            with ProcessPoolExecutor(max_workers=worker_count) as executor:
                futures = {
                    executor.submit(
                        _run_concurrent_start, solver, order, containers, config,
                        container_selector, effort_budget, absolute_deadline_ns, preloaded,
                    ): position
                    for position, (solver, order_name, order) in remaining
                }
                outcomes = {futures[future]: future.result() for future in futures}
            for position, (solver, order_name, order) in remaining:
                packed, unpacked, exhaustive, reached, dominant_lattice, stats, effort_stopped = outcomes[position]
                wall_reached, effort_reached = _limits_reached(
                    reached, effort_stopped, absolute_deadline_ns - monotonic_ns())
                unpacked = _effort_limited(unpacked, effort_reached)
                start_id = f"{solver.name}:{order_name}"
                results[position] = RawSolution(start_id, packed, unpacked, stats, wall_reached, effort_reached, exhaustive)
                records[position] = StartRecord(start_id, True, not reached, reached)

        results = [result for result in results if result is not None]
        return self._finish_portfolio(items, containers, config, deadline, results, records, preloaded)

    def _finish_portfolio(self, items, containers, config, deadline, results, records, preloaded=()):
        global_deadline = deadline.expired
        records = [
            replace(record, global_deadline_reached=global_deadline)
            for record in records
        ]
        if not results:
            fallback_id = "portfolio:fallback"
            results = [RawSolution(
                fallback_id,
                tuple(preloaded),
                tuple(UnpackedItem(i, *self._unpacked_reason(i, containers, config, True)) for i in items),
                SearchStats(),
                True,
            )]
            records.append(StartRecord(
                fallback_id,
                True,
                True,
                False,
                global_deadline_reached=global_deadline,
            ))
        elif config.effort_budget is not None:
            best = min(range(len(results)), key=lambda index: (
                self._score_plan(results[index].containers, [u.instance for u in results[index].unpacked], config),
                results[index].solver_name))
            results[best] = self._finished_order(results[best], containers, config, deadline, len(preloaded))
        return PortfolioRun(tuple(results), tuple(records))

    def _finished_order(self, raw, containers, config, deadline, fixed):
        """`raw` with its leftover units placed, when the effort budget cut it.

        A budget spent choosing among container types leaves units behind that a few more
        placements would ship. This step does not choose: it tops up the container opened last,
        unless that is one of the `fixed`, then opens further ones, trying at most
        `FINISHING_TYPES` types a round. It runs on the portfolio's best answer only, so a start
        that packed everything is never replaced, and spends at most the start's budget once
        more. That work is outside the reported counters, which stay within the caller's limits
, and the answer still says the budget stopped the search. A container its rate
        table cannot price is never kept: it would turn a shippable answer into a refusal.
        """
        if not raw.unpacked or not raw.effort_limit_reached:
            return raw
        stats = SearchStats()
        budget = deadline.with_effort(config.effort_budget, stats)
        config = _start_config("volume:greedy", config)
        solver = ExtremePointSolver(self.custom_constraints)
        packed = list(raw.containers)
        remaining = sorted((u.instance for u in raw.unpacked), key=lambda i: self._volume_order(i, config))

        def filled(container, sequence, units):
            if budget.expired:
                return None
            try:
                one, _ = self._trial(solver, container, sequence, units, config, stats, budget)
            except TimeLimitReached:
                return None
            if not one.state.placement_count:
                return None
            closed, _ = self._packed_state(one.state)
            return one if unpriceable_container((closed,), config) is None else None

        if len(packed) > fixed:
            last = packed[-1]
            declared = next(c for c in containers if c.id == last.container.id)
            held = [placement.instance for placement in last.expand_placements()]
            units = sorted([*held, *remaining], key=lambda i: self._volume_order(i, config))
            one = filled(declared, last.sequence, units)
            if one is not None and one.state.placement_count > len(held):
                packed[-1], ids = self._packed_state(one.state)
                remaining = [unit for unit in units if unit.id not in ids]

        maximum = config.max_containers if config.max_containers is not None else len(packed) + len(remaining)
        while remaining and len(packed) < maximum:
            opened = self._opened_by_type(packed)
            best_score = best = None
            for container in self._finishing_types(remaining, containers, opened, config):
                sequence = 1 + max((c.sequence for c in packed if c.container.id == container.id), default=0)
                one = filled(container, sequence, remaining)
                if one is None:
                    continue
                score = self._round_score(one, remaining, config)
                if best_score is None or score < best_score:
                    best_score, best = score, one
                if one.state.placement_count == len(remaining):
                    break
            if best is None:
                break
            closed, ids = self._packed_state(best.state)
            packed.append(closed)
            remaining = [unit for unit in remaining if unit.id not in ids]

        def score(boxes, units):
            return self._score_plan(boxes, units, config)

        if score(packed, remaining) >= score(raw.containers, [u.instance for u in raw.unpacked]):
            return raw
        stated = {u.instance.id: u for u in raw.unpacked}
        return replace(raw, containers=tuple(packed), exhaustive=False, unpacked=tuple(
            stated.get(unit.id) or UnpackedItem(unit, "effort_limit") for unit in remaining))

    @staticmethod
    def _volume_order(instance, config) -> tuple:
        dimensions = instance.dimensions
        return (*ordering_lead(instance, config), -dimensions.volume, -dimensions.max_edge,
                -instance.weight.ticks, instance.id)

    @staticmethod
    def _finishing_types(units, containers, opened, config):
        """The container types worth a trial for these units: the cheapest that could hold them
        all by size, volume and weight, then the roomiest that could. Where none could, the
        roomiest that hold any unit. For u units, T types and d distinct items,
        expected O(u + T log(T+1) + T*d) with bounded eligibility checks."""
        distinct = list({unit.item.id: unit for unit in units}.values())
        volume = sum(item_occupied_volume(unit) for unit in units)
        weight = sum(unit.weight.ticks for unit in units)

        def holds(container, unit) -> bool:
            tags = unit.item.eligible_container_tags
            return (not tags or bool(tags & container.tags)) and any(
                _fits_alone(container, dimensions.expand(config.clearance))
                for _, dimensions in unit.dimensions.unique_rotations(unit.item.allowed_rotations)
            )

        def could_hold_all(container) -> bool:
            return (
                container.inner_dimensions.volume >= volume
                and (container.max_payload is None or container.max_payload.ticks >= weight)
                and all(holds(container, unit) for unit in distinct)
            )

        in_stock = [c for c in containers if c.quantity is None or opened.get(c.id, 0) < c.quantity]
        cheapest = sorted(in_stock, key=lambda c: (c.cost_minor, c.inner_dimensions.volume, c.id))
        roomiest = sorted(in_stock, key=lambda c: (-c.inner_dimensions.volume, c.cost_minor, c.id))
        chosen = list(islice(filter(could_hold_all, cheapest), FINISHING_TYPES - 1))
        if not chosen:
            return list(islice((c for c in roomiest if any(holds(c, u) for u in distinct)), FINISHING_TYPES))
        most_room = next(filter(could_hold_all, roomiest))
        return chosen if most_room in chosen else [*chosen, most_room]

    def _unpacked_reason(self, instance, containers, config, reached):
        # Asked of the envelope, as the search and the validator ask it: an item too large only
        # with its clearance is too large in every rotation, not restricted to a wrong one.
        dimension_fit = any(
            any(
                _fits_alone(container, dimensions.expand(config.clearance))
                for _, dimensions in instance.dimensions.unique_rotations(
                    instance.item.allowed_rotations
                )
            )
            for container in containers
        )
        # Same geometric check with every physical orientation allowed, not only the
        # item's own restricted set: distinguishes "genuinely too big in any rotation"
        # from "this exact rotation restriction, and only it, rules every container
        # out" -- both are pure geometry, so both are provable without a complete
        # search, but they are different facts a caller needs different information to
        # act on.
        fits_with_any_rotation = any(
            any(
                _fits_alone(container, dimensions.expand(config.clearance))
                for _, dimensions in instance.dimensions.unique_rotations(Rotation.all())
            )
            for container in containers
        )
        weight_fit = any(
            container.max_payload is None
            or instance.weight.ticks <= container.max_payload.ticks
            for container in containers
        )
        eligible_container = (
            not instance.item.eligible_container_tags
            or any(instance.item.eligible_container_tags & container.tags for container in containers)
        )
        # A registered constraint that can prove this item fits nowhere gets to say so,
        # and to name the rule responsible. Ranked with the other structural proofs and
        # after them: a request that is geometrically impossible is impossible whatever
        # a policy says, and reporting the policy first would send a caller to fix the
        # wrong thing.
        proven_by_constraint = next(
            (
                proof
                for constraint in self.custom_constraints
                if hasattr(constraint, "proves_unplaceable")
                for proof in (constraint.proves_unplaceable(instance, containers),)
                if proof is not None
            ),
            None,
        )

        # Structural bounds remain proofs even if the search deadline was reached.
        if not fits_with_any_rotation:
            return "no_compatible_container_dimensions", ()
        if not dimension_fit:
            return "rotation_restricted", ()
        if not weight_fit:
            return "payload_exceeded", ()
        if not eligible_container:
            return "no_eligible_container", ()
        if proven_by_constraint is not None:
            return proven_by_constraint[0], (proven_by_constraint[1],)
        if reached:
            return "time_limit", ()
        if instance.item.group:
            return "group_cannot_fit_together", ()
        return "no_feasible_placement", ()

    @staticmethod
    def _opened_by_type(packed) -> dict[str, int]:
        """How many containers of each template a layout opened. O(P), once per layout."""
        opened: dict[str, int] = {}
        for packed_container in packed:
            key = packed_container.container.id
            opened[key] = opened.get(key, 0) + 1
        return opened

    @staticmethod
    def _limit_reason(instance, containers, opened, config) -> str | None:
        """The container limit that left `instance` out, for the `no_feasible_placement`
        fallback, or None when no limit explains it.

        Only containers that admit the item on every structural count -- a fitting
        rotation, its weight, its eligibility tags -- are asked. When an axle refuses the
        item alone in every one of them, the axle is the reason. Otherwise, when every one
        that would take it alone is out of stock, or `max_containers` is reached, the
        reason is the inventory: `max_items`, cumulative `max_payload`, `tag_limits`, the
        stop-accessibility rule and an axle's share of a full load can only refuse an item
        a fresh container would take, so they surface here too. `opened` is
        `_opened_by_type` of the final layout. O(C*R) for C templates and R rotations;
        deterministic, since it reads only the request and that layout.
        """
        item = instance.item
        envelopes = tuple(
            dimensions.expand(config.clearance)
            for _, dimensions in instance.dimensions.unique_rotations(item.allowed_rotations)
        )

        def compatible(container) -> bool:
            return (
                any(_fits_alone(container, envelope) for envelope in envelopes)
                and (container.max_payload is None
                     or instance.weight.ticks <= container.max_payload.ticks)
                and (not item.eligible_container_tags
                     or bool(item.eligible_container_tags & container.tags))
            )

        def admits_alone(container) -> bool:
            if container.axles is None:
                return True
            return any(
                _fits_alone(container, envelope) and axle_admits_alone(
                    container.axles, container.tare_weight.ticks,
                    container.inner_dimensions.length.ticks, instance.weight.ticks,
                    envelope.length.ticks,
                )
                for envelope in envelopes
            )

        candidates = [container for container in containers if compatible(container)]
        if not candidates:
            return None
        admitting = [container for container in candidates if admits_alone(container)]
        if not admitting:
            return "axle_overloaded"
        if config.max_containers is not None and sum(opened.values()) >= config.max_containers:
            return "container_inventory_exhausted"
        if all(
            container.quantity is not None and opened.get(container.id, 0) >= container.quantity
            for container in admitting
        ):
            return "container_inventory_exhausted"
        return None

    def _support_is_the_blocker(self, instance, packed, config):
        """Post-hoc diagnosis for the `no_feasible_placement` fallback:
        true when `instance` could be placed in at least one already-packed
        container's *final* layout once `SupportConstraint` alone is set aside, but
        cannot with it in place.

        Deliberately not folded into `_unpacked_reason`'s structural checks: those
        are proofs independent of search completeness (pure geometry across every
        container), while this replays the actual layout the search produced and
        asks a real question of it via the same `find_candidates` every solver uses
        -- an *observed* fact about that one layout, not a claim that no layout
        anywhere would have worked. A different start order could, in principle,
        have produced a different final layout where this doesn't hold; see
        `ReasonProof.for_reason`'s `observed` level and `docs/PUBLIC-API.md`'s
        rejection proof section.
        """
        # The answer is a function of the item's declared attributes and the final layout,
        # so every instance of a type shares one verdict -- unless a caller's own constraint
        # may read the instance itself, in which case each instance is asked. The replayed
        # container states are likewise built once per layout, not once per unpacked item.
        diagnostic = self._support_diagnostic
        if diagnostic is None or diagnostic.config is not config or diagnostic.packed is not packed:
            diagnostic = self._support_diagnostic = _SupportDiagnostic(config, packed)
        key = instance.id if self.custom_constraints else instance.item.id
        verdict = diagnostic.verdicts.get(key)
        if verdict is None:
            verdict = diagnostic.verdicts[key] = self._observe_support_blocker(instance, diagnostic)
        return verdict

    def _observe_support_blocker(self, instance, diagnostic):
        config = diagnostic.config
        constraints = default_constraints(config, self.custom_constraints)
        support_constraints = tuple(c for c in constraints if isinstance(c, SupportConstraint))
        # The built-in support specification is a strict no-op for this item when it
        # has neither a contact rule nor an effective minimum ratio. Avoid rebuilding
        # every placement and running two candidate searches merely to rediscover that
        # it cannot be the blocker. Custom subclasses remain conservative: an override
        # may reject for semantics not represented by ``applies_to``.
        if all(type(c) is SupportConstraint and not c.applies_to(instance)
               for c in support_constraints):
            return False
        without_support = tuple(c for c in constraints if not isinstance(c, SupportConstraint))
        # No wall clock: the reason an item is reported unpacked must be a function of the
        # request and the layout, never of machine load. A frozen clock leaves nothing to
        # expire; each search is bounded by the layout's own candidate points (one
        # candidate wanted) and the verdict is memoised per item type.
        budget = Deadline(0, limit_ns=1, clock=_frozen_clock)
        for index, packed_container in enumerate(diagnostic.packed):
            state = diagnostic.state(index, packed_container)
            if not find_candidates(state, instance, config, without_support, SearchStats(), budget, 1):
                continue
            if not find_candidates(state, instance, config, constraints, SearchStats(), budget, 1):
                return True
        return False

    def _across_containers(self, solver, items, containers, config, stats, deadline, preloaded=()):
        beam = (
            config.container_plan_beam_width > 1
            and isinstance(self.container_selector, DefaultContainerSelector)
        )
        opened = self._open_preloaded(solver, preloaded, items, containers, config, stats, deadline)
        if beam:
            return self._across_containers_beam(
                solver, items, containers, config, stats, deadline, opened
            )
        return self._across_containers_greedy(
            solver, items, containers, config, stats, deadline, opened
        )

    def _open_preloaded(self, solver, preloaded, items, containers, config, stats, deadline):
        """Fill every container holding fixed items, first, and keep it whatever it gets.

        Returns the plan every start continues from. A container that search cannot fill
        -- the deadline has passed, or the solver raised it -- is kept with its fixed items
        alone: dropping it would drop items the request says are already loaded.
        """
        plan = _ContainerPlan(
            (), tuple(items), {c.id: c.quantity for c in containers},
            {c.id: 0 for c in containers},
        )
        reached = False
        for fixed in preloaded:
            seeded = replace(fixed.container, preloaded=fixed.placements)
            one = None
            if not reached and not deadline.expired:
                try:
                    one = solver.pack_one(seeded, fixed.sequence, plan.remaining, config, stats, deadline)
                except TimeLimitReached:
                    pass
            if one is None or one.time_limit_reached:
                reached = True
            state = one.state if one is not None else ContainerState(seeded, fixed.sequence)
            packed_container, ids = self._packed_state(state)
            inventory = dict(plan.inventory)
            if inventory[seeded.id] is not None:
                inventory[seeded.id] -= 1
            sequences = dict(plan.sequences)
            sequences[seeded.id] = fixed.sequence
            plan = _ContainerPlan(
                (*plan.packed, packed_container),
                tuple(item for item in plan.remaining if item.id not in ids),
                inventory,
                sequences,
                plan.exhaustive and one is not None and one.exhaustive,
                plan.dominant_lattice and one is not None and one.dominant_lattice,
            )
        return plan, reached

    @staticmethod
    def _packed_state(state: ContainerState) -> tuple[PackedContainer, set[str]]:
        # A result carries the request's container, not the seeded instance: anything that
        # rebuilds a state from a packed container re-adds every placement itself, and a
        # seeded container would add the fixed ones twice.
        container = (
            replace(state.container, preloaded=())
            if state.container.preloaded else state.container
        )
        if state.lattice_summary is not None:
            packed = PackedContainer(
                container, state.sequence, (), state.lattice_summary, state.lattice_items
            )
            ids = {item.id for item in state.lattice_items}
        else:
            packed = PackedContainer(
                container, state.sequence, _with_top_loads(state.placements)
            )
            ids = {placement.instance.id for placement in state.placements}
        return packed, ids

    @staticmethod
    def _score_plan(packed, remaining, config) -> tuple[int, ...]:
        # Late import avoids making the solver layer depend on the extension registry
        # at module import time; objective scorers themselves depend only on domain VOs.
        from .extensions import resolve_objective_scorer

        unpacked = tuple(UnpackedItem(item, "search_exhausted") for item in remaining)
        scorer = resolve_objective_scorer(config.objective, config)
        return tuple(scorer.score_containers(packed, unpacked))

    @staticmethod
    def _additional_container_lower_bound(plan, containers) -> int:
        """Admissible volume/weight lower bound for unopened containers.

        The largest still-available capacity is granted to every future container,
        which can only underestimate how many are required.  A hull counts its own
        solid, as the beam and exact floors do.  Nominal volume is not
        additive for nesting, so that half is disabled in that case; payload remains
        exact and additive.
        """
        available = [
            container for container in containers
            if plan.inventory[container.id] is None or plan.inventory[container.id] > 0
        ]
        if not plan.remaining or not available:
            return 0
        lower = 0
        if not any(item.item.nesting_height is not None for item in plan.remaining):
            # Dimensions are strictly positive, so every container has volume to divide by.
            maximum_volume = max(c.inner_dimensions.volume for c in available)
            total_volume = sum(item_occupied_volume(item) for item in plan.remaining)
            lower = max(lower, (total_volume + maximum_volume - 1) // maximum_volume)
        finite_payloads = [
            c.max_payload.ticks for c in available if c.max_payload is not None
        ]
        if len(finite_payloads) == len(available) and finite_payloads:
            maximum_payload = max(finite_payloads)
            if maximum_payload > 0:
                total_weight = sum(item.weight.ticks for item in plan.remaining)
                lower = max(lower, (total_weight + maximum_payload - 1) // maximum_payload)
        return lower

    def _plan_bound_key(self, plan, containers, config, partial_score) -> tuple:
        partial = list(partial_score)
        count_index = 1 if config.objective == "default" else 2
        partial[count_index] += self._additional_container_lower_bound(plan, containers)
        remaining_signature = tuple(item.id for item in plan.remaining)
        packing_signature = tuple(container.id for container in plan.packed)
        return (*partial, remaining_signature, packing_signature)

    def _across_containers_beam(self, solver, items, containers, config, stats, deadline, opened):
        """Bounded deterministic beam over partial multi-container plans.

        Each child commits one independently trial-packed container.  Closed
        containers never affect future geometry, so plans with identical remaining
        instances and inventory have identical continuations; retaining only the
        lexicographically best partial objective is therefore exact dominance pruning.
        """
        ordered = sorted(containers, key=lambda c: (c.cost_minor, c.inner_dimensions.volume, c.id))
        maximum = config.max_containers if config.max_containers is not None else sum(
            c.quantity if c.quantity is not None else len(items) for c in containers
        )
        initial, reached = opened
        beam = [] if reached else [initial]
        incumbent = initial
        incumbent_score = self._score_plan(incumbent.packed, incumbent.remaining, config)
        plan_nodes = 0
        # A beam wider than its node budget used to stop after trying the
        # first container in static order, so the order chose it, not the objective. The
        # budget is at least one trial per container type for every plan the beam keeps.
        node_limit = max(config.container_plan_node_limit, config.container_plan_beam_width * len(containers))

        while beam and plan_nodes < node_limit:
            expansions: list[_ContainerPlan] = []
            for plan in beam:
                if not plan.remaining or len(plan.packed) >= maximum:
                    # Already weighed against the incumbent when it was created (below),
                    # and the incumbent only ever improves, so it cannot win now.
                    continue
                for container in ordered:
                    if plan_nodes >= node_limit:
                        break
                    if deadline.expired:
                        reached = True
                        break
                    available = plan.inventory[container.id]
                    if available is not None and available <= 0:
                        continue
                    try:
                        one, trials = self._trial(
                            solver, container, plan.sequences[container.id] + 1,
                            plan.remaining, config, stats, deadline,
                        )
                    except TimeLimitReached:
                        plan_nodes += 1
                        reached = True
                        break
                    # Each rung is one single-container solve, so the node limit keeps
                    # bounding the work of a made-to-measure chain.
                    plan_nodes += trials
                    reached = reached or one.time_limit_reached
                    if one.state.placement_count == 0:
                        continue
                    packed_container, ids = self._packed_state(one.state)
                    inventory = dict(plan.inventory)
                    if inventory[container.id] is not None:
                        inventory[container.id] -= 1
                    sequences = dict(plan.sequences)
                    sequences[container.id] += 1
                    child = _ContainerPlan(
                        (*plan.packed, packed_container),
                        tuple(item for item in plan.remaining if item.id not in ids),
                        inventory,
                        sequences,
                        plan.exhaustive and one.exhaustive,
                        plan.dominant_lattice and one.dominant_lattice,
                    )
                    expansions.append(child)
                    child_score = self._score_plan(child.packed, child.remaining, config)
                    if child_score < incumbent_score:
                        incumbent = child
                        incumbent_score = child_score
                    if reached:
                        break
                if reached:
                    break
            if reached or not expansions:
                break

            # Exact dominance: same remaining instances plus the same inventory means
            # the continuation set is identical.  A worse closed prefix can never catch
            # up because every objective component is additive and non-negative.
            dominant: dict[tuple, tuple[tuple[int, ...], _ContainerPlan]] = {}
            for plan in expansions:
                signature = (
                    tuple(item.id for item in plan.remaining),
                    tuple((key, plan.inventory[key]) for key in sorted(plan.inventory)),
                )
                partial_score = self._score_plan(plan.packed, (), config)
                previous = dominant.get(signature)
                if previous is None or partial_score < previous[0]:
                    dominant[signature] = (partial_score, plan)
            beam = [
                plan for _, plan in sorted(
                    dominant.values(),
                    key=lambda pair: self._plan_bound_key(pair[1], containers, config, pair[0]),
                )[:config.container_plan_beam_width]
            ]

        unpacked = []
        opened = self._opened_by_type(incumbent.packed)
        for instance in incumbent.remaining:
            reason, details = self._unpacked_reason(instance, containers, config, reached)
            if reason == "no_feasible_placement" and self._support_is_the_blocker(
                instance, incumbent.packed, config
            ):
                reason = "insufficient_support"
            if reason == "no_feasible_placement":
                reason = self._limit_reason(instance, containers, opened, config) or reason
            unpacked.append(UnpackedItem(instance, reason, details))
        proven = (
            incumbent.exhaustive and not reached and not unpacked
            and len(incumbent.packed) == 1
        )
        return (
            incumbent.packed, tuple(unpacked), proven, reached,
            incumbent.dominant_lattice,
        )

    def _trial(self, solver, container, sequence, items, config, stats, deadline):
        """One container's trial for a round, and how many single-container solves it spent.

        A declared container is one solve. A made-to-measure one runs the rung chain and
        returns its trial already fabricated (docs/MADE-TO-MEASURE-CONTAINERS.md).
        """
        if container.made_to_measure is not None:
            return self._made_to_measure_trial(solver, container, sequence, items, config, stats, deadline)
        if container.deck is not None and not container.preloaded:
            return self._pallet_trial(solver, container, sequence, items, config, stats, deadline)
        return solver.pack_one(container, sequence, items, config, stats, deadline), 1

    def _pallet_trial(self, solver, container, sequence, items, config, stats, deadline):
        """Pack the deck alone first and use the overhang only when it places more.

        Every solver starts at its frame's origin, the corner of the overhang zone, so a
        frame solve overhangs even a load the deck holds, and is billed for it. The deck
        rung is the container as declared; its trial moves onto the frame unchanged. At most
        two solves; a deck rung that did not place everything proves nothing about the
        frame, so a trial that needed both is never exhaustive. A frame with fixed items
        skips the rung, since they may already overhang.
        """
        rung_config = config if config.require_placement_coordinates else replace(
            config, require_placement_coordinates=True)
        deck = container.deck
        on_deck = solver.pack_one(deck_alone(container), sequence, items, rung_config, stats, deadline)
        if on_deck.state.placement_count == len(items) or on_deck.time_limit_reached or deadline.expired:
            return _moved(container, on_deck, deck.x, deck.y), 1
        try:
            framed = solver.pack_one(container, sequence, items, rung_config, stats, deadline)
        except TimeLimitReached:
            return replace(_moved(container, on_deck, deck.x, deck.y), exhaustive=False,
                           time_limit_reached=True), 1
        if framed.state.placement_count > on_deck.state.placement_count:
            return replace(_seated(container, framed, config), exhaustive=False), 2
        return replace(_moved(container, on_deck, deck.x, deck.y), exhaustive=False,
                       time_limit_reached=framed.time_limit_reached), 2

    def _made_to_measure_trial(self, solver, container, sequence, items, config, stats, deadline):
        """Try each solving envelope in ascending order and keep the first that places every
        item; failing that, the trial this round's own key prefers, the smaller rung on a tie.

        At most four solves, two trial states alive. A compact lattice cannot describe a box
        cut to the achieved extent, so the rung solves always report coordinates (D12), and
        a rung choice is a heuristic, so the trial is never exhaustive (D13).
        """
        edges = made_to_measure.instance_edges((item.dimensions for item in items), config.clearance.ticks)
        rungs = made_to_measure.solving_envelopes(
            container.made_to_measure, made_to_measure.as_triple(container.inner_dimensions), edges)
        rung_config = config if config.require_placement_coordinates else replace(
            config, require_placement_coordinates=True)
        best = best_key = last = None
        stopped = False
        trials = 0
        for rung in rungs:
            try:
                one = solver.pack_one(made_to_measure.with_envelope(container, rung), sequence, items,
                                      rung_config, stats, deadline)
            except TimeLimitReached:
                if best is None:
                    raise
                stopped = True
                break
            trials += 1
            stopped = one.time_limit_reached
            last = one
            if one.state.placement_count:
                trial = _fabricated(container, one)
                if not _keeps_reserve(trial.state):
                    trial = _fabricated(container, one, rung)
                if one.state.placement_count == len(items):
                    return trial, trials
                key = self._round_score(trial, items, config)
                if best is None or key < best_key:
                    best, best_key = trial, key
            if stopped or deadline.expired:
                stopped = True
                break
        chosen = best if best is not None else last
        return replace(chosen, time_limit_reached=chosen.time_limit_reached or stopped), trials

    def _round_score(self, one, round_items, config, projected_cost: bool = False) -> tuple:
        """The greedy round's key for one trial, read from the container the trial built.

        A made-to-measure trial carries its fabricated box, so the key prices the box that
        ships, never the machine maximum the loop declared. The trial chain ranks
        an incomplete round's rungs by this same key.
        """
        container = one.state.container
        if (
            config.objective in ("shipping_cost", "lowest_landed_cost")
            and config.dimensional_weight_divisor is not None
        ):
            dim_weight = _billed_dimensional_weight(one.state, config)
            # `payload_ticks` and `placement_count` are lattice-aware: the
            # compact path carries no per-item placements, so summing
            # `state.placements` here priced a quantity-compressed trial as
            # tare alone and let an unpriceable container win the round.
            gross = container.tare_weight.ticks + one.state.payload_ticks
            billed = max(gross, dim_weight)
            placed = one.state.placement_count
            if config.objective == "shipping_cost":
                score = (-placed, billed, container.id)
            else:
                # Landed cost ranks the round by the money the finished score will
                # charge, not by the grams it is derived from. This loop commits
                # the trial verbatim, so its billed weight is already final and the
                # tariff can be read now; a bracket step or a minimum charge makes
                # the cheaper shipment the heavier one, and a trial the tariff
                # cannot price is unshippable rather than merely dear, so it sorts
                # behind every priceable alternative. Keys after the charge
                # mirror Rust's, so the two engines pick the same container.
                charge = (
                    container.rate_table.charge_minor_or_none(_grams(billed))
                    if container.rate_table is not None
                    else None
                )
                containers_needed = -(-len(round_items) // max(placed, 1))
                score = (
                    UNPRICEABLE_MINOR if charge is None else charge,
                    containers_needed,
                    -placed,
                    container.id,
                )
        elif projected_cost:
            # The round keeps the trial whose container, opened as often as the round's
            # items would need, costs least -- not the one that seated the most pieces. Eight
            # cubes went into one box at 1000 where two at 100 held them. O(1) per trial.
            placed = one.state.placement_count
            containers_needed = -(-len(round_items) // max(placed, 1))
            score = (container.cost_minor * containers_needed, -placed, container.cost_minor,
                     container.inner_dimensions.volume - one.state.used_volume_ticks, container.id)
        elif _ranks_by_volume(config) and isinstance(self.container_selector, DefaultContainerSelector):
            # The round keeps the trial that loaded the most volume, not the one
            # that seated the most pieces. A caller's own selector is left alone.
            used = one.state.used_volume_ticks
            score = (-used, container.cost_minor, container.inner_dimensions.volume - used, container.id)
        else:
            score = self.container_selector.score(container, one)
        return score

    def _across_containers_greedy(self, solver, items, containers, config, stats, deadline, opened):
        """The greedy container plan; under `lowest_cost`, the cheaper of two.

        Opening the container that seats the most pieces is right when one box holds the
        order, and opening the one whose projected cost is least is right when several
        cheap boxes hold it: on 73 conformance requests each lost to the other somewhere.
        Both plans are built and the objective's own score keeps the better, the first on a
        tie, so no answer costs more than before. Twice the container-planning work, for
        this objective only.

        A limit that stops the second plan leaves the first one standing and marks the start
        as cut: with more budget the second might have cost less, and that flag is the only
        thing that tells the caller so.
        """
        plan = self._greedy_plan(solver, items, containers, config, stats, deadline, opened, False)
        if config.objective != "lowest_cost" or not isinstance(self.container_selector, DefaultContainerSelector):
            return plan
        if plan[3] or not _projected_cost_can_beat(plan[0], containers):
            return plan
        projected = self._greedy_plan(solver, items, containers, config, stats, deadline, opened, True)
        if projected[3]:
            packed, unpacked, _, _, dominant_lattice = plan
            return packed, unpacked, False, True, dominant_lattice
        first = self._score_plan(plan[0], tuple(u.instance for u in plan[1]), config)
        second = self._score_plan(projected[0], tuple(u.instance for u in projected[1]), config)
        return projected if second < first else plan

    def _greedy_plan(self, solver, items, containers, config, stats, deadline, opened, projected_cost):
        start, reached = opened
        remaining = list(start.remaining); packed = list(start.packed)
        exhaustive = start.exhaustive; dominant_lattice = start.dominant_lattice
        inventory = dict(start.inventory); sequences = dict(start.sequences)
        maximum = config.max_containers if config.max_containers is not None else sum(c.quantity if c.quantity is not None else len(items) for c in containers)
        ordered_containers = sorted(containers, key=lambda c: (c.cost_minor, c.inner_dimensions.volume, c.id))
        while remaining and len(packed) < maximum and not reached:
            if deadline.expired: reached = True; break
            # `remaining` is immutable across one selection round, so the tuple the
            # per-template trials receive is built once per round, not once per
            # template; the winner is tracked as a running first-minimum instead of
            # retaining every trial's full container state until the round ends.
            round_items = tuple(remaining)
            best_score = best = None
            for container in ordered_containers:
                if inventory[container.id] is not None and inventory[container.id] <= 0: continue
                try:
                    one, _ = self._trial(solver, container, sequences[container.id] + 1, round_items, config, stats, deadline)
                except TimeLimitReached:
                    reached = True
                    break
                if one.time_limit_reached:
                    reached = True
                if one.state.placement_count == 0:
                    if reached:
                        break
                    continue
                score = self._round_score(one, round_items, config, projected_cost)
                if best_score is None or score < best_score:
                    best_score, best = score, one
                if reached:
                    break
            if best is None: break
            c = best.state.container; sequences[c.id] += 1
            if trace.active():
                trace.emit({"type": "container_selection", "container_id": c.id, "sequence": sequences[c.id], "cost_minor": c.cost_minor, "reason": "cheapest_eligible"})
            exhaustive = exhaustive and best.exhaustive
            dominant_lattice = dominant_lattice and best.dominant_lattice
            if inventory[c.id] is not None: inventory[c.id] -= 1
            committed, ids = self._packed_state(best.state)
            packed.append(committed)
            remaining = [i for i in remaining if i.id not in ids]
            if reached: break
        unpacked = []
        opened = self._opened_by_type(packed)
        for instance in remaining:
            reason, details = self._unpacked_reason(instance, containers, config, reached)
            if reason == "no_feasible_placement" and self._support_is_the_blocker(instance, packed, config):
                reason = "insufficient_support"
            if reason == "no_feasible_placement":
                reason = self._limit_reason(instance, containers, opened, config) or reason
            unpacked.append(UnpackedItem(instance, reason, details))
        # `RawSolution.exhaustive` is a hint for extension scorers, not a proof: the result's
        # `optimal` status comes only from attaining the lower bound (`packer._stated_optimality`).
        proven = exhaustive and not reached and not unpacked and len(packed) == 1
        return tuple(packed), tuple(unpacked), proven, reached, dominant_lattice
