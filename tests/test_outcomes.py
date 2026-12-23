"""The append-only outcome ledger, through the package's own import path.

The ledger is the argument `evaluate_on_history` is built around, so a consumer who cannot
construct one cannot use historical replay at all. `tests/` ships inside the wheel; these
assert the ledger a consumer gets rather than the workspace shim in front of it.

The distinction worth reading twice is `view_as_of` against `current_view`. Both fold the
same immutable events; only one of them is safe to reconstruct a past belief with.
"""

from __future__ import annotations

import pytest
from support import one_box_score

from packvium.outcomes import (
    DuplicateEventMismatchError,
    OutcomeEvent,
    OutcomeEventNotFoundError,
    OutcomeEventType,
    OutcomeLedger,
    UnsupportedOutcomeFieldError,
)

SHIPPED = OutcomeEventType.ACTUAL_CARTON
DAMAGE = OutcomeEventType.DAMAGE


def shipped(event_id: str, decision_id: str, at: int, carton: str = "box-a", **extra):
    return OutcomeEvent(event_id=event_id, decision_id=decision_id, event_type=SHIPPED,
                        payload={"carton_id": carton, "catalog_version": 1},
                        recorded_at=at, **extra)


class TestRecordingIsAppendOnlyAndIdempotent:
    def test_a_recorded_event_comes_back_for_its_decision(self):
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100))
        assert [e.event_id for e in ledger.events_for_decision("d1")] == ["e1"]

    def test_an_unknown_decision_has_an_empty_history_rather_than_raising(self):
        assert OutcomeLedger().events_for_decision("never-shipped") == ()

    def test_recording_the_identical_event_twice_is_a_no_op(self):
        """Duplicate delivery is a fact of every queue. Repeating the same event must not
        double it, and must not be an error either."""
        ledger = OutcomeLedger()
        first = ledger.record(shipped("e1", "d1", 100))
        again = ledger.record(shipped("e1", "d1", 100))
        assert again is first
        assert len(ledger.events_for_decision("d1")) == 1

    def test_reusing_an_event_id_for_different_content_is_refused(self):
        # A duplicate delivery repeats an event; it does not carry a different one wearing
        # the same id. Accepting that would make the ledger's history unreadable.
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100, carton="box-a"))
        with pytest.raises(DuplicateEventMismatchError, match="different content"):
            ledger.record(shipped("e1", "d1", 100, carton="box-b"))

    def test_events_come_back_in_recorded_order(self):
        ledger = OutcomeLedger()
        for index, at in enumerate((300, 100, 200), start=1):
            ledger.record(shipped(f"e{index}", "d1", at))
        assert [e.event_id for e in ledger.events_for_decision("d1")] == ["e1", "e2", "e3"]

    def test_decisions_are_kept_apart(self):
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100))
        ledger.record(shipped("e2", "d2", 100))
        assert [e.event_id for e in ledger.events_for_decision("d1")] == ["e1"]
        assert [e.event_id for e in ledger.events_for_decision("d2")] == ["e2"]


class TestACorrectionSupersedesRatherThanOverwrites:
    def _corrected(self):
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100, carton="box-a"))
        ledger.record(shipped("e2", "d1", 200, carton="box-b", supersedes="e1"))
        return ledger

    def test_the_correction_replaces_the_original_in_the_current_view(self):
        view = self._corrected().current_view("d1")
        assert [e.event_id for e in view] == ["e2"]

    def test_the_original_is_still_in_the_unfolded_history(self):
        """"Append-only" is the whole claim. A correction that erased what it corrected
        would make the ledger a mutable store wearing an immutable name."""
        assert [e.event_id for e in self._corrected().events_for_decision("d1")] == ["e1", "e2"]

    def test_superseding_an_event_the_ledger_has_never_seen_is_refused(self):
        ledger = OutcomeLedger()
        with pytest.raises(OutcomeEventNotFoundError, match="unknown event"):
            ledger.record(shipped("e2", "d1", 200, supersedes="ghost"))

    def test_an_event_cannot_supersede_itself(self):
        with pytest.raises(ValueError, match="cannot supersede itself"):
            shipped("e1", "d1", 100, supersedes="e1")


