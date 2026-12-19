#!/usr/bin/env python3
"""Fail when a change touches a test marked `observed` (AGENTS.md).

Such a test reproduces what a real drive did; changing or deleting it to make a
change pass hides a regression. The tests are compared as syntax trees, so
reformatting and comments do not count; docstrings, the marker and every other
part of the test do. The maintainer approves an intended change with the pull
request label `test-change-approved` (.github/workflows/observed-tests.yml).

    scripts/observed_guard.py "$(git rev-parse origin/main)"
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

type TestId = str
"""`path::Class::test`, like pytest."""
type Tree = str
"""A test as a syntax tree (`ast.dump`), without positions."""

TESTS = "tests"
_COMMIT = re.compile(r"[0-9a-f]{40}")


def _is_observed(decorator: ast.expr) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return ast.unparse(target) == "pytest.mark.observed"


def observed_tests(path: str, source: str) -> dict[TestId, Tree]:
    """The tests in `source` marked observed, by id."""
    found: dict[TestId, Tree] = {}

    def visit(nodes: Iterable[ast.stmt], prefix: str, class_observed: bool) -> None:
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}::{node.name}", any(map(_is_observed, node.decorator_list)))
            elif (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name.startswith("test")
                and (class_observed or any(map(_is_observed, node.decorator_list)))
            ):
                found[f"{prefix}::{node.name}"] = ast.dump(node)

    visit(ast.parse(source).body, path, class_observed=False)
    return found


def changed(before: Mapping[TestId, Tree], after: Mapping[TestId, Tree]) -> list[TestId]:
    """Observed tests that are gone or differ. New ones are welcome."""
    return sorted(test for test, tree in before.items() if after.get(test) != tree)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _observed_at(base: str) -> dict[TestId, Tree]:
    found: dict[TestId, Tree] = {}
    for path in _git("ls-tree", "-r", "--name-only", base, "--", TESTS).splitlines():
        if path.endswith(".py"):
            found |= observed_tests(path, _git("show", f"{base}:{path}"))
    return found


def _observed_now() -> dict[TestId, Tree]:
    found: dict[TestId, Tree] = {}
    for file in sorted(Path(TESTS).rglob("*.py")):
        found |= observed_tests(file.as_posix(), file.read_text(encoding="utf-8"))
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not _COMMIT.fullmatch(argv[1]):
        print(__doc__, file=sys.stderr)
        return 2
    touched = changed(_observed_at(argv[1]), _observed_now())
    if not touched:
        return 0
    print("These observed tests were changed or removed (AGENTS.md: they may not change):")
    for test in touched:
        print(f"  {test}")
    print("If the change is intended, list it under 'Changed tests' in the pull request;")
    print("the maintainer approves it with the label test-change-approved.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
