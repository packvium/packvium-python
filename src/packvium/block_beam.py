"""Beam search over single-type blocks in maximal free spaces, on integers alone.

A state is one partly loaded container: its maximal free spaces, the pieces still left and
the blocks set so far. A step takes the free space nearest a container corner, ranks every
block that fits there by `_fitness`, and sets one in that corner. A state is worth what a
greedy completion of it loads, and the beam keeps the best states of each depth.

The search knows nothing of items, rotations or results: `solvers.BlockBeamSolver` turns a
request into `BlockType`s and the answer back into placements. It reads no clock and draws
nothing at random, and every ranking ends on a total key, so equal input gives equal output.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import NamedTuple

from ._compat import dataclass

Extents = tuple[int, int, int]
Box = tuple[int, int, int, int, int, int]
"""`x1, y1, z1, x2, y2, z2`."""

#: Free spaces one state keeps, the cap the per-item maximal-space solver has.
MAX_SPACES = 256
#: Longest container side, in the pieces' common divisor, whose reachable lengths are tabled.
REACH_TABLE_LIMIT = 4096
#: Sets of remaining types whose reachable lengths one search remembers. The memo only saves
#: arithmetic, so a full one is simply not added to.
REACH_MEMO_LIMIT = 4096
#: Fractional bits of `log2_fixed`.
LOG_FRACTION_BITS = 16
#: Mantissa bits of `log2_fixed`: a square stays below 2**53, exact in a double as well.
LOG_MANTISSA_BITS = 26

_AXES = (0, 1, 2)
_FILL_ORDERS = ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))


@dataclass(frozen=True, slots=True)
class BlockType:
    """One item type as the search sees it."""

    forms: tuple[Extents, ...]
    """Each allowed orientation's envelope."""
    volume: int
    weight: int
    count: int


class Block(NamedTuple):
    """A solid lattice of `counts` pieces of one type in one form, at `box`."""

    type_index: int
    form_index: int
    counts: Extents
    box: Box


class _State(NamedTuple):
    spaces: tuple[Box, ...]
    remaining: tuple[int, ...]
    blocks: tuple[Block, ...]
    pieces: int
    volume: int
    weight: int


class _Shape(NamedTuple):
    """A block before it has a place: the ranking's canonical order, smaller first."""

    negative_volume: int
    box_volume: int
    size: Extents
    type_index: int
    form_index: int


def log2_fixed(value: int) -> int:
    """`log2(value)` for `value >= 1`, in units of `2**-LOG_FRACTION_BITS`, rounded down.

    The value is first cut to its `LOG_MANTISSA_BITS` leading bits; each fractional bit then
    squares the mantissa and keeps the same number of bits. Integer steps only, so every
    language gives the same number. O(1).
    """
    exponent = value.bit_length() - 1
    shift = exponent - (LOG_MANTISSA_BITS - 1)
    mantissa = value >> shift if shift > 0 else value << -shift
    result = exponent
    for _ in range(LOG_FRACTION_BITS):
        mantissa = (mantissa * mantissa) >> (LOG_MANTISSA_BITS - 1)
        result <<= 1
        if mantissa >> LOG_MANTISSA_BITS:
            mantissa >>= 1
            result |= 1
    return result


def reachable_lengths(limit: int, lengths: Sequence[int]) -> list[int]:
    """For each `v` up to `limit`, the longest sum of `lengths`, repeats allowed, within `v`.

    O(limit * len(lengths)) time and O(limit) space.
    """
    reachable = [True] + [False] * limit
    longest = [0] * (limit + 1)
    for value in range(1, limit + 1):
        reachable[value] = any(value >= length and reachable[value - length] for length in lengths)
        longest[value] = value if reachable[value] else longest[value - 1]
    return longest