class TestTimeTravelIsNarrowerThanTheCurrentView:
    """`view_as_of` exists because `current_view` folds every correction ever recorded.
    Using the latter to reconstruct a past belief pulls later knowledge backward through
    time, and a holdout score built that way reports a backtest nobody could have run."""

    def _ledger(self):
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100, carton="box-a"))
        ledger.record(shipped("e2", "d1", 300, carton="box-b", supersedes="e1"))
        return ledger

    def test_before_anything_was_recorded_the_view_is_empty(self):
        assert self._ledger().view_as_of("d1", 50) == ()

    def test_between_the_event_and_its_correction_the_original_still_stands(self):
        view = self._ledger().view_as_of("d1", 200)
        assert [e.event_id for e in view] == ["e1"]
        assert view[0].payload["carton_id"] == "box-a"

    def test_after_the_correction_the_correction_applies(self):
        view = self._ledger().view_as_of("d1", 400)
        assert [e.event_id for e in view] == ["e2"]

    def test_the_boundary_is_strictly_before(self):
        # `at` is the instant the question is asked; an event recorded at that same
        # instant is not yet part of what was believed when it was asked.
        assert self._ledger().view_as_of("d1", 100) == ()

    def test_the_current_view_disagrees_with_the_past_one_on_purpose(self):
        ledger = self._ledger()
        assert [e.event_id for e in ledger.view_as_of("d1", 200)] == ["e1"]
        assert [e.event_id for e in ledger.current_view("d1")] == ["e2"]

    def test_a_negative_instant_is_refused(self):
        with pytest.raises(ValueError, match="as-of time cannot be negative"):
            self._ledger().view_as_of("d1", -1)


class TestSeveralEventKindsCoexistOnOneDecision:
    def test_a_shipment_and_its_damage_both_stand(self):
        ledger = OutcomeLedger()
        ledger.record(shipped("e1", "d1", 100))
        ledger.record(OutcomeEvent(event_id="e2", decision_id="d1", event_type=DAMAGE,
                                   payload={"reason_code": "crushed_corner",
                                            "severity": "minor"},
                                   recorded_at=200))
        kinds = sorted(e.event_type.value for e in ledger.current_view("d1"))
        assert kinds == ["actual_carton", "damage"]


class TestAnEventMustNameItsDecision:
    def test_an_event_without_a_decision_id_is_refused(self):
        # The decision id is the only index the ledger has; an event without one could
        # never be read back.
        with pytest.raises(ValueError, match="decision_id is required"):
            OutcomeEvent(event_id="e1", decision_id="", event_type=SHIPPED,
                         payload={"carton_id": "box-a", "catalog_version": 1},
                         recorded_at=100)


class TestIdenticalContentIsComparedAfterIntegerAdmission:
    """, D-6: the admission commerce and revisions already use decides identity."""

    @staticmethod
    def missing(quantity):
        return OutcomeEvent(event_id="e1", decision_id="d1", event_type=OutcomeEventType.ITEM_MISSING,
                            payload={"item_type": "cube", "quantity": quantity}, recorded_at=100)

    def test_a_whole_float_is_the_integer_it_is(self):
        ledger = OutcomeLedger()
        first = ledger.record(self.missing(5))
        assert ledger.record(self.missing(5.0)) is first
        assert type(self.missing(5.0).payload["quantity"]) is int

    def test_negative_zero_is_zero(self):
        ledger = OutcomeLedger()
        ledger.record(self.missing(0))
        ledger.record(self.missing(-0.0))

    def test_a_different_number_is_still_a_mismatch(self):
        ledger = OutcomeLedger()
        ledger.record(self.missing(5))
        with pytest.raises(DuplicateEventMismatchError):
            ledger.record(self.missing(5.5))

    @pytest.mark.parametrize("quantity", [float(2 ** 53), -float(2 ** 53), 1e300, 2 ** 53, 2 ** 70])
    def test_a_number_past_the_exact_range_is_admitted_as_given(self, quantity):
        stored = self.missing(quantity).payload["quantity"]
        assert stored == quantity
        assert type(stored) is type(quantity)

    def test_the_exact_range_edge_is_admitted(self):
        assert self.missing(2 ** 53 - 1).payload["quantity"] == 2 ** 53 - 1


