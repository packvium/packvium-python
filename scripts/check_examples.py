#!/usr/bin/env python3
"""Run every example in this repository and diff its output against the recorded one.

An example that still runs but now prints a different answer teaches the reader a
different thing -- a scoring change, a renamed field, one more container opened -- and
no test notices. So the answer each example prints is recorded beside it, under
`examples/expected/<name>.out`, and this script fails when a run disagrees.

Facts about the machine rather than about the packing are masked before comparing:
elapsed times, the version string, and which backend answered (a compiled engine and
its fallback; which one a host has is not part of the lesson).

    python scripts/check_examples.py --suffix .py -- python
    python scripts/check_examples.py --suffix .rs -- cargo run --quiet --example {name}

The command runs once per example from the current directory. `{name}` stands for the
example's file stem and `{path}` for its path; with neither, the path is appended.

Standard library only, Python 3.9+: every repository that ships examples runs this.
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

TIMEOUT_SECONDS = 300

#: `duration_ms`/`elapsed_ms` measure the run, not the answer: the one number in a result
#: that legitimately differs between two identical solves.
TIMING = re.compile(r'("(?:duration_ms|elapsed_ms)":\s*)\d+|(\bin )\d+( ms\b)')

#: Which engine answered is a property of the host -- whether a compiled engine is
#: installed there. The Node package names its backends `javascript`, `native` and `rust`;
#: the PHP bridge and the Python adapter name theirs `rust` and `php`/`python`.
BACKEND = re.compile(r"\b(?:native|javascript|rust|php|python)\b(?= backend\b)|(?<=^backend: )\S+",
                     re.MULTILINE)

#: The version string moves every release; an example's lesson does not.
VERSION = re.compile(r"\b\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?\b")


def mask(output: str) -> str:
    masked = TIMING.sub(r"\1\2<masked>\3", output)
    masked = BACKEND.sub("<backend>", masked)
    return VERSION.sub("<version>", masked)


class ExampleFailed(Exception):
    """An example that could not be run to completion."""


def argv_for(command: Sequence[str], example: Path) -> list[str]:
    placeholders = {"{name}": example.stem, "{path}": example.as_posix()}
    if not any(token in placeholders for token in command):
        return [*command, example.as_posix()]
    return [placeholders.get(token, token) for token in command]


def run(command: Sequence[str], example: Path, environment: dict[str, str]) -> str:
    finished = subprocess.run(
        argv_for(command, example),
        env={**os.environ, **environment, "PYTHONIOENCODING": "utf-8"},
        capture_output=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS, check=False,
    )
    if finished.returncode != 0:
        raise ExampleFailed(f"exited {finished.returncode}:\n{finished.stderr}")
    return mask(finished.stdout)


def drift(committed: str, actual: str, name: str) -> str | None:
    if actual == committed:
        return None
    diff = difflib.unified_diff(committed.splitlines(), actual.splitlines(),
                                fromfile=f"expected/{name}", tofile=f"actual/{name}", lineterm="")
    return "output drifted:\n" + "\n".join(diff)


def check(examples: Sequence[Path], expected: Path, command: Sequence[str],
          environment: dict[str, str]) -> list[str]:
    """Every problem found, one entry per example; an empty list means all of them match."""
    problems = []
    for example in examples:
        record = expected / f"{example.stem}.out"
        if not record.is_file():
            problems.append(f"{example.name}: no recorded output at {record.as_posix()}")
            continue
        try:
            actual = run(command, example, environment)
        except (ExampleFailed, subprocess.TimeoutExpired) as error:
            problems.append(f"{example.name}: {error}")
            continue
        reason = drift(record.read_text(encoding="utf-8"), actual, example.name)
        if reason:
            problems.append(f"{example.name}: {reason}")
    stems = {example.stem for example in examples}
    problems.extend(f"{record.name}: recorded for an example that does not exist"
                    for record in sorted(expected.glob("*.out")) if record.stem not in stems)
    return problems


def parse_environment(pairs: Sequence[str]) -> dict[str, str]:
    environment = {}
    for pair in pairs:
        name, separator, value = pair.partition("=")
        if not separator or not name:
            raise SystemExit(f"--env expects NAME=VALUE, got {pair!r}")
        environment[name] = value
    return environment


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--suffix", required=True, help="the file suffix of an example, e.g. .py")
    parser.add_argument("--examples", type=Path, default=Path("examples"))
    parser.add_argument("--expected", type=Path, default=None,
                        help="recorded outputs (default: <examples>/expected)")
    parser.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                        help="set for every example run (repeatable)")
    parser.add_argument("command", nargs="+", help="how one example is run")
    arguments = parser.parse_args(argv)

    examples = sorted(arguments.examples.glob(f"*{arguments.suffix}"))
    if not examples:
        print(f"examples: no *{arguments.suffix} in {arguments.examples.as_posix()}",
              file=sys.stderr)
        return 1
    expected = arguments.expected or arguments.examples / "expected"
    problems = check(examples, expected, arguments.command, parse_environment(arguments.env))
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f"examples: {len(problems)} problem(s) across {len(examples)} examples", file=sys.stderr)
        return 1
    print(f"examples: {len(examples)} examples match their recorded output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
