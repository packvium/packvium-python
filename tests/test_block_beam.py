"""The block beam search and the start that adds it, which is off by default."""
from __future__ import annotations

from itertools import combinations

import pytest

from packvium import solvers
from packvium.block_beam import (REACH_TABLE_LIMIT, BlockBeamSearch, BlockType, log2_fixed,
                                 reachable_lengths)
from packvium.serialization import pack_from_dict

CONTAINER = (587, 233, 220)
CARTONS = ((108, 76, 30, 40), (110, 43, 25, 33), (92, 81, 55, 39))


def turned(length, width, height):
    return ((length, width, height), (length, height, width), (width, length, height),
            (width, height, length), (height, length, width), (height, width, length))


def types_of(cartons, weight=1):
    return [BlockType(turned(a, b, c), a * b * c, weight, count) for a, b, c, count in cartons]


def search(nodes, container=CONTAINER, types=None, *, by_volume=True, max_pieces=None, max_weight=None):
    left = [nodes]

    def spend():
        if left[0] == 0:
            return False
        left[0] -= 1
        return True

    types = types_of(CARTONS) if types is None else types
    blocks = BlockBeamSearch(container, types, max_pieces=max_pieces, max_weight=max_weight,
                             by_volume=by_volume, spend=spend).run()
    return blocks, nodes - left[0]


def pieces(blocks):
    return sum(nx * ny * nz for _, _, (nx, ny, nz), _ in blocks)


def volume(blocks):
    return sum((b[3] - b[0]) * (b[4] - b[1]) * (b[5] - b[2]) for *_, b in blocks)


def summary(blocks):
    return [(block.type_index, block.form_index, *block.counts, *block.box[:3]) for block in blocks]


@pytest.mark.parametrize(("value", "expected"), [
    (1, 0), (2, 1 << 16), (3, 103872), (1000, 653117), (2 ** 100, 100 << 16), (10 ** 30, 6531176),
])
def test_the_fixed_logarithm_has_the_same_bits_in_every_language(value, expected):
    assert log2_fixed(value) == expected


def test_reachable_lengths_repeat_and_mix_pieces():
    assert reachable_lengths(11, [3, 5]) == [0, 0, 0, 3, 3, 5, 6, 6, 8, 9, 10, 11]


@pytest.mark.parametrize("nodes", [5, 60, 2000])
def test_blocks_stay_inside_apart_and_within_stock(nodes):
    blocks, spent = search(nodes)
    assert blocks and spent <= nodes
    for block in blocks:
        assert all(0 <= block.box[axis] and block.box[axis + 3] <= CONTAINER[axis] for axis in range(3))
    for first, second in combinations((block.box for block in blocks), 2):
        assert any(first[a + 3] <= second[a] or second[a + 3] <= first[a] for a in range(3))
    for index, (*_, stock) in enumerate(CARTONS):
        assert pieces([block for block in blocks if block.type_index == index]) <= stock


@pytest.mark.parametrize("by_volume", [True, False])
def test_more_nodes_never_return_a_worse_load(by_volume):
    def worth(blocks):
        return (volume(blocks), pieces(blocks)) if by_volume else (pieces(blocks), volume(blocks))

    loads = [worth(search(nodes, by_volume=by_volume)[0]) for nodes in (0, 1, 3, 10, 40, 200, 1000, 4000)]
    assert loads == sorted(loads)
    assert loads[-1] > loads[4]


def test_the_piece_and_payload_limits_hold():
    by_count, _ = search(300, max_pieces=17)
    assert pieces(by_count) == 17
    by_weight, _ = search(300, types=types_of(CARTONS, weight=7), max_weight=100)
    assert pieces(by_weight) == 14


def test_a_search_that_met_every_state_ends_by_itself():
    blocks, spent = search(100_000, (10, 10, 10), [BlockType(((6, 10, 10),), 600, 1, 3)])
    assert pieces(blocks) == 1
    assert spent < 20


