import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "observed_guard", Path(__file__).parents[2] / "scripts" / "observed_guard.py"
)
assert _spec is not None and _spec.loader is not None
observed_guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(observed_guard)

BEFORE = '''
import pytest

@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_seen(hass):
    """Seen live."""
    assert await close(hass) == "stopped"

@pytest.mark.assumed("review finding")
def test_guess():
    assert guess() == 1

@pytest.mark.observed("docs/drive.md: Advertisement")
class TestRun:
    def test_in_class(self):
        assert run() == 18
'''


def _changed(after: str) -> list[str]:
    touched: list[str] = observed_guard.changed(
        observed_guard.observed_tests("t.py", BEFORE), observed_guard.observed_tests("t.py", after)
    )
    return touched


def test_finds_the_observed_tests_only() -> None:
    assert sorted(observed_guard.observed_tests("t.py", BEFORE)) == ["t.py::TestRun::test_in_class", "t.py::test_seen"]


def test_unchanged_or_only_reformatted_passes() -> None:
    assert _changed(BEFORE) == []
    reformatted = BEFORE.replace(
        '    assert await close(hass) == "stopped"', '    # comment\n    assert (await close(hass)) == "stopped"'
    )
    assert _changed(reformatted) == []


def test_a_changed_expectation_fails() -> None:
    assert _changed(BEFORE.replace('"stopped"', '"closing"')) == ["t.py::test_seen"]


def test_a_changed_marker_fails() -> None:
    assert _changed(BEFORE.replace('observed("docs/drive.md: Channels', 'assumed("docs/drive.md: Channels')) == [
        "t.py::test_seen"
    ]


def test_a_removed_test_fails() -> None:
    assert _changed(BEFORE.replace("def test_in_class", "def helper")) == ["t.py::TestRun::test_in_class"]


def test_other_tests_may_change_and_new_ones_come() -> None:
    after = (
        BEFORE.replace("guess() == 1", "guess() == 2")
        + """
@pytest.mark.observed("docs/drive.md: Pairing")
def test_new():
    assert True
"""
    )
    assert _changed(after) == []


RUN = "tests/recordings/run.jsonl"


def test_a_recorded_run_is_evidence_as_a_whole() -> None:
    before = observed_guard.evidence(RUN, '{"t": 0.0}\n')
    assert observed_guard.changed(before, observed_guard.evidence(RUN, '{"t": 0.0}\n')) == []
    assert observed_guard.changed(before, observed_guard.evidence(RUN, '{"t": 0.5}\n')) == [RUN]
    assert observed_guard.changed(before, {}) == [RUN]


def test_only_tests_and_recorded_runs_are_evidence() -> None:
    paths = ["tests/lib/test_a.py", RUN, "tests/recordings/README.md", "tests/e2e/data.jsonl"]
    assert [path for path in paths if observed_guard.is_evidence(path)] == ["tests/lib/test_a.py", RUN]
