#!/usr/bin/env python3
"""The next pre-release version, from the release tags so far.

After 1.2.3-beta.4 comes 1.2.3-beta.5, after a final 1.2.3 comes 1.2.4-beta.1.
The beta number stays a single digit: GitHub lists 1.2.3-beta.10 between beta.5 and
beta.4, and HACS takes the first entry as the newest. So after beta.9 (or a later one)
comes 1.2.4-beta.1; make a final release before that.

    git tag --list 'v*' | scripts/next_version.py
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable

_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?$")

LAST_BETA = 9

# major, minor, patch, beta number (None: final release)
Version = tuple[int, int, int, int | None]


def parse(tag: str) -> Version | None:
    if not (match := _TAG.match(tag.strip())):
        return None
    major, minor, patch, beta = match.groups()
    return int(major), int(minor), int(patch), None if beta is None else int(beta)


def _order(version: Version) -> tuple[int, int, int, float]:
    """A final release sorts after all betas of the same number."""
    major, minor, patch, beta = version
    return major, minor, patch, float("inf") if beta is None else beta


def next_beta(tags: Iterable[str]) -> str:
    versions = [v for v in map(parse, tags) if v is not None]
    if not versions:
        return "0.1.0-beta.1"
    major, minor, patch, beta = max(versions, key=_order)
    if beta is None or beta >= LAST_BETA:
        return f"{major}.{minor}.{patch + 1}-beta.1"
    return f"{major}.{minor}.{patch}-beta.{beta + 1}"


if __name__ == "__main__":
    print(next_beta(sys.stdin))
