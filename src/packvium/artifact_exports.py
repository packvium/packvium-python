"""JSON, CSV and print-ready work orders from an operational artifact.

Each export is a pure function of the artifact: no solver, carrier, renderer or clock, so an
export is replayable from the artifact it came from and four engines emit the same bytes.

- JSON is the artifact's RFC 8785 canonical form.
- CSV has one row per packing step and one per unplaced item. It is RFC 4180: a header row,
  CRLF after every row, and a field quoted only when it holds a comma, quote, CR or LF.
- The work order is one self-contained HTML document: inline print styles, no script, no
  external resource, ASCII source with entities for the few typographic characters.

Values are copied, never re-rendered or reinterpreted. That includes a CSV field beginning
with `=`: prefixing it would change an identifier a warehouse system matches on, so opening
the file in a spreadsheet is the reader's decision (`docs/OPERATIONAL-ARTIFACTS.md`).
"""

from __future__ import annotations

import json
from typing import Any, Iterable, List, Mapping, Optional, Sequence

from ._canonical_json import MAX_EXACT_MAGNITUDE
from .artifacts import FORMAT, OperationalArtifactError, canonical_artifact_json

__all__ = ["CSV_COLUMNS", "export_csv", "export_json", "export_work_order_html"]

CSV_COLUMNS = (
    "record", "container_index", "container_type", "sequence", "item_type", "orientation",
    "x_ticks", "y_ticks", "z_ticks", "x", "y", "z", "length", "width", "height", "length_unit",
    "reason", "proof_level",
)

_CSV_SPECIAL = (",", '"', "\r", "\n")

_STYLE = (
    "body{font-family:system-ui,sans-serif;margin:24px;color:#111}"
    "h1{font-size:20px}h2{font-size:16px;margin-top:24px}"
    "table{border-collapse:collapse;width:100%;margin:8px 0 16px}"
    "th,td{border:1px solid #999;padding:4px 6px;text-align:left;font-size:12px;vertical-align:top}"
    "th{background:#eee}"
    ".facts td:first-child{width:28%;font-weight:600}"
    "@media print{body{margin:0}section.container{break-after:page}tr{break-inside:avoid}}"
)

_DASH = "&mdash;"


def export_json(artifact: Mapping[str, Any]) -> str:
    found = artifact.get("format") if isinstance(artifact, Mapping) else None
    if found != FORMAT:
        raise OperationalArtifactError("unknown_format", f"cannot export format {found!r}; this exporter reads {FORMAT}")
    return canonical_artifact_json(artifact)


def export_csv(artifact: Mapping[str, Any]) -> str:
    document = _require(artifact)
    work_order = _member(document, "work_order")
    rows: List[Sequence[Any]] = [CSV_COLUMNS]
    for container in _entries(_member(work_order, "containers")):
        for line in _entries(_member(container, "lines")):
            reference = _member(line, "placement")
            ticks = _member(reference, "position_ticks")
            position, dimensions = _member(line, "position"), _member(line, "dimensions")
            rows.append((
                "step", _member(reference, "container_index"), _member(container, "container_type"), line.get("sequence"),
                _member(reference, "item_type"), _member(reference, "orientation"), _member(ticks, "x"), _member(ticks, "y"), _member(ticks, "z"),
                _member(position, "x"), _member(position, "y"), _member(position, "z"),
                _member(dimensions, "length"), _member(dimensions, "width"), _member(dimensions, "height"), _member(work_order, "length_unit"),
                None, None,
            ))
    for unplaced in _entries(_member(_member(document, "plan"), "unplaced")):
        facts = _member(unplaced, "facts")
        rows.append(("unplaced", None, None, None, _member(facts, "item_type"), None, None, None, None,
                     None, None, None, None, None, None, None, _member(facts, "reason"), _member(facts, "proof_level")))
    return "".join(",".join(_csv_field(value) for value in row) + "\r\n" for row in rows)


