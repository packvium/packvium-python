"""Exact fixed-point arithmetic — the foundation every other guarantee rests on.

One length tick is 1/16000 mm and one weight tick is 1/8 microgram. If a value ever
reaches a solver having passed through binary floating point, feasibility decisions
stop being reproducible, so the parsers reject floats outright and round exactly.
See docs/UNITS-AND-NUMERICS.md.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
import os
import subprocess
import sys

import pytest

from packvium import InvalidRequestError, Length, Rounding, Weight
from packvium.units import ParsedMeasures, _fraction, _rounded


# --------------------------------------------------------------------- constants

def test_length_tick_definitions():
    assert Length.mm(1).ticks == 16_000
    assert Length.of(1, "cm").ticks == 160_000
    assert Length.of(1, "m").ticks == 16_000_000
    assert Length.inches(1).ticks == 406_400
    assert Length.of(1, "ft").ticks == 406_400 * 12


def test_inch_is_exactly_25_point_4_millimetres():
    """The whole point of the tick size: the imperial/metric bridge is not approximate."""
    assert Length.inches(1) == Length.mm("25.4")


def test_weight_tick_definitions():
    assert Weight.of(1, "mg").ticks == 8_000
    assert Weight.of(1, "g").ticks == 8_000_000
    assert Weight.of(1, "kg").ticks == 8_000_000_000
    assert Weight.of(1, "lb").ticks == 3_628_738_960


def test_imperial_weight_conversions_are_exact():
    assert Weight.of(16, "oz") == Weight.of(1, "lb")
    assert Weight.of(1, "lb") == Weight.of("453.59237", "g")
    assert Weight.of(1, "oz") == Weight.of("28.349523125", "g")


# ------------------------------------------------------------------------ parsing

@pytest.mark.parametrize(
    ("text", "ticks"),
    [
        ("1", 406_400),
        ("1/2", 203_200),
        ("1/128", 3_175),
        ("12 3/8", 5_029_200),
        ("0.5", 203_200),
        ("+1", 406_400),
    ],
)
def test_inch_notations(text, ticks):
    assert Length.inches(text).ticks == ticks


def test_mixed_fraction_takes_its_sign_from_the_text():
    """"-0 1/2" is minus one half; the sign cannot be read off a whole part of zero."""
    assert _fraction("-0 1/2") == Fraction(-1, 2)
    assert _fraction("-1 1/2") == Fraction(-3, 2)
    assert _fraction("1 1/2") == Fraction(3, 2)


@pytest.mark.parametrize(
    "text",
    ["1e2", "1E2", "1e3000000", "1_00", "\uff11\uff10", "\u0661\u0660", "1.\u0665", ".5", "5.", "nan", "Infinity",
     "\uff11/\uff12", "1 \u0661/\u0662", "1e3 g", "1e3 mm"],
)
def test_only_ascii_decimals_and_fractions_are_measures(text):
    """The grammar of docs/UNITS-AND-NUMERICS.md: exponent, underscore, non-ASCII digit and
    bare-dot forms are refused before a Decimal is built, as the other engines refuse them."""
    with pytest.raises(InvalidRequestError):
        _fraction(text)
    with pytest.raises(InvalidRequestError):
        Length.parse(text)
    with pytest.raises(InvalidRequestError):
        Weight.parse(text)


def test_accepted_scalar_types():
    assert Length.of(2, "mm") == Length.of("2", "mm")
    assert Length.of(Decimal("2.5"), "mm") == Length.of("2.5", "mm")
    assert Length.of(Fraction(5, 2), "mm") == Length.of("2.5", "mm")


def test_unit_suffix_in_the_string():
    assert Length.parse("4 in") == Length.inches(4)
    assert Length.parse("100mm") == Length.mm(100)
    assert Length.parse("2 FT") == Length.of(2, "ft")
    assert Weight.parse("1 kg") == Weight.of(1, "kg")
    assert Weight.parse("1lbs") == Weight.of(1, "lb")


def test_dictionary_form():
    assert Length.parse({"value": "4", "unit": "in"}) == Length.inches(4)
    assert Length.parse({"value": "4"}, default_unit="in") == Length.inches(4)
    assert Weight.parse({"value": "2", "unit": "kg"}) == Weight.of(2, "kg")


def test_default_unit_applies_to_a_bare_number():
    assert Length.parse("100") == Length.mm(100)
    assert Length.parse("100", default_unit="in") == Length.inches(100)


def test_already_parsed_values_pass_through():
    length = Length.mm(10)
    assert Length.parse(length) is length


# ------------------------------------------------------------------------ rounding

@pytest.mark.parametrize(
    ("rounding", "ticks"),
    [(Rounding.FLOOR, 1), (Rounding.CEIL, 2), (Rounding.NEAREST, 1)],
)
def test_rounding_modes(rounding, ticks):
    """1.4 ticks: floor keeps 1, ceil takes 2, nearest agrees with floor here."""
    assert Length.of("1.4", "tick", rounding).ticks == ticks


def test_nearest_breaks_ties_to_even():
    """Half-to-even, so a long run of .5 values does not drift upwards."""
    assert Length.of("0.5", "tick").ticks == 0
    assert Length.of("1.5", "tick").ticks == 2
    assert Length.of("2.5", "tick").ticks == 2
    assert Length.of("3.5", "tick").ticks == 4


def test_rounding_of_negative_values():
    """Not reachable through Length or Weight, which forbid negatives, but the helper
    is shared and floor must mean floor rather than truncation towards zero."""
    assert _rounded(Fraction(-3, 2), Rounding.FLOOR) == -2
    assert _rounded(Fraction(-3, 2), Rounding.CEIL) == -1
    assert _rounded(Fraction(-3, 2), Rounding.NEAREST) == -2


def test_exact_values_are_untouched_by_every_mode():
    for rounding in Rounding:
        assert Length.mm(7, rounding).ticks == 112_000


# ------------------------------------------------------------------------- refusals

def test_float_input_is_rejected():
    """A float has already lost the exactness the library promises, so it never enters."""
    with pytest.raises(TypeError):
        Length.parse(1.2)
    with pytest.raises(TypeError):
        Length.of(1.2)
    with pytest.raises(TypeError):
        Length.mm(1.2)
    with pytest.raises(TypeError):
        Weight.parse(1.2)
    with pytest.raises(TypeError):
        Weight.of(1.2)
    with pytest.raises(TypeError):
        Weight.of(1.2, "g")


def test_an_integral_float_is_exact_and_accepted():
    """`100.0` is what JavaScript sends for `100`, and it has lost nothing."""
    assert Length.of(100.0) == Length.of(100)
    assert Weight.of(2.0, "kg") == Weight.of(2, "kg")


def test_unsupported_units_are_rejected():
    with pytest.raises(ValueError):
        Length.of(1, "furlong")
    with pytest.raises(ValueError):
        Weight.of(1, "stone")
    with pytest.raises(ValueError):
        Length.mm(1).as_fraction("furlong")


@pytest.mark.parametrize("unit", [None, 5, [], {}])
def test_a_unit_that_is_no_code_is_an_unknown_unit(unit):
    """Refused as the JSON path refuses it, never an AttributeError from the lookup."""
    for build in (lambda: Length.of(1, unit), lambda: Length.parse("1", unit),
                  lambda: Weight.of(1, unit), lambda: Weight.parse("1", unit)):
        with pytest.raises(InvalidRequestError) as caught:
            build()
        assert caught.value.reason == "invalid_unit"


def test_negative_measures_are_rejected():
    with pytest.raises(ValueError):
        Length(-1)
    with pytest.raises(ValueError):
        Weight(-1)


def test_absurdly_precise_decimals_are_rejected():
    """A shared cap with PHP, which cannot hold 10**19 in an integer. Diverging on the
    accepted range between languages is exactly what this library exists to avoid."""
    assert Length.of("0." + "1" * 18, "mm").ticks >= 0
    with pytest.raises(ValueError):
        Length.of("0." + "1" * 19, "mm")


@pytest.mark.parametrize("text", ["", "abc", "1 2 3", "--1", "1/2/3"])
def test_unparseable_text_is_rejected(text):
    with pytest.raises(Exception):
        Length.mm(text)


# ---------------------------------------------------------------------- projection

def test_ordering_is_by_tick_count():
    assert Length.mm(1) < Length.mm(2)
    assert max(Weight.of(1, "kg"), Weight.of(999, "g")) == Weight.of(1, "kg")


def test_as_fraction_is_exact():
    assert Length.inches(1).as_fraction("mm") == Fraction(127, 5)
    assert Length.mm(100).as_fraction("cm") == Fraction(10)


@pytest.mark.parametrize("text", ["100", "25.4", "0.0625"])
def test_decimal_rendering_round_trips(text):
    assert Length.mm(Length.mm(text).decimal("mm")) == Length.mm(text)


def test_to_dict_carries_the_exact_ticks_alongside_the_display_value():
    assert Length.inches(1).to_dict("mm") == {"ticks": 406_400, "value": "25.4", "unit": "mm"}
    assert Weight.of(1, "kg").to_dict("g") == {"ticks": 8_000_000_000, "value": "1000", "unit": "g"}


# ---------------------------------------------------------------------- parsed once per request

def test_parsed_measures_answer_a_repeated_spelling_with_the_first_parse():
    measures = ParsedMeasures()
    first = measures.read(Length, "500", "mm")
    assert measures.read(Length, "500", "mm") is first
    assert measures.read(Length, "500", "cm") == Length.of(500, "cm")
    assert measures.read(Weight, "500", "g") == Weight.of(500, "g")


def test_parsed_measures_never_answer_a_boolean_with_an_integer():
    measures = ParsedMeasures()
    assert measures.read(Length, 1, "mm") == Length.mm(1)
    with pytest.raises(TypeError):
        measures.read(Length, True, "mm")


def test_parsed_measures_refuse_a_bad_spelling_on_every_read():
    measures = ParsedMeasures()
    for _ in range(2):
        with pytest.raises(ValueError, match="cannot be negative"):
            measures.read(Length, "-1", "mm")


def test_parsed_measures_answer_a_repeated_object_with_the_first_parse():
    measures = ParsedMeasures()
    first = measures.read(Length, {"value": "2", "unit": "in"}, "mm")
    assert first == Length.inches(2)
    assert measures.read(Length, {"value": "2", "unit": "in"}, "mm") is first
    assert measures.read(Length, {"value": "2"}, "in") is first
    assert measures.read(Length, {"value": "2"}, "mm") == Length.mm(2)


def test_parsed_measures_key_an_object_by_each_field_and_its_type():
    measures = ParsedMeasures()
    assert measures.read(Length, {"value": 1}, "mm") == Length.mm(1)
    assert measures.read(Length, {"value": "1"}, "cm") == Length.of(1, "cm")
    assert measures.read(Length, {"value": "1", "unit": "cm"}, "mm") == Length.of(1, "cm")
    with pytest.raises(TypeError, match="a boolean is not a measure"):
        measures.read(Length, {"value": True}, "mm")
    assert measures.read(Weight, {"value": 1}, "g") == Weight.of(1, "g")


def test_parsed_measures_leave_what_is_no_spelling_to_the_parser():
    measures = ParsedMeasures()
    length = Length.mm(3)
    assert measures.read(Length, length, "mm") is length
    assert measures.read(Length, Decimal("2.5"), "mm") == Length.of("2.5", "mm")
    for _ in range(2):
        with pytest.raises(KeyError):
            measures.read(Length, {"unit": "mm"}, "mm")


@pytest.mark.parametrize("spelling, error, message", [
    ({"value": "-1", "unit": "mm"}, ValueError, "length cannot be negative"),
    ({"value": "1", "unit": "furlong"}, ValueError, "unsupported length unit: furlong"),
    ({"value": True}, TypeError, "a boolean is not a measure"),
    ({"value": [1]}, ValueError, r"invalid decimal or fraction: \[1\]"),
    ({"value": "1", "unit": ["mm"]}, ValueError, r"unsupported length unit: \['mm'\]"),
])
def test_parsed_measures_refuse_a_bad_object_on_every_read(spelling, error, message):
    """A refused object is never kept, and one the table cannot hash is the parser's to refuse,
    so every read raises what `parse` raises."""
    measures = ParsedMeasures()
    with pytest.raises(error, match=message) as direct:
        Length.parse(spelling, "mm")
    for _ in range(2):
        with pytest.raises(type(direct.value), match=message) as caught:
            measures.read(Length, spelling, "mm")
        assert str(caught.value) == str(direct.value)


# Short ids: pytest puts a test's id in PYTEST_CURRENT_TEST, and Windows caps a variable at 32767.
@pytest.mark.parametrize("text", ["9" * 1_000_000, "1" * 5000, "1" * 5000 + "/1", "1 " + "1" * 5000 + "/1"],
                         ids=["a-million-digits", "5000-digits", "5000-digit-numerator", "5000-digit-mixed-fraction"])
def test_a_measure_past_every_maximum_is_read_in_linear_time_and_stays_past_it(text):
    """A long measure is saturated rather than read digit by digit: `Fraction(Decimal(...))` took
    48 s on a million digits, and `int` refuses past 4300 digits."""
    assert _fraction(text) > 10 ** 60


@pytest.mark.parametrize("text, ticks", [
    ("2" + "0" * 63 + "/1" + "0" * 63, 32_000),
    ("5" + "0" * 64 + "/1" + "0" * 64, 80_000),
    ("2" + "0" * 70 + "/1" + "0" * 70, 32_000),
    ("5" + "0" * 64 + "/1" + "0" * 60 + " ticks", 50_000),
    ("9" + "0" * 59 + "/9" + "0" * 64, 0),
    ("1 1" + "0" * 70 + "/2" + "0" * 70, 24_000),
    ("15" + "0" * 70 + "/1" + "0" * 71 + " ticks", 2),
    ("2" + "0" * 4299 + "/1" + "0" * 4299, 32_000),
    ("1/1" + "0" * 5000, 0),
    ("0/1" + "0" * 5000, 0),
], ids=["64-digits", "65-digits", "71-digits", "longer-numerator", "longer-denominator", "mixed",
        "tie-to-even", "4300-digits", "vanishing", "zero"])
def test_a_fraction_with_long_sides_is_read_as_its_value(text, ticks):
    """Capping each side at 64 digits before the division read 5 mm as 1 mm."""
    assert Length.parse(text).ticks == ticks


@pytest.mark.parametrize("text", ["2" + "0" * 4300 + "/1" + "0" * 4300, "1 1" + "0" * 4300 + "/2" + "0" * 4300],
                         ids=["fraction", "mixed"])
def test_a_fraction_with_more_than_4300_digits_on_a_side_is_refused(text):
    with pytest.raises(InvalidRequestError, match="more than 4300 digits on a side"):
        Length.parse(text)


def test_leading_zeros_are_not_significant_digits():
    assert _fraction("0" * 5000 + "100") == 100
    assert _fraction("0" * 5000 + "100/1") == 100
    assert _fraction("-" + "0" * 5000 + "12.50") == Fraction(-25, 2)


@pytest.mark.skipif(not hasattr(sys, "get_int_max_str_digits"), reason="requires configurable integer parsing")
def test_exact_fractions_do_not_depend_on_the_python_integer_string_limit():
    code = """
import sys
from packvium import Length, pack_from_dict

assert sys.get_int_max_str_digits() == 640
for digits in (641, 4300):
    zeros = '0' * (digits - 1)
    assert Length.parse('2' + zeros + '/1' + zeros).ticks == 32000
    assert Length.parse('1 1' + zeros + '/2' + zeros).ticks == 24000
result = pack_from_dict({
    'items': [{'id': 'item', 'dimensions': {'length': '2' + zeros + '/1' + zeros, 'width': 2, 'height': 2}}],
    'containers': [{'id': 'box', 'inner_dimensions': {'length': 2, 'width': 2, 'height': 2}}],
})
assert not result['unpacked_items']
assert sys.get_int_max_str_digits() == 640
"""
    subprocess.run([sys.executable, "-c", code], check=True,
                   env={**os.environ, "PYTHONINTMAXSTRDIGITS": "640",
                        "PYTHONPATH": os.pathsep.join(sys.path)})