def test_a_small_load_of_two_types_ends_by_itself_too():
    types = types_of(((6, 5, 4, 2), (7, 3, 2, 2)))
    blocks, spent = search(1_000_000, (10, 9, 8), types, max_pieces=3)
    assert pieces(blocks) == 3
    assert spent < 1_000_000


def test_a_full_load_ends_the_search():
    blocks, spent = search(100_000, (10, 10, 10), [BlockType(((5, 5, 5),), 125, 0, 8)])
    assert summary(blocks) == [(0, 0, 2, 2, 2, 0, 0, 0)]
    assert spent == 1


def test_a_container_too_long_to_table_is_still_loaded():
    side = 7 * REACH_TABLE_LIMIT
    blocks, _ = search(200, (side, 10, 10), [BlockType(((3, 10, 10),), 300, 1, side),
                                             BlockType(((side - 1, 10, 10),), 100 * (side - 1), 1, 1)])
    assert volume(blocks) == 100 * (side - 1)


# The Rust core pins the same loads (`block_beam.rs`), so the two searches cannot drift apart.
# Each block is its type, its form, its counts per axis and its lowest corner.
SHARED_LOADS = {
    "free": ({"nodes": 2000}, [
        (2, 0, 6, 1, 4, 0, 0, 0), (2, 2, 3, 1, 4, 0, 141, 0), (1, 3, 2, 6, 2, 501, 83, 0),
        (0, 5, 1, 1, 2, 557, 0, 0), (0, 3, 6, 2, 2, 0, 81, 0), (2, 4, 3, 1, 1, 336, 141, 0),
        (0, 3, 1, 3, 2, 243, 143, 0), (0, 3, 2, 3, 1, 349, 143, 81), (1, 3, 1, 2, 2, 458, 81, 0),
        (0, 5, 1, 1, 1, 319, 157, 81), (0, 0, 1, 1, 1, 393, 157, 189),
    ]),
    "count_first_with_payload": ({"nodes": 700, "by_volume": False, "max_weight": 500, "weight": 9}, [
        (2, 2, 7, 1, 4, 0, 0, 0), (2, 5, 10, 1, 1, 0, 152, 0), (0, 4, 1, 1, 2, 557, 125, 0),
        (0, 3, 7, 2, 1, 0, 92, 0), (2, 0, 1, 1, 1, 0, 152, 92),
    ]),
    "untabled_axis": ({"nodes": 300, "container": (99991, 40, 40),
                       "cartons": ((9973, 20, 20, 9), (7919, 40, 13, 21), (5003, 31, 9, 60))}, [
        (0, 0, 2, 2, 2, 0, 0, 0), (1, 1, 7, 3, 1, 44558, 0, 0), (2, 0, 4, 1, 4, 19946, 0, 0),
        (2, 1, 4, 1, 1, 19946, 31, 0),
    ]),
}


@pytest.mark.parametrize("name", SHARED_LOADS)
def test_the_load_the_rust_core_pins_too(name):
    options, expected = SHARED_LOADS[name]
    options = dict(options)
    types = types_of(options.pop("cartons", CARTONS), options.pop("weight", 1))
    assert summary(search(options.pop("nodes"), types=types, **options)[0]) == expected


def request(objective="maximum_volume", profile="quality", **changes):
    return {
        "items": [
            {"id": f"carton-{index}", "dimensions": {"length": a, "width": b, "height": c},
             "weight": 100, "quantity": count}
            for index, (a, b, c, count) in enumerate(CARTONS)
        ],
        "containers": [{"id": "truck", "inner_dimensions": dict(zip(("length", "width", "height"), CONTAINER)),
                        "quantity": 1}],
        "configuration": {"solver_profile": profile, "objective": objective, "multi_start_orders": 1,
                          "time_limit_ms": 60_000,
                          "effort_budget": {"max_candidates_evaluated": 3000, "max_search_nodes": 20_000}},
        **changes,
    }


