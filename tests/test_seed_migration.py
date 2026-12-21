"""Moving a 1.13 seed into the 1.14 range (D-5 of the 2026-12-14 audit).

1.13 accepted any integer as `configuration.seed`; 1.14 admits an exact integer within plus or
minus 2^53 - 1. The built-in orderings read only the seed's residue modulo 2^31, so a
caller can pass the residue instead. What that does not preserve is pinned here as well: the
echoed seed, and what a custom ordering strategy is handed. Every comparison is of counted work
and placements, never of a clock: the effort budget stops the search, not the time limit.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from packvium import ExtensionRegistry, Packer, PackingConfig, pack_from_dict
from packvium._request_error import InvalidRequestError
from packvium.solvers import DeterministicRandom, SolverOrchestrator

from support import container, item

MODULUS = 1 << 31


def items_of(items):
    return tuple(instance for one in items for instance in one.instances())


MAX_EXACT = 2**53 - 1
UPGRADING = Path(__file__).resolve().parents[2] / "docs" / "UPGRADING.md"


def order_sensitive_request(seed) -> dict:
    """Nine carton types, two of each, in a crate that holds eleven of the eighteen: which of the
    sixteen starts wins decides the answer, so two seeds that steer differently answer differently."""
    return {
        "units": {"length": "mm"},
        "configuration": {"solver_profile": "balanced", "seed": seed, "multi_start_orders": 16,
                          "time_limit_ms": 300_000,
                          "effort_budget": {"max_candidates_evaluated": 1_000_000,
                                            "max_placement_attempts": 1_000_000,
                                            "max_search_nodes": 1_000_000}},
        "items": [{"id": f"carton-{index}", "quantity": 2,
                   "dimensions": {"length": str(30 + 7 * index), "width": str(25 + 5 * index),
                                  "height": str(20 + 3 * index)}} for index in range(9)],
        "containers": [{"id": "crate", "quantity": 1,
                        "inner_dimensions": {"length": "110", "width": "100", "height": "80"}}],
    }


def answer(seed) -> dict:
    return pack_from_dict(order_sensitive_request(seed))


def counted_work(result: dict) -> tuple:
    """Everything an answer says except the clock and the echoed seed."""
    trimmed = json.loads(json.dumps(result))
    for each in [trimmed, *trimmed.get("alternatives", [])]:
        each["algorithm"].pop("duration_ms")
        each["algorithm"].pop("seed")
    return json.dumps(trimmed, sort_keys=True)


# ------------------------------------------------- the example discriminates

def test_the_example_is_order_sensitive_and_stopped_by_counted_work():
    first, second = answer(7), answer(42)
    assert first["algorithm"]["solver"] != second["algorithm"]["solver"]
    assert counted_work(first) != counted_work(second)
    assert first["algorithm"]["effort_limit_reached"] is False
    assert first["algorithm"]["time_limit_reached"] is False
    assert answer(7)["algorithm"]["candidates_evaluated"] == first["algorithm"]["candidates_evaluated"]
    assert orders_of(7) != orders_of(42)


# ------------------------------------------- the built-in order: residue only

SEEDS_PAST_THE_RANGE = [2**53, 2**53 + 1, 2**63 + 1, 2**64 + 1, 10**30 + 7, -(2**53), -(2**63) - 1, -(10**30) - 7]


@pytest.mark.parametrize("seed", SEEDS_PAST_THE_RANGE + [MAX_EXACT, -MAX_EXACT, -7, -1, MODULUS, MODULUS + 7])
def test_the_built_in_shuffle_draws_the_orders_of_the_non_negative_residue(seed):
    # Python's `%` takes the sign of the modulus, so `seed % 2^31` is the residue in [0, 2^31).
    residue = seed % MODULUS
    assert 0 <= residue < MODULUS
    assert DeterministicRandom(seed).state == residue
    values = list(range(40))
    assert DeterministicRandom(seed).shuffled(values) == DeterministicRandom(residue).shuffled(values)


@pytest.mark.parametrize("seed", [MAX_EXACT, -MAX_EXACT, -7, -1, MODULUS + 7, -MODULUS - 7, 123456789012345])
def test_an_admitted_seed_and_its_residue_answer_alike_but_for_the_echo(seed):
    original, residue = answer(seed), answer(seed % MODULUS)
    assert counted_work(original) == counted_work(residue)
    assert original["algorithm"]["seed"] == seed
    assert residue["algorithm"]["seed"] == seed % MODULUS


def test_a_seed_and_its_residue_that_differ_echo_differently():
    assert answer(-7)["algorithm"]["seed"] == -7
    assert answer(MODULUS - 7)["algorithm"]["seed"] == MODULUS - 7
    assert counted_work(answer(-7)) == counted_work(answer(MODULUS - 7))


def test_seven_and_seven_point_naught_read_alike_and_echo_the_integer():
    plain, spelled = answer(7), answer(7.0)
    assert json.dumps(plain["algorithm"]["seed"]) == json.dumps(spelled["algorithm"]["seed"]) == "7"
    assert counted_work(plain) == counted_work(spelled)


# ------------------------------------------ a custom ordering sees another seed

class RecordingOrder:
    """An ordering strategy that keeps whatever the orchestrator hands it."""

    name = "recording"

    def __init__(self) -> None:
        self.seeds: list[int] = []

    def order(self, items, seed):
        self.seeds.append(seed)
        return tuple(reversed(items))


def test_a_custom_ordering_is_handed_the_seed_itself_not_its_residue():
    config = PackingConfig.balanced(seed=2**63 + 1, multi_start_orders=2)
    strategy = RecordingOrder()
    SolverOrchestrator(custom_orders=(strategy,))._orders(items_of([item("a", 10, 10, 10, quantity=2)]), config)
    assert strategy.seeds == [2**63 + 1]


def test_a_json_request_hands_a_custom_ordering_the_residue_after_the_migration():
    # Before 1.14 a JSON seed of 2^63 + 1 reached the strategy as is. The same call now has to
    # carry the residue, and the strategy sees that number: the one thing the migration changes.
    strategy = RecordingOrder()
    pack_from_dict(order_sensitive_request((2**63 + 1) % MODULUS), extensions=ExtensionRegistry(item_order_strategies=(strategy,)))
    assert strategy.seeds and set(strategy.seeds) == {(2**63 + 1) % MODULUS}
    assert (2**63 + 1) % MODULUS != 2**63 + 1


def test_the_typed_python_call_refuses_a_seed_past_the_range_as_the_json_one_does():
    # 1.13 took `PackingConfig(seed=2**63 + 1)` through `Packer.pack` and handed the whole number
    # to a custom ordering. The object path now refuses it, so a strategy that needs all 64 bits
    # cannot take it through the config in 1.14 (owner accepted under D-5); it keeps it itself.
    strategy = RecordingOrder()
    config = PackingConfig.balanced(seed=2**63 + 1, multi_start_orders=4)
    with pytest.raises(InvalidRequestError) as caught:
        Packer(config, ExtensionRegistry(item_order_strategies=(strategy,))).pack(
            [item("a", 10, 10, 10, quantity=3)], [container("box", 60, 40, 40)])
    assert (caught.value.reason, caught.value.field) == ("above_maximum", "/configuration/seed")
    assert strategy.seeds == []


class RotatingOrder:
    """An ordering that reads every bit of its seed: it rotates the items by seed mod 97."""

    name = "rotating"

    def __init__(self, wide_seed=None) -> None:
        self.wide_seed = wide_seed
        self.calls = 0

    def order(self, items, seed):
        self.calls += 1
        turn = (self.wide_seed if self.wide_seed is not None else seed) % 97
        turn %= max(len(items), 1)
        return tuple(items[turn:]) + tuple(items[:turn])


def test_a_strategy_that_keeps_its_own_wide_seed_orders_as_1_13_did():
    # The compatible path for an ordering that needs all 64 bits: the strategy is the caller's
    # object, so it holds the wide number itself and the request carries an admitted seed.
    wide = 2**63 + 1
    many = items_of([item(f"i{n}", 10 + n, 10, 10) for n in range(7)])
    old = SolverOrchestrator(custom_orders=(RotatingOrder(),))._orders(
        many, PackingConfig.balanced(seed=wide, multi_start_orders=2))
    kept = SolverOrchestrator(custom_orders=(RotatingOrder(wide),))._orders(
        many, PackingConfig.balanced(seed=wide % MODULUS, multi_start_orders=2))
    rotated = [order for name, order in old if name == "rotating"]
    assert rotated and rotated == [order for name, order in kept if name == "rotating"]
    strategy = RotatingOrder(wide)
    Packer(PackingConfig.balanced(seed=wide % MODULUS, multi_start_orders=4),
           ExtensionRegistry(item_order_strategies=(strategy,))).pack(
        [item("a", 10, 10, 10, quantity=3)], [container("box", 60, 40, 40)])
    assert strategy.calls > 0


@pytest.mark.parametrize("seed, reason, detail", [
    (2**53, "above_maximum", "must be at most 9007199254740991"),
    (2**63 + 1, "above_maximum", "must be at most 9007199254740991"),
    (-(2**53), "below_minimum", "must be at least -9007199254740991"),
    (7.5, "wrong_type", "must be an integer"),
    ("7", "wrong_type", "must be an integer"),
    (True, "wrong_type", "must be an integer"),
])
def test_a_refused_seed_never_reaches_a_custom_ordering(seed, reason, detail):
    strategy = RecordingOrder()
    with pytest.raises(InvalidRequestError) as caught:
        pack_from_dict(order_sensitive_request(seed), extensions=ExtensionRegistry(item_order_strategies=(strategy,)))
    assert (caught.value.reason, caught.value.field, caught.value.detail) == (reason, "/configuration/seed", detail)
    assert strategy.seeds == []


# ---------------------------------------------- the migration example in the docs

def documented_example() -> str:
    text = UPGRADING.read_text()
    marker = "<!-- executed by packvium-python/tests/test_seed_migration.py -->"
    assert marker in text, "docs/UPGRADING.md lost the seed migration example"
    block = re.search(r"```python\n(.*?)```", text[text.index(marker):], re.S)
    assert block, "the marker is not followed by a python block"
    return block.group(1)


def orders_of(seed: int) -> list[tuple[str, tuple[str, ...]]]:
    """The starts the built-in search tries for a seed, read before admission so a seed past
    the range can be asked what it would have drawn."""
    items = items_of([item(f"carton-{index}", 30 + 7 * index, 25 + 5 * index, 20 + 3 * index, quantity=2)
                      for index in range(9)])
    config = PackingConfig.balanced(seed=seed, multi_start_orders=16)
    return [(name, tuple(instance.id for instance in order))
            for name, order in SolverOrchestrator()._orders(items, config)]


@pytest.mark.skipif(not UPGRADING.is_file(), reason="the upgrade guide lives in the workspace only")
def test_the_documented_migration_runs_and_keeps_the_built_in_orders():
    namespace: dict = {}
    exec(compile(documented_example(), str(UPGRADING), "exec"), namespace)  # noqa: S102 - the doc is the subject
    migrate_seed = namespace["migrate_seed"]
    for seed in SEEDS_PAST_THE_RANGE:
        migrated = migrate_seed(seed)
        assert 0 <= migrated < MODULUS and migrated == seed % MODULUS
        # what the old call steered, through the typed path that still takes the raw seed
        assert orders_of(seed) == orders_of(migrated)
        assert answer(migrated)["algorithm"]["seed"] == migrated
    for seed in (7, -7, MAX_EXACT, -MAX_EXACT):
        assert migrate_seed(seed) == seed
