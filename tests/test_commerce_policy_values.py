"""Policy values must produce the same business decision in every language."""

import pytest

from packvium.commerce import CommerceInputError, evaluate_policy


def decision(operator, value, context):
    document = {"policy_rules": [{"rule_id": "restriction", "versions": [{
        "scope": "facility", "action": "reject", "priority": 1, "effective_at": 0,
        "predicates": [{"scope": "facility", "field": "x", "operator": operator,
                        "value": value}],
    }]}]}
    return evaluate_policy(document, {"scope": "facility", "context": context, "as_of": 0})["decision"]


@pytest.mark.parametrize("actual", [1, True, None, [], {"a": 1}])
@pytest.mark.parametrize("operator,allowed", [("in", True), ("not_in", False)])
def test_non_string_context_values_are_not_substrings(actual, operator, allowed):
    assert decision(operator, "abc", {"x": actual})["allowed"] is allowed


@pytest.mark.parametrize("operator", ["equals", "not_equals", "in", "not_in"])
def test_missing_context_fields_do_not_match_binary_operators(operator):
    assert decision(operator, {"a": 1}, {})["citation"] is None


@pytest.mark.parametrize("operator,value,actual,allowed", [
    ("equals", {"a": [1, {"flag": True}], "b": None},
     {"b": None, "a": [True, {"flag": 1}]}, False),
    ("not_equals", {"a": None}, {"b": None}, False),
    ("equals", {"a": None}, {"b": None}, True),
    ("equals", {"a": [1, 2]}, {"a": [2, 1]}, True),
    ("in", [{"a": 1, "b": True}], {"b": 1, "a": True}, False),
    ("not_in", [{"a": 1}], {"a": 2}, False),
    ("in", {"a": None}, "a", False),
    ("in", {"a": "b"}, "b", True),
    ("not_in", {"a": 1}, "missing", False),
    ("in", {"a": 1}, ["a"], True),
    ("in", {"a": 1}, {"a": 1}, True),
])
def test_structured_values_follow_reference_semantics(operator, value, actual, allowed):
    result = decision(operator, value, {"x": actual})
    assert result["allowed"] is allowed
    assert (result["citation"] is None) is allowed


PREDICATE_VALUE = "document.policy_rules[0].versions[0].predicates[0].value"


@pytest.mark.parametrize("value,path", [
    (2.5, PREDICATE_VALUE),
    ([1, 2.5], PREDICATE_VALUE + "[1]"),
    ({"b": 0.5, "a": [1.5]}, PREDICATE_VALUE + "['a'][0]"),
    (2 ** 53, PREDICATE_VALUE),
    (2.0 ** 53, PREDICATE_VALUE),
])
def test_a_predicate_number_that_is_not_an_exact_integer_is_refused(value, path):
    with pytest.raises(CommerceInputError) as raised:
        decision("equals", value, {"x": 1})
    assert str(raised.value) == "{0}: expected an exact integer".format(path)


@pytest.mark.parametrize("context,path", [
    ({"x": 2.5}, "request.context['x']"),
    ({"x": {"y": [0, 0.1]}}, "request.context['x']['y'][1]"),
    ({"x": -(2 ** 53)}, "request.context['x']"),
])
def test_a_context_number_that_is_not_an_exact_integer_is_refused(context, path):
    with pytest.raises(CommerceInputError) as raised:
        decision("exists", None, context)
    assert str(raised.value) == "{0}: expected an exact integer".format(path)


def test_a_context_value_json_cannot_hold_is_passed_through_unchecked():
    """Only what a JSON document can carry is walked; a set has no order to report a path in."""
    assert decision("exists", None, {"x": {2.5}})["allowed"] is False


@pytest.mark.parametrize("operator,value,actual", [
    ("equals", 2.0, 2),
    ("equals", 2, 2.0),
    ("in", [1, 2.0], 2),
    ("equals", {"a": [2.0]}, {"a": [2]}),
])
def test_a_whole_float_is_the_integer_it_spells(operator, value, actual):
    assert decision(operator, value, {"x": actual})["allowed"] is False


@pytest.mark.parametrize("operator", ["in", "not_in"])
@pytest.mark.parametrize("value", [5, True])
def test_membership_in_a_value_that_holds_nothing_is_refused_once_reached(operator, value):
    # An answer would let `not_in 5` allow everything. A rule nobody reaches still changes nothing.
    with pytest.raises(CommerceInputError) as raised:
        decision(operator, value, {"x": 1})
    assert str(raised.value) == (
        "document.policy_rules: an in/not_in predicate needs a list, object or string value")
    assert decision(operator, value, {})["allowed"] is True