def starts(result):
    return [start["id"] for start in result["termination"]["starts"]]


def beam_starts(result):
    return [name for name in starts(result) if name.startswith("block_beam")]


def without_durations(value):
    if isinstance(value, dict):
        return {key: without_durations(inner) for key, inner in value.items() if key != "duration_ms"}
    return [without_durations(inner) for inner in value] if isinstance(value, list) else value


@pytest.fixture
def beam_on(monkeypatch):
    monkeypatch.setattr(solvers, "BLOCK_BEAM_START", True)


def test_the_start_is_off_unless_the_engine_switches_it_on():
    assert solvers.BLOCK_BEAM_START is False
    assert beam_starts(pack_from_dict(request())) == []


def test_the_name_is_not_one_a_caller_may_pass():
    assert solvers.BlockBeamSolver.name not in solvers.SOLVER_FACTORIES


@pytest.mark.parametrize(("profile", "objective", "expected"), [
    ("quality", "maximum_volume", 1), ("quality", "default", 1),
    ("balanced", "maximum_volume", 1), ("balanced", "default", 0), ("fast", "maximum_volume", 0),
])
def test_the_start_ends_the_portfolios_that_look_for_density(beam_on, profile, objective, expected):
    result = pack_from_dict(request(objective, profile))
    assert len(beam_starts(result)) == expected
    if expected:
        assert starts(result)[-1].startswith("block_beam")


def test_the_start_loads_more_and_answers_the_same_twice(monkeypatch):
    own = pack_from_dict(request())
    monkeypatch.setattr(solvers, "BLOCK_BEAM_START", True)
    first, second = (pack_from_dict(request()) for _ in range(2))
    assert without_durations(first) == without_durations(second)
    assert first["algorithm"]["solver"].startswith("block_beam")
    assert first["score"] < own["score"]


def test_the_listing_of_the_items_does_not_matter(beam_on):
    turned_round = request()
    turned_round["items"].reverse()
    assert pack_from_dict(turned_round)["containers"] == pack_from_dict(request())["containers"]


@pytest.mark.parametrize("change", [
    {"minimum_support_ratio": 0.5}, {"solvers": ["extreme_points"]},
])
def test_the_start_stays_out_where_blocks_cannot_honour_the_request(beam_on, change):
    asked = request()
    asked["configuration"].update(change)
    assert beam_starts(pack_from_dict(asked)) == []


def test_the_start_stays_out_where_the_items_do_not_lead_alike(beam_on):
    asked = request()
    asked["items"][0]["priority"] = 5
    assert beam_starts(pack_from_dict(asked)) == []


def test_a_restart_budget_drops_the_start_first(beam_on):
    asked = request()
    asked["configuration"]["effort_budget"]["max_restarts"] = 2
    assert beam_starts(pack_from_dict(asked)) == []