class _Reach(NamedTuple):
    """What the remaining types can still fill of a gap, per axis."""

    divisors: Extents
    tables: tuple[tuple[int, ...] | None, ...]
    shortest: Extents

    def usable(self, axis: int, gap: int) -> int:
        """The part of `gap` pieces laid end to end can use; all of it, once any piece fits,
        on an axis too long to table."""
        table = self.tables[axis]
        if table is None:
            return gap if gap >= self.shortest[axis] else 0
        divisor = self.divisors[axis]
        return table[gap // divisor] * divisor


class BlockBeamSearch:
    """One container's search. `spend` is asked before every node and ends the search by
    answering `False`; a node is one choice of a space and its ranked blocks.

    With `T` types of `R` forms, `S` spaces and `B` blocks set, a node is
    `O(S + T * R * log(T * R) + B)` and setting a block `O(S^2)`; a pass of width `w` over `d`
    depths runs at most `w^2 * d` completions of `d` nodes. States take `O(w * (S + B + T))`.
    """

    def __init__(self, container: Extents, types: Sequence[BlockType], *, max_pieces: int | None,
                 max_weight: int | None, by_volume: bool, spend: Callable[[], bool]):
        self._container = container
        self._types = tuple(types)
        self._container_volume = container[0] * container[1] * container[2]
        self._max_pieces = max_pieces
        self._max_weight = max_weight
        self._by_volume = by_volume
        self._spend = spend
        self._stopped = False
        self._pruned = False
        self._reaches: dict[tuple[bool, ...], _Reach] = {}
        forms = [form for block_type in self._types for form in block_type.forms]
        self._shortest = tuple(min((form[axis] for form in forms), default=1) for axis in _AXES)

    def run(self) -> tuple[Block, ...]:
        """The best load found, its blocks in the order they were set.

        Passes of width 1, 2, 4... run until one keeps every state it met, everything is
        loaded, or `spend` refuses. The order of the work does not depend on where it will be
        stopped and an answer is only ever replaced by a better one, so more nodes never
        return a worse load.
        """
        root = _State(((0, 0, 0, *self._container),), tuple(t.count for t in self._types), (), 0, 0, 0)
        best = greedy = self._complete(root)
        width = 1
        while not self._stopped and any(best.remaining):
            width *= 2
            self._pruned = False
            best = self._pass(root, greedy, best, width)
            if not self._pruned:
                break
        return best.blocks

    def _worth(self, state: _State) -> tuple[int, int]:
        return (state.volume, state.pieces) if self._by_volume else (state.pieces, state.volume)

    def _pass(self, root: _State, greedy: _State, best: _State, width: int) -> _State:
        frontier = [(root, greedy)]
        while frontier and not self._stopped:
            children: list[tuple[_State, _State]] = []
            for state, completed in frontier:
                for rank, child in enumerate(self._children(state, width)):
                    # The leading child is the step the completion of its parent took.
                    done = completed if rank == 0 else self._complete(child)
                    if self._worth(done) > self._worth(best):
                        best = done
                    children.append((child, done))
                    if self._stopped:
                        return best
            frontier = self._leaders(children, width)
        return best

    def _leaders(self, children: list[tuple[_State, _State]], width: int) -> list[tuple[_State, _State]]:
        """The `width` children worth most, one for each distinct remainder of the search."""
        def key(pair: tuple[_State, _State]) -> tuple:
            first, second = self._worth(pair[1])
            return -first, -second, pair[0].remaining, pair[0].spaces

        kept: list[tuple[_State, _State]] = []
        seen: set[tuple] = set()
        for pair in sorted(children, key=key):
            signature = (pair[0].remaining, pair[0].spaces)
            if signature in seen:
                continue
            if len(kept) == width:
                self._pruned = True
                break
            seen.add(signature)
            kept.append(pair)
        return kept

    def _complete(self, state: _State) -> _State:
        while children := self._children(state, 1):
            state = children[0]
        return state

    def _children(self, state: _State, width: int) -> list[_State]:
        """The states after each of the `width` leading blocks of the next space that takes any."""
        spaces = state.spaces
        room = self._room(state)
        while spaces and any(room):
            if self._stopped or not self._spend():
                self._stopped = True
                return []
            space, high = self._next_space(spaces)
            shapes = self._shapes(space, room)
            if shapes:
                # A completion takes one block by design; only a pass that leaves some behind
                # has reason to widen.
                if 1 < width < len(shapes):
                    self._pruned = True
                ranked = self._ranked(state, space, high, shapes)
                return [self._set(state, spaces, space, high, shape) for shape in ranked[:width]]
            spaces = tuple(other for other in spaces if other != space)
        return []

    def _room(self, state: _State) -> list[int]:
        """How many pieces of each type one block may take: stock, piece limit and payload."""
        room = list(state.remaining)
        if self._max_pieces is not None:
            left = self._max_pieces - state.pieces
            room = [min(count, left) for count in room]
        if self._max_weight is not None:
            payload = self._max_weight - state.weight
            room = [
                min(count, payload // block_type.weight) if block_type.weight > 0 else count
                for count, block_type in zip(room, self._types)
            ]
        return room

    def _next_space(self, spaces: Sequence[Box]) -> tuple[Box, tuple[bool, bool, bool]]:
        """The space nearest a container corner, and the axes on which that corner is the far
        one. The floor is always near: a block never hangs from the roof."""
        length, width, _ = self._container

        def key(space: Box) -> tuple:
            x1, y1, z1, x2, y2, z2 = space
            distances = sorted((min(x1, length - x2), min(y1, width - y2), z1))
            return distances, -(x2 - x1) * (y2 - y1) * (z2 - z1), space

        space = min(spaces, key=key)
        return space, (length - space[3] < space[0], width - space[4] < space[1], False)

    def _shapes(self, space: Box, room: Sequence[int]) -> list[_Shape]:
        """Every block that fills its lattice in some axis order without passing `room`."""
        length, width, height = space[3] - space[0], space[4] - space[1], space[5] - space[2]
        shapes = []
        for type_index, limit in enumerate(room):
            if limit <= 0:
                continue
            piece = self._types[type_index].volume
            for form_index, (a, b, c) in enumerate(self._types[type_index].forms):
                fits = (min(length // a, limit), min(width // b, limit), min(height // c, limit))
                if not (fits[0] and fits[1] and fits[2]):
                    continue
                if fits[0] * fits[1] * fits[2] <= limit:
                    lattices = {fits}
                else:
                    lattices = {_filled(order, fits, limit) for order in _FILL_ORDERS}
                for nx, ny, nz in lattices:
                    size = (nx * a, ny * b, nz * c)
                    shapes.append(_Shape(-piece * nx * ny * nz, size[0] * size[1] * size[2], size,
                                         type_index, form_index))
        return shapes

    def _ranked(self, state: _State, space: Box, high: tuple[bool, bool, bool],
                shapes: list[_Shape]) -> list[_Shape]:
        """`shapes` by falling fitness, then in canonical order.

        The fitness is `V * C^4 * L^3 * N^-1/2` until 67.4 % of the container is loaded and
        `V * C^2 * L^1.5 * N^-1/2` after: `V` the pieces' volume, `C` the share of the block's
        surface on a wall or another block, `L` the space's length, width and height as far as
        the block and the remaining pieces can use them, multiplied, `N` the piece count. The
        exponents were chosen by measurement and are all halves, so twice the logarithm is
        a sum of whole multiples of `log2_fixed`.
        """
        dense = state.volume * 1000 >= 674 * self._container_volume
        contact_weight, usable_weight = (4, 3) if dense else (8, 6)
        reach = self._reach(state.remaining)
        size = (space[3] - space[0], space[4] - space[1], space[5] - space[2])
        faces = self._faces(state.blocks, space, high)
        lengths: tuple[dict[int, int], ...] = ({}, {}, {})
        areas: tuple[dict[tuple[int, int], int], ...] = ({}, {}, {}, {}, {}, {})
        scored = []
        for shape in shapes:
            extents = shape.size
            usable = 0
            for axis in _AXES:
                extent = extents[axis]
                known = lengths[axis].get(extent)
                if known is None:
                    known = log2_fixed(extent + reach.usable(axis, size[axis] - extent))
                    lengths[axis][extent] = known
                usable += known
            contact = 0
            for axis in _AXES:
                section = (extents[(axis + 1) % 3], extents[(axis + 2) % 3])
                for side in (axis, axis + 3) if extents[axis] == size[axis] else (axis,):
                    area = areas[side].get(section)
                    if area is None:
                        area = _covered(faces[side], section)
                        areas[side][section] = area
                    contact += area
            if contact == 0:
                scored.append((1, 0, shape))
                continue
            surface = 2 * (extents[0] * extents[1] + extents[0] * extents[2] + extents[1] * extents[2])
            pieces = -shape.negative_volume // self._types[shape.type_index].volume
            fitness = (2 * log2_fixed(-shape.negative_volume)
                       + contact_weight * (log2_fixed(contact) - log2_fixed(surface))
                       + usable_weight * usable - log2_fixed(pieces))
            scored.append((0, -fitness, shape))
        scored.sort()
        return [shape for _, _, shape in scored]

    def _faces(self, blocks: Sequence[Block], space: Box,
               high: tuple[bool, bool, bool]) -> list[list[tuple[int, int, int, int]] | None]:
        """What lies against each side of `space`, the three sides a block is set on first.

        `None` is a container wall; otherwise the rectangles of block faces, measured from the
        corner the block is set in. A block inside the space touches a far side only by
        reaching it, so these six planes hold every contact there can be.
        """
        faces: list[list[tuple[int, int, int, int]] | None] = []
        for far in (False, True):
            for axis in _AXES:
                at_high = high[axis] != far
                plane = space[axis + 3] if at_high else space[axis]
                if plane == (self._container[axis] if at_high else 0):
                    faces.append(None)
                    continue
                touching = axis if at_high else axis + 3
                u, v = (axis + 1) % 3, (axis + 2) % 3
                rectangles = []
                for block in blocks:
                    box = block.box
                    if box[touching] != plane:
                        continue
                    u1, u2 = max(box[u], space[u]), min(box[u + 3], space[u + 3])
                    v1, v2 = max(box[v], space[v]), min(box[v + 3], space[v + 3])
                    if u1 >= u2 or v1 >= v2:
                        continue
                    rectangles.append((
                        *((space[u + 3] - u2, space[u + 3] - u1) if high[u] else (u1 - space[u], u2 - space[u])),
                        *((space[v + 3] - v2, space[v + 3] - v1) if high[v] else (v1 - space[v], v2 - space[v])),
                    ))
                faces.append(rectangles)
        return faces

    def _reach(self, remaining: Sequence[int]) -> _Reach:
        present = tuple(count > 0 for count in remaining)
        known = self._reaches.get(present)
        if known is None:
            known = self._reach_of(present)
            if len(self._reaches) < REACH_MEMO_LIMIT:
                self._reaches[present] = known
        return known

    def _reach_of(self, present: Sequence[bool]) -> _Reach:
        divisors, tables, shortest = [], [], []
        for axis in _AXES:
            lengths = sorted({
                form[axis] for block_type, there in zip(self._types, present) if there
                for form in block_type.forms
            })
            divisor = 0
            for length in lengths:
                divisor = _common_divisor(length, divisor)
            limit = self._container[axis] // divisor
            divisors.append(divisor)
            shortest.append(lengths[0])
            tables.append(tuple(reachable_lengths(limit, [length // divisor for length in lengths]))
                          if limit <= REACH_TABLE_LIMIT else None)
        return _Reach(tuple(divisors), tuple(tables), tuple(shortest))

    def _set(self, state: _State, spaces: Sequence[Box], space: Box, high: tuple[bool, bool, bool],
             shape: _Shape) -> _State:
        low = [space[axis + 3] - shape.size[axis] if high[axis] else space[axis] for axis in _AXES]
        box = (low[0], low[1], low[2],
               low[0] + shape.size[0], low[1] + shape.size[1], low[2] + shape.size[2])
        block_type = self._types[shape.type_index]
        form = block_type.forms[shape.form_index]
        counts = (shape.size[0] // form[0], shape.size[1] // form[1], shape.size[2] // form[2])
        pieces = counts[0] * counts[1] * counts[2]
        remaining = list(state.remaining)
        remaining[shape.type_index] -= pieces
        return _State(
            _carve(spaces, box, self._shortest), tuple(remaining),
            (*state.blocks, Block(shape.type_index, shape.form_index, counts, box)),
            state.pieces + pieces, state.volume - shape.negative_volume,
            state.weight + pieces * block_type.weight,
        )


def _common_divisor(first: int, second: int) -> int:
    while second:
        first, second = second, first % second
    return first


def _filled(order: Extents, fits: Extents, limit: int) -> Extents:
    """The lattice that fills its axes in `order`, each as far as `limit` pieces allow."""
    counts = [0, 0, 0]
    for axis in order:
        counts[axis] = min(fits[axis], limit)
        limit //= counts[axis]
    return counts[0], counts[1], counts[2]


def _covered(rectangles: Sequence[tuple[int, int, int, int]] | None, section: tuple[int, int]) -> int:
    """The area of a `section` set in the corner that lies on `rectangles`, which never overlap."""
    if rectangles is None:
        return section[0] * section[1]
    area = 0
    for u1, u2, v1, v2 in rectangles:
        if u1 < section[0] and v1 < section[1]:
            area += (min(u2, section[0]) - u1) * (min(v2, section[1]) - v1)
    return area


def _carve(spaces: Sequence[Box], box: Box, shortest: Extents) -> tuple[Box, ...]:
    """The maximal free spaces left once `box` is taken, sorted, without the slabs too thin for
    any piece. The spaces that `box` misses cannot contain each other, so only the new slabs
    are checked: O(new * S)."""
    kept: list[Box] = []
    slabs: set[Box] = set()
    bx1, by1, bz1, bx2, by2, bz2 = box
    for space in spaces:
        x1, y1, z1, x2, y2, z2 = space
        if x1 >= bx2 or bx1 >= x2 or y1 >= by2 or by1 >= y2 or z1 >= bz2 or bz1 >= z2:
            kept.append(space)
            continue
        if bx1 - x1 >= shortest[0]:
            slabs.add((x1, y1, z1, bx1, y2, z2))
        if x2 - bx2 >= shortest[0]:
            slabs.add((bx2, y1, z1, x2, y2, z2))
        if by1 - y1 >= shortest[1]:
            slabs.add((x1, y1, z1, x2, by1, z2))
        if y2 - by2 >= shortest[1]:
            slabs.add((x1, by2, z1, x2, y2, z2))
        if bz1 - z1 >= shortest[2]:
            slabs.add((x1, y1, z1, x2, y2, bz1))
        if z2 - bz2 >= shortest[2]:
            slabs.add((x1, y1, bz2, x2, y2, z2))
    whole = (*kept, *slabs)
    spaces_left = kept + [slab for slab in slabs if not _is_contained(slab, whole)]
    if len(spaces_left) > MAX_SPACES:
        spaces_left.sort(key=lambda s: (-(s[3] - s[0]) * (s[4] - s[1]) * (s[5] - s[2]), s))
        del spaces_left[MAX_SPACES:]
    return tuple(sorted(spaces_left))


def _is_contained(slab: Box, spaces: Sequence[Box]) -> bool:
    x1, y1, z1, x2, y2, z2 = slab
    for other in spaces:
        if (other[0] <= x1 and other[1] <= y1 and other[2] <= z1
                and other[3] >= x2 and other[4] >= y2 and other[5] >= z2 and other != slab):
            return True
    return False
