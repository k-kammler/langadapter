"""A mutation run's kill matrix: the attribution it records, the tests each
kill names, the mutant's key on every row, the summary after an edit, and
the score of a run that did not complete."""
import dataclasses

import pytest

from langadapter.outcomes import (
    ExecutionIdentity, FileIdentity, ObservationIdentity, ToolchainIdentity,
)
from langadapter import mutation as km
from langadapter.mutation import (
    BY_FAILING_TEST, SURVIVED, Classification, MutationClass,
)
from langadapter.mutation import (
    Mutant, MutationIdentity, MutationRun, mutant_key,
)
from langadapter.outcomes import Outcome
from langadapter.suites import TestId

A = TestId("test_a.py", "test_one", text="test_a.py::test_one")
B = TestId("test_b.py", "test_two", text="test_b.py::test_two")
DETECTED_BY_TEST = Classification("killed", MutationClass.DETECTED,
                                  BY_FAILING_TEST)


def _mutant(job, row, classification, killing_tests=()):
    row = {"id": job, **row}
    return Mutant(
        key=mutant_key("m.py", "core/Op", 0, row.get("line"), 0, "d" + job),
        engine_id=job, test_outcome=None, worker_outcome=None,
        classification=classification, killers=tuple(row.get("killers", ())),
        diff="d" + job, row=row, killing_tests=tuple(killing_tests))


def _run(*mutants, attribution="all"):
    identity = MutationIdentity(
        observation=ObservationIdentity(
            target=FileIdentity("m.py", "0" * 64),
            suite=(FileIdentity("test_a.py", "1" * 64),
                   FileIdentity("test_b.py", "2" * 64)),
            toolchain=ToolchainIdentity("CPython", "3.12"),
            instrument=None, execution=ExecutionIdentity("local")),
        catalogue="full", operators=(), per_mutant_timeout_s=10,
        attribution=attribution, workers=1)
    rows = [dict(m.row) for m in mutants]
    return MutationRun(target_file="m.py", mutants=tuple(mutants),
                       summary=km._summarize(rows), requested_catalogue="full",
                       requested_operators=(), identity=identity)


@pytest.mark.parametrize("attribution", ["first", "all"])
def test_a_runs_matrix_records_how_it_recorded_killing_tests(attribution):
    """A stored matrix names its run's attribution, so a reader knows whether
    every killing test is in it."""
    assert _run(attribution=attribution).to_kill_matrix()["attribution"] == attribution


def test_a_runs_matrix_names_each_kills_recorded_tests():
    """A row with killers names the tests the run recorded as its killers
    and the killers it placed in none."""
    measured = _run(
        _mutant("by_a", {"line": 2, "status": "killed", "killers": ["../x/test_a.py::test_one"]},
                DETECTED_BY_TEST, [A]),
        _mutant("lives", {"line": 4, "status": "survived"}, Classification(
            "survived", MutationClass.UNDETECTED, SURVIVED)))
    rows = {row["id"]: row for row in measured.to_kill_matrix()["mutants"]}
    assert rows["by_a"]["killing_tests"] == [dataclasses.asdict(A)]
    assert "unmatched_killers" not in rows["by_a"]
    assert "killing_tests" not in rows["lives"]
    (unplaced,) = _run(dataclasses.replace(_mutant(
        "by_c", {"line": 3, "status": "killed",
                 "killers": ["../x/test_b.py::test_two", "elsewhere.py::test_x"]},
        DETECTED_BY_TEST, [B]), unmatched_killers=("elsewhere.py::test_x",))).to_kill_matrix()["mutants"]
    assert unplaced["killing_tests"] == [dataclasses.asdict(B)]
    assert unplaced["unmatched_killers"] == ["elsewhere.py::test_x"]


def test_every_row_of_a_saved_run_carries_the_mutants_key():
    key = mutant_key("calc.py", "core/AddToSub", 2, 7, 11, "-a + b\n+a - b")
    row = {"id": "job-1", "line": 7, "operator": "core/AddToSub", "status": "killed",
           "killers": ["t::a"], "killer": "t::a"}
    run = MutationRun("calc.py", (Mutant(key, "job-1", None, None, DETECTED_BY_TEST, ("t::a",),
                                         "-a + b\n+a - b", row),), {}, "full", ())
    (saved,) = run.to_kill_matrix()["mutants"]
    assert saved["key"] == dataclasses.asdict(key)


def test_a_mutants_key_names_its_file_with_forward_slashes_on_every_system():
    """A key made from the system's path form, with backslashes on Windows,
    names its file with forward slashes, as the mutant's id does, so keys
    of one source agree across systems."""
    from pathlib import Path

    key = mutant_key(str(Path("src") / "calc.py"), "core/AddToSub", 2, 7, 11, "-a\n+b")
    assert key.file == "src/calc.py"
    assert mutant_key(None, "core/AddToSub", 2, 7, 11, "-a\n+b").file is None


def test_refresh_summary_after_in_place_status_edit() -> None:
    matrix = {"mutants": [
        {"id": 1, "status": "timeout", "killers": [], "line": 10},
        {"id": 2, "status": "survived", "killers": [], "line": None},
    ], "summary": {}}
    matrix["mutants"][0]["status"] = "killed"
    matrix["mutants"][0]["unresolved"] = True

    assert km.refresh_summary(matrix)["summary"] == {
        "total": 2,
        "detected": 1,
        "survived": 1,
        "timeout": 0,
        "non_viable": 0,
        "untested": 0,
        "unresolved": 1,
    }


def test_failed_and_incomplete_runs_have_no_final_score():
    failed = MutationRun.failed("m.py", Outcome.MISSING_SETUP, "tool unavailable")
    assert failed.score() is None
    incomplete = dataclasses.replace(
        _run(_mutant("by_a", {"line": 2, "status": "killed", "killers": ["test_a.py::test_one"]},
                     DETECTED_BY_TEST, [A])),
        outcome=Outcome.TIMED_OUT, incomplete={"pending": 1})
    assert incomplete.score() is None
    assert incomplete.progress_score() == 100
    assert km.matrix_score_percent(incomplete.to_kill_matrix()) is None
