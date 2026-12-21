"""A request's JSON text, read so that an integer literal of any length costs time linear in it.

Every request rule judges an integer by its value, and an integer of more than
`LONGEST_EXACT_INTEGER` digits is past every bound a request has, so such a literal is read as
`10 ** LONGEST_EXACT_INTEGER`, keeping its sign: refused `above_maximum` or
`below_minimum` (or the field's own rule) as the literal itself would be. `int()` on the literal
is what this avoids: it is refused past Python's own limit of 4,300 digits and costs time
quadratic in the length below it (docs/UNITS-AND-NUMERICS.md).
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

__all__ = ["LONGEST_EXACT_INTEGER", "loads_request"]

#: Python's default `sys.get_int_max_str_digits()`, and the longest literal the Java, .NET and
#: Go readers keep exact, so a document every engine can read keeps the same integers in each.
LONGEST_EXACT_INTEGER = 4300

_STAND_IN = 10 ** LONGEST_EXACT_INTEGER
_LONGER_DIGIT_RUN = re.compile("[0-9]{%d}" % (LONGEST_EXACT_INTEGER + 1))


def loads_request(text: str, *, parse_constant: Optional[Callable[[str], Any]] = None) -> Any:
    """`json.loads(text)`, with every integer literal longer than `LONGEST_EXACT_INTEGER` digits
    read as plus or minus `10 ** LONGEST_EXACT_INTEGER`. O(len(text)).

    A text without such a run of digits, which is every ordinary request, is read by
    `json.loads` alone; a run inside a string only sends the text through the slower hook.
    `parse_constant` is `json.loads`'s own hook for `NaN` and `Infinity`, for a reader that
    refuses them.
    """
    if _LONGER_DIGIT_RUN.search(text) is None:
        return json.loads(text, parse_constant=parse_constant)
    return json.loads(text, parse_int=_bounded_integer, parse_constant=parse_constant)


def _bounded_integer(literal: str) -> int:
    negative = literal.startswith("-")
    if len(literal) - negative <= LONGEST_EXACT_INTEGER:
        return int(literal)
    return -_STAND_IN if negative else _STAND_IN