def chosen(score, event_id: str = "e1", decision_id: str = "d1"):
    return OutcomeEvent(event_id=event_id, decision_id=decision_id,
                        event_type=OutcomeEventType.ALTERNATIVE_CHOSEN,
                        payload={"objective_score": score}, recorded_at=0)


class TestAnExactIntegerPastTheRangeReplaysLosslessly:
    """A stored `alternative_chosen` event with a real score loaded at v1.13.0."""

    @pytest.mark.parametrize("score", [2 ** 53, -(2 ** 53), 2 ** 53 + 1, -(2 ** 53) - 1,
                                       3628738960000000000, 3628738960000000001, 2 ** 63 - 1])
    def test_the_event_keeps_the_integer_exactly(self, score):
        stored = chosen(score).payload["objective_score"]
        assert stored == score
        assert type(stored) is int

    def test_the_real_one_box_score_is_an_event(self):
        score = one_box_score()[1]
        assert score == 3628738960000000000
        assert chosen(score).payload == {"objective_score": 3628738960000000000}

    def test_an_equal_repeat_is_idempotent_and_neighbours_are_different_content(self):
        ledger = OutcomeLedger()
        first = ledger.record(chosen(3628738960000000000))
        assert ledger.record(chosen(3628738960000000000)) is first
        for other in (3628738960000000001, 3628738959999999999, -3628738960000000000):
            with pytest.raises(DuplicateEventMismatchError):
                ledger.record(chosen(other))
        assert ledger.events_for_decision("d1") == (first,)

    def test_the_float_equal_to_the_score_is_the_same_content(self):
        ledger = OutcomeLedger()
        first = ledger.record(chosen(3628738960000000000))
        assert ledger.record(chosen(3628738960000000000.0)) is first
        assert type(first.payload["objective_score"]) is int
        assert len(ledger.events_for_decision("d1")) == 1

    def test_a_float_beside_the_score_is_different_content_and_the_ledger_is_unchanged(self):
        ledger = OutcomeLedger()
        first = ledger.record(chosen(3628738960000000000))
        with pytest.raises(DuplicateEventMismatchError):
            ledger.record(chosen(3628738960000000000.0 + 512.0))
        assert ledger.events_for_decision("d1") == (first,)

    def test_a_refused_event_leaves_the_ledger_unchanged(self):
        ledger = OutcomeLedger()
        kept = ledger.record(chosen(3628738960000000000, "e1"))
        with pytest.raises(UnsupportedOutcomeFieldError):
            OutcomeEvent(event_id="e2", decision_id="d1", event_type=OutcomeEventType.ALTERNATIVE_CHOSEN,
                         payload={"unsupported": 1}, recorded_at=0)
        with pytest.raises(DuplicateEventMismatchError):
            ledger.record(chosen(3628738960000000001, "e1"))
        assert ledger.events_for_decision("d1") == (kept,)
        orphan = OutcomeEvent(event_id="e3", decision_id="d1", event_type=OutcomeEventType.ALTERNATIVE_CHOSEN,
                              payload={"objective_score": 3628738960000000000}, recorded_at=0,
                              supersedes="missing")
        with pytest.raises(OutcomeEventNotFoundError):
            ledger.record(orphan)
        assert ledger.events_for_decision("d1") == (kept,)

    def test_events_replay_in_recorded_order(self):
        ledger = OutcomeLedger()
        ids = [ledger.record(chosen(score, f"e{index}")).event_id
               for index, score in enumerate((3628738960000000000, 5, 2 ** 53 + 1))]
        assert [event.event_id for event in ledger.events_for_decision("d1")] == ids