def export_work_order_html(artifact: Mapping[str, Any]) -> str:
    document = _require(artifact)
    plan, work_order, provenance = _member(document, "plan"), _member(document, "work_order"), _member(document, "provenance")
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Packing work order</title>",
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        "<h1>Packing work order</h1>",
        '<table class="facts">',
        *_fact_rows(document, plan, provenance),
        "</table>",
    ]
    for plan_container, container in zip(_entries(_member(plan, "containers")), _entries(_member(work_order, "containers"))):
        lines.extend(_container_section(plan_container, container, work_order))
    lines.extend(_unplaced_section(_entries(_member(plan, "unplaced"))))
    lines.extend(["</body>", "</html>"])
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------ HTML


def _fact_rows(document: Mapping[str, Any], plan: Mapping[str, Any], provenance: Mapping[str, Any]) -> List[str]:
    facts, replay, solver = _member(plan, "facts"), _member(provenance, "replay"), _member(provenance, "solver")
    feasibility = _member(facts, "feasibility")
    replay_text = _escape(_member(replay, "level")) + (f" ({_escape(_member(replay, 'because'))})" if _member(replay, "because") else "")
    solver_text = (
        f"{_escape(_member(solver, 'profile'))} / {_escape(_member(solver, 'solver'))} / seed {_escape(_member(solver, 'seed'))}"
        if solver else _DASH
    )
    catalogs = ", ".join(
        f"{_escape(catalog.get('catalog_id'))} v{_escape(catalog.get('version'))}"
        for catalog in (entry if isinstance(entry, Mapping) else {}
                        for entry in _entries(_member(provenance, "catalog_versions_used"))))
    rows = (
        ("Status", _escape(_member(facts, "status"))),
        ("Objective", _or_dash(_member(plan, "objective"))),
        ("Containers", _escape(_member(facts, "container_count"))),
        ("Score", "[" + ", ".join(_escape(term) for term in _entries(_member(facts, "score"))) + "]"),
        ("Feasibility", _or_dash(feasibility.get("code") if isinstance(feasibility, Mapping) else None)),
        ("Replay", replay_text),
        ("Solver", solver_text),
        ("Catalogs", catalogs or _DASH),
        ("Packvium", _escape(_member(document, "suite_version"))),
    )
    return [f"<tr><td>{label}</td><td>{value}</td></tr>" for label, value in rows]


def _container_section(plan_container: Mapping[str, Any], container: Mapping[str, Any],
                       work_order: Mapping[str, Any]) -> List[str]:
    facts = _member(plan_container, "facts")
    weight_unit, length_unit = _escape(_member(work_order, "weight_unit")), _escape(_member(work_order, "length_unit"))
    lines = [
        '<section class="container">',
        f"<h2>Container {_ordinal(_member(container, 'container_index'))}: {_or_dash(_member(container, 'container_type'))}</h2>",
        f"<p>Payload {_escape(_member(container, 'payload_weight'))} {weight_unit} &middot; "
        f"Gross {_escape(_member(container, 'gross_weight'))} {weight_unit} &middot; "
        f"Utilization {_or_dash(_member(facts, 'volume_utilization'))}</p>",
    ]
    if _member(plan_container, "order") == "loading":
        lines.append("<p>Order: loading. Follow the steps in sequence.</p>")
    else:
        lines.append("<p>Order: unavailable. No safe loading order was supplied, so the steps are not numbered.</p>")
    lines.extend([
        "<table>",
        f"<thead><tr><th>Step</th><th>Item</th><th>Orientation</th><th>Position x, y, z ({length_unit})</th>"
        f"<th>Size l &times; w &times; h ({length_unit})</th><th>Done</th></tr></thead>",
        "<tbody>",
    ])
    for line in _entries(_member(container, "lines")):
        reference, position, size = _member(line, "placement"), _member(line, "position"), _member(line, "dimensions")
        lines.append(
            f"<tr><td>{_escape(line.get('sequence', ''))}</td><td>{_escape(_member(reference, 'item_type'))}</td>"
            f"<td>{_escape(_member(reference, 'orientation'))}</td>"
            f"<td>{_escape(_member(position, 'x'))}, {_escape(_member(position, 'y'))}, {_escape(_member(position, 'z'))}</td>"
            f"<td>{_escape(_member(size, 'length'))} &times; {_escape(_member(size, 'width'))} &times; {_escape(_member(size, 'height'))}</td>"
            "<td>&#9744;</td></tr>"
        )
    lines.extend(["</tbody>", "</table>", "</section>"])
    return lines


