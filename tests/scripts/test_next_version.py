import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "next_version", Path(__file__).parents[2] / "scripts" / "next_version.py"
)
assert _spec is not None and _spec.loader is not None
next_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(next_version)


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["v0.1.0", "v0.2.0-beta.1"], "0.2.0-beta.2"),
        (["v0.2.0-beta.7", "v0.2.0-beta.8"], "0.2.0-beta.9"),
        (["v0.2.0-beta.8", "v0.2.0-beta.9"], "0.2.1-beta.1"),  # never two digits
        (["v0.2.0-beta.9", "v0.2.0-beta.10"], "0.2.1-beta.1"),
        (["v0.2.9-beta.1", "v0.2.10-beta.1"], "0.2.10-beta.2"),  # numbers, not text
        (["v0.2.0-beta.3", "v0.2.0"], "0.2.1-beta.1"),  # the final release came after its betas
        (["v0.10.0", "v0.9.0"], "0.10.1-beta.1"),
        (["v0.1.0\n", "nightly", "v1.0.0-rc.1"], "0.1.1-beta.1"),  # other tags are ignored
        ([], "0.1.0-beta.1"),
    ],
)
def test_next_beta(tags: list[str], expected: str) -> None:
    assert next_version.next_beta(tags) == expected