class TestAnEventKeepsItsOwnPayload:
    def test_changing_the_callers_mapping_does_not_change_the_recorded_event(self):
        payload = {"carton_id": "box-a", "catalog_version": 1}
        ledger = OutcomeLedger()
        recorded = ledger.record(OutcomeEvent(event_id="e1", decision_id="d1", event_type=SHIPPED,
                                              payload=payload, recorded_at=100))
        payload["carton_id"] = "box-b"
        assert ledger.events_for_decision("d1")[0].payload["carton_id"] == "box-a"
        with pytest.raises(TypeError):
            recorded.payload["carton_id"] = "box-c"  # type: ignore[index]


def test_a_stored_event_keeps_the_dict_behaviour_of_1_13():
    # Until 1.13 the payload was a plain dict: callers serialised, copied, pickled and
    # asdict-ed events. It is now read-only, and all four still work.
    import copy, dataclasses, json, pickle
    from packvium.outcomes import OutcomeEvent, OutcomeEventType
    event = OutcomeEvent("e1", "d1", OutcomeEventType.ACTUAL_CARTON, {"carton_id": "box"}, 1)
    assert isinstance(event.payload, dict)
    assert json.loads(json.dumps(event.payload)) == {"carton_id": "box"}
    assert copy.deepcopy(event) == event
    assert copy.copy(event.payload) is event.payload
    assert pickle.loads(pickle.dumps(event)) == event
    assert dataclasses.asdict(event)["payload"] == {"carton_id": "box"}
    with pytest.raises(TypeError):
        event.payload["carton_id"] = "other"  # type: ignore[index]
    with pytest.raises(TypeError):
        event.payload.update(carton_id="other")  # type: ignore[attr-defined]
    with pytest.raises(TypeError):
        event.payload.__init__({"carton_id": "other"})  # type: ignore[misc]
    assert event.payload == {"carton_id": "box"}


def test_an_event_type_read_back_as_text_is_taken_as_in_1_13():
    from packvium.outcomes import OutcomeEvent, OutcomeEventType, UnsupportedOutcomeFieldError
    event = OutcomeEvent("e1", "d1", "actual_carton", {"carton_id": "box"}, 1)  # type: ignore[arg-type]
    assert event.event_type is OutcomeEventType.ACTUAL_CARTON
    with pytest.raises(UnsupportedOutcomeFieldError):
        OutcomeEvent("e2", "d1", "no_such_type", {}, 1)  # type: ignore[arg-type]
    with pytest.raises(UnsupportedOutcomeFieldError, match="unsupported event type"):
        OutcomeEvent("e3", "d1", 7, {}, 1)  # type: ignore[arg-type]


class TestAPayloadIsAPrivateNumberChecked:
    @pytest.mark.parametrize("score", [float("nan"), [1, float("nan")], {"a": [float("nan")]}])
    def test_a_nan_is_refused_at_any_depth(self, score):
        # It equals nothing, so a redelivery of the event could never match the recorded one.
        with pytest.raises(ValueError, match="payload field 'objective_score' is not a number"):
            chosen(score)

    def test_an_infinity_is_a_number(self):
        assert chosen(float("inf")).payload["objective_score"] == float("inf")

    def test_a_nested_tuple_is_recorded_as_one(self):
        assert chosen((1.0, [2])).payload["objective_score"] == (1, [2])

    def test_changing_a_nested_list_afterwards_changes_nothing_recorded(self):
        score = [1, {"deep": [2]}]
        event = chosen(score)
        score.append(3)
        score[1]["deep"].append(4)
        assert event.payload["objective_score"] == [1, {"deep": [2]}]
