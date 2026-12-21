"""A request's JSON text with an integer literal of any length."""

from __future__ import annotations

import json
import time

import pytest

from packvium.request_errors import InvalidRequestError
from packvium.request_text import LONGEST_EXACT_INTEGER, loads_request
from packvium.serialization import pack_from_dict

REQUEST = ('{"items":[{"id":"cube","quantity":%s,"weight":"1000","dimensions":{"length":"100",'
           '"width":"100","height":"100"}}],"containers":[{"id":"box","quantity":2,"inner_dimensions":'
           '{"length":"200","width":"100","height":"200"}}],"configuration":{"solver_profile":"fast"}}')


def literal(digits: int, sign: str = "") -> str:
    return sign + "1" + "0" * (digits - 1)


def refusal(text: str) -> tuple[str, str]:
    with pytest.raises(InvalidRequestError) as raised:
        pack_from_dict(loads_request(text))
    return raised.value.reason, raised.value.field


@pytest.mark.parametrize("digits", [21, 309, LONGEST_EXACT_INTEGER, LONGEST_EXACT_INTEGER + 1, 1 << 20])
def test_a_long_integer_is_refused_by_its_sign_at_any_length(digits: int) -> None:
    assert refusal(REQUEST % literal(digits)) == ("above_maximum", "/items/0/quantity")
    assert refusal(REQUEST % literal(digits, "-")) == ("below_minimum", "/items/0/quantity")


def test_an_integer_python_can_hold_is_read_exactly() -> None:
    assert loads_request('[%s]' % literal(LONGEST_EXACT_INTEGER)) == [10 ** (LONGEST_EXACT_INTEGER - 1)]


def test_a_longer_one_stands_for_the_first_number_past_that_length() -> None:
    assert loads_request('[%s,%s]' % (literal(LONGEST_EXACT_INTEGER + 1), literal(5000, "-"))) == [
        10 ** LONGEST_EXACT_INTEGER, -(10 ** LONGEST_EXACT_INTEGER)]


def test_digits_in_a_string_and_numbers_with_a_fraction_are_left_as_json_reads_them() -> None:
    text = '["%s",%s.5,1e999,7]' % ("7" * 5000, literal(LONGEST_EXACT_INTEGER + 1))
    assert loads_request(text) == json.loads(text)


def test_a_megabyte_literal_is_read_in_linear_time() -> None:
    started = time.perf_counter()
    loads_request(REQUEST % literal(1 << 20))
    # Python's `int()` refuses this length, and is quadratic below it; the bound is generous
    # for a loaded host.
    assert time.perf_counter() - started < 2.0


def _refuse(constant: str) -> None:
    raise ValueError(constant)


@pytest.mark.parametrize("text", ['[NaN]', '[-Infinity, %s]' % literal(LONGEST_EXACT_INTEGER + 1)])
def test_parse_constant_reaches_json_loads_on_either_path(text: str) -> None:
    with pytest.raises(ValueError, match="NaN|Infinity"):
        loads_request(text, parse_constant=_refuse)
