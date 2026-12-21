"""A mapping a value object owns and nobody can change, that still behaves as the dict 1.13 kept.

`CandidateResult.metrics` and `OutcomeEvent.payload` were plain dicts until 1.13, so callers
serialised them with `json.dumps`, copied, pickled and `dataclasses.asdict`-ed the objects that
hold them. A `MappingProxyType` freezes the data but breaks all four, so the frozen mapping is a
`dict` whose mutators refuse. It guards against an accidental change, not a deliberate one:
`dict.update(mapping, ...)` called on the base class still reaches the storage.
"""

from __future__ import annotations

import copy
from typing import Any, NoReturn


class ReadOnlyDict(dict):  # type: ignore[type-arg]
    """A `dict` that refuses every change after construction."""

    __slots__ = ()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if self:
            self._refuse()
        super().__init__(*args, **kwargs)

    def _refuse(self, *_args: Any, **_kwargs: Any) -> NoReturn:
        raise TypeError(f"'{type(self).__name__}' object is read-only")

    __setitem__ = __delitem__ = __ior__ = _refuse  # type: ignore[assignment]
    clear = pop = popitem = setdefault = update = _refuse  # type: ignore[assignment]

    def __reduce__(self) -> tuple[type, tuple[dict[str, Any]]]:
        return type(self), (dict(self),)

    def __copy__(self) -> ReadOnlyDict:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> ReadOnlyDict:
        return type(self)(copy.deepcopy(dict(self), memo))