@pytest.mark.parametrize("profile, objective, limit, value, expected", [
    ("balanced", "maximum_volume", "max_search_nodes", 40_000, ([56, 17], 1_002, 73, 73, 209_651)),
    ("quality", "default", "max_search_nodes", 40_000, ([63, 10], 10_002, 73, 73, 272_455)),
    ("quality", "default", "max_search_nodes", 1, ([36], 1, 36, 36, 294_303)),
    ("quality", "default", "max_search_nodes", 3_000, ([63], 3_000, 63, 63, 351_279)),
    ("quality", "default", "max_placement_attempts", 5, ([5], 258, 5, 5, 66_109)),
    ("quality", "default", "max_candidates_evaluated", 70, ([63, 7], 12_952, 70, 70, 297_607)),
])
def test_the_loads_the_rust_core_pins_under_every_limit(
        beam_on, monkeypatch, profile, objective, limit, value, expected):
    """The same rows as `the_block_beam_loads_what_python_loads_under_every_limit` in Rust: pieces in
    each container, nodes, attempts, candidates and a digest of every position and size."""
    def only_the_beam(self, items, config, containers=()):
        return [(self._block_beam_start(items, config, containers), *self._orders(items, config)[0])]

    monkeypatch.setattr(solvers.SolverOrchestrator, "_starts", only_the_beam)
    # Rust pins the search alone, before an order the budget cut is finished.
    monkeypatch.setattr(solvers.SolverOrchestrator, "_finished_order", lambda self, raw, *rest: raw)
    result = pack_from_dict({
        "units": {"length": "mm"},
        "configuration": {"solver_profile": profile, "objective": objective, "time_limit_ms": 60_000,
                          "clearance": "1", "effort_budget": {limit: value}},
        "items": [
            {"id": "a", "quantity": 40, "weight": {"value": "7", "unit": "g"},
             "dimensions": {"length": "108", "width": "76", "height": "30"}},
            {"id": "b", "quantity": 33, "weight": {"value": "5", "unit": "g"},
             "dimensions": {"length": "110", "width": "43", "height": "25"}},
        ],
        "containers": [{"id": "box", "quantity": 2, "max_payload": {"value": "400", "unit": "g"},
                        "inner_dimensions": {"length": "300", "width": "233", "height": "200"}}],
    })
    digest = 0
    for container in result["containers"]:
        for placed in container["placements"]:
            values = (ord(placed["item_type"]),
                      *(int(placed["position"][axis]["value"]) for axis in ("x", "y", "z")),
                      *(int(placed["dimensions"][axis]["value"]) for axis in ("length", "width", "height")))
            for number in values:
                digest = (digest * 31 + number) % 1_000_003
    algorithm = result["algorithm"]
    assert ([len(container["placements"]) for container in result["containers"]],
            algorithm["metrics"]["search_nodes_expanded"], algorithm["placements_attempted"],
            algorithm["candidates_evaluated"], digest) == expected


def test_members_report_the_support_they_have(beam_on):
    result = pack_from_dict(request())
    placements = result["containers"][0]["placements"]
    assert all(0 <= float(placement["support_ratio"]) <= 1 for placement in placements)
    assert all(
        placement["support_ratio"] == "1.000000" for placement in placements
        if placement["position"]["z"]["ticks"] == 0
    )


@pytest.mark.parametrize("cap", ["max_placement_attempts", "max_candidates_evaluated"])
def test_more_nodes_do_not_worsen_the_committed_load(beam_on, monkeypatch, cap):
    def only_the_beam(self, items, config, containers=()):
        return [(self._block_beam_start(items, config, containers), *self._orders(items, config)[0])]

    monkeypatch.setattr(solvers.SolverOrchestrator, "_starts", only_the_beam)
    monkeypatch.setattr(solvers.SolverOrchestrator, "_finished_order", lambda self, raw, *rest: raw)

    def size(edges):
        return dict(zip(("length", "width", "height"), map(str, edges)))

    def volume_at(nodes):
        stock = [("A", 8, (2, 2, 1)), ("B", 5, (1, 2, 5)), ("C", 5, (5, 5, 5))]
        result = pack_from_dict({
            "configuration": {"solver_profile": "quality", "objective": "maximum_volume",
                              "time_limit_ms": 60000, "effort_budget": {cap: 2, "max_search_nodes": nodes}},
            "items": [{"id": name, "quantity": quantity, "dimensions": size(edges), "allowed_rotations": ["LWH"]}
                      for name, quantity, edges in stock],
            "containers": [{"id": "box", "quantity": 1, "inner_dimensions": size((7, 6, 6))}],
        })
        placements = result["containers"][0]["placements"]
        assert result["algorithm"]["effort_limit_reached"]
        assert len(placements) <= 2
        return sum({"A": 4, "B": 10, "C": 125}[p["item_type"]] for p in placements)

    assert volume_at(20) >= volume_at(10) >= 135