def _unplaced_section(unplaced: Iterable[Mapping[str, Any]]) -> List[str]:
    entries = list(unplaced)
    lines = ["<section>", "<h2>Not packed</h2>"]
    if not entries:
        lines.extend(["<p>Every item was packed.</p>", "</section>"])
        return lines
    lines.extend(["<table>", "<thead><tr><th>Item</th><th>Reason</th><th>Proof</th></tr></thead>", "<tbody>"])
    for entry in entries:
        facts = _member(entry, "facts")
        lines.append(f"<tr><td>{_or_dash(_member(facts, 'item_type'))}</td><td>{_or_dash(_member(facts, 'reason'))}</td>"
                     f"<td>{_or_dash(_member(facts, 'proof_level'))}</td></tr>")
    lines.extend(["</tbody>", "</table>", "</section>"])
    return lines


def _member(value: Any, name: str) -> Any:
    """A member a v1 document always has. Its absence means the document is not one this
    exporter knows how to read, whatever its `format` says."""
    if not isinstance(value, Mapping) or name not in value:
        raise OperationalArtifactError("unknown_format", f"the document has no {name} where the format requires one")
    return value[name]


def _entries(value: Any) -> List[Any]:
    if not isinstance(value, list):
        raise OperationalArtifactError("unknown_format", "the document has an object where the format requires a list")
    return value


def _text(value: Any) -> str:
    """The one rendering every engine shares: a string as itself, an integer in decimal, null as
    nothing. Anything else -- a boolean, a float, an object -- has a different default spelling
    in each language, so it is refused rather than printed four ways."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        # Beyond 2^53 - 1 JavaScript has already rounded the integer, so its decimal would differ.
        if abs(value) > MAX_EXACT_MAGNITUDE:
            raise OperationalArtifactError("number_out_of_range", f"{value} is beyond what every engine holds exactly")
        return str(value)
    raise OperationalArtifactError("invalid_value", f"a {type(value).__name__} has no single rendering in a work order")


def _ordinal(index: Any) -> str:
    """A container's 1-based number on the sheet. Computed, so it is checked like `_text`:
    `0.5 + 1` would print `1.5` in one engine and be refused in another."""
    if isinstance(index, bool) or not isinstance(index, int):
        raise OperationalArtifactError("invalid_value", f"container index {index!r} is not an integer")
    return _text(index + 1)


def _escape(value: Any) -> str:
    text = _text(value)
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _or_dash(value: Optional[Any]) -> str:
    return _DASH if value is None else _escape(value)


# ------------------------------------------------------------------------------------- CSV


def _csv_field(value: Any) -> str:
    text = _text(value)
    if any(special in text for special in _CSV_SPECIAL):
        return '"' + text.replace('"', '""') + '"'
    return text


def _require(artifact: Any) -> Mapping[str, Any]:
    """An export reads only a document it knows how to read, and says so when it cannot.

    It reads the artifact *through its canonical form*, so an export is a function of the bytes
    four engines agree on and not of how one language happens to hold them in memory: a `1.0`
    in a Python dict is the `1` that PHP, Rust and JavaScript read back from those bytes.
    """
    found = artifact.get("format") if isinstance(artifact, Mapping) else None
    if found != FORMAT:
        raise OperationalArtifactError("unknown_format", f"cannot export format {found!r}; this exporter reads {FORMAT}")
    return json.loads(canonical_artifact_json(artifact))
