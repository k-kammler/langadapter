"""Python's excluded items: the regions the helper finds in the project's
interpreter, their lines and arcs as coverage.py names them, and the
observation of a run that covers nothing."""
import sys
import textwrap

import pytest

import langadapter as lb
from langadapter.exclusions import _RULES
from langadapter.outcomes import FileIdentity
from langadapter.python import _exclusions, _exclusions_helper
from langadapter.python.adapter import PythonAdapter
from langadapter.runs import CoverageObservation, SuiteRunRequest
from langadapter.suites import BranchItem

SAMPLE = textwrap.dedent('''\
    import sys


    def after_return(x):
        return x
        y = x + 1
        return y


    def same_line(x):
        return x + 1; y = 2


    def conditional(x):
        if x:
            return 1
        return 2


    def constant_true(x):
        if True:
            x = 4
        else:
            x = 5
        return x


    def constant_false(x):
        if not 1:
            x = 3
        return x


    def one_line(x):
        if True: x = 1
        return x


    def forever():
        while True:
            return 6
        return 7


    def looping(items):
        while True:
            if items:
                break
        return 8


    def windows_only():
        if sys.platform == "win32":
            return "w"
        return "other"


    def checked(flag):
        assert False
        sys.exit(1)
        return flag


    def abstract():
        """Overridden."""
        raise NotImplementedError


    if TYPE_CHECKING:
        import os


    if __name__ == "__main__":
        print(after_return(1))
    ''')


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "sample.py"
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def found(path, rule):
    return [(region["lines"], region["arcs"]) for region in _exclusions_helper.regions(str(path))
            if region["rule"] == rule]


def test_after_jump_takes_the_rest_of_the_block_by_position(sample):
    regions = [r for r in _exclusions_helper.regions(str(sample)) if r["rule"] == "after_jump"]
    assert [r["lines"] for r in regions] == [[6, 7], None]
    # The statement after the return on its own line is excluded by
    # position only, and the return itself is not.
    assert regions[1]["start"] == [11, 16] and regions[1]["end"] == [11, 23]


def test_constant_conditions_exclude_their_dead_side_and_arcs(sample):
    assert found(sample, "constant_branch") == [
        ([42, 42], None),
        ([24, 24], {"from": 21, "outside": [22, 22]}),
        ([30, 30], {"from": 29, "into": [30, 30]}),
        (None, {"from": 40, "outside": [41, 41]}),
        (None, {"from": 46, "outside": [47, 48]}),
    ]


def test_what_no_rule_takes(sample):
    lines = {line for region in _exclusions_helper.regions(str(sample)) if region["lines"]
             for line in range(region["lines"][0], region["lines"][1] + 1)}
    # The conditional return, one-line if, loop with its own break,
    # assert False, sys.exit and TYPE_CHECKING keep their lines.
    for kept in (16, 17, 35, 36, 47, 48, 49, 59, 60, 61, 70):
        assert kept not in lines, kept


def test_the_likely_rules(sample, monkeypatch):
    assert found(sample, "not_implemented") == [([66, 66], None)]
    assert found(sample, "main_guard") == [([74, 74], {"from": 73, "into": [74, 74]})]
    monkeypatch.setitem(_exclusions_helper.PLATFORM, "sys.platform", "linux")
    assert found(sample, "other_platform") == [([54, 54], {"from": 53, "into": [54, 54]})]
    monkeypatch.setitem(_exclusions_helper.PLATFORM, "sys.platform", "win32")
    assert found(sample, "other_platform") == [(None, {"from": 53, "outside": [54, 54]})]


def observation(statements, branches):
    target = FileIdentity("sample.py", "0" * 64)
    return CoverageObservation(target, tuple(statements), (),
                               tuple(BranchItem("sample.py", s, d) for s, d in branches), ())


def test_regions_name_the_observation_s_statements_and_arcs():
    regions = [
        {"rule": "main_guard", "lines": [10, 12], "arcs": {"from": 9, "into": [10, 12]}},
        {"rule": "after_jump", "lines": [11, 12], "arcs": None},
        {"rule": "constant_branch", "lines": [20, 20], "arcs": {"from": 19, "outside": [21, 22]}},
    ]
    observed = observation((9, 10, 11, 19, 21, 23), ((9, 10), (9, -1), (19, 21), (19, 23), (19, -5),
                                                    (11, 23)))
    lines, branches = _exclusions.coverage_items(regions, observed)
    assert [(item.line, item.rule, item.certainty) for item in lines] == [
        (10, "main_guard", "likely"), (11, "after_jump", "proven")]
    assert [(item.branch.source, item.branch.destination, item.rule) for item in branches] == [
        (9, 10, "main_guard"), (19, -5, "constant_branch"), (19, 23, "constant_branch")]


def test_the_unrun_observation_lists_what_a_run_lists(tmp_path):
    """Task 3.1: the statements and branches of coverage.py's report of an
    empty data file equal those of a real run's observation."""
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "sample.py").write_text(SAMPLE.replace("if TYPE_CHECKING:", "if False:"),
                                    encoding="utf-8")
    (root / "tests" / "test_sample.py").write_text(
        "from sample import after_return\n\n\ndef test_it():\n    assert after_return(1) == 1\n",
        encoding="utf-8")
    adapter = PythonAdapter(lb.ProjectContext(root=str(root), interpreter=lb.Interpreter(sys.executable)))
    run = adapter.run_suite(SuiteRunRequest(lb.Suite(str(root / "tests"), ("test_sample.py",)), 120,
                                            coverage_target="sample.py"))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    identity = FileIdentity.of(root / "sample.py", root)
    unrun = _exclusions.unrun_observation(adapter, str(root / "sample.py"), identity, str(root),
                                          adapter._build_env(str(root)))
    assert unrun.statements == run.coverage.statements
    assert unrun.branches == run.coverage.branches
    assert unrun.covered == () and unrun.taken == ()


def test_a_failing_helper_step_names_its_outcome(tmp_path):
    (tmp_path / "broken.py").write_text("def f(:\n", encoding="utf-8")
    adapter = PythonAdapter(lb.ProjectContext(root=str(tmp_path), interpreter=lb.Interpreter(sys.executable)))
    with pytest.raises(_exclusions.ListingFailed) as failed:
        _exclusions.helper(adapter, "regions", str(tmp_path / "broken.py"),
                           adapter._build_env(str(tmp_path)), str(tmp_path))
    assert failed.value.outcome is lb.Outcome.INFRASTRUCTURE_FAILURE
    assert "SyntaxError" in failed.value.reason


def test_a_dead_mutation_that_renames_a_local_is_not_excluded(tmp_path):
    """A mutation after a return that keeps the code objects' names is on an
    unreachable line, and one that compiles to other local names is not
    excluded by any rule."""
    original = "def f(a):\n    return a\n    y = a * 2\n    return y\n"
    path = tmp_path / "f.py"
    path.write_text(original, encoding="utf-8")
    spec = {"regions": _exclusions_helper.regions(str(path)), "order": [rule for rule, _ in _RULES]}

    def rule(mutated):
        return _exclusions_helper.mutant_rule([3, 8], spec, _exclusions_helper.compiled(original, str(path), 0),
                                              _exclusions_helper.compiled(mutated, str(path), 0))

    assert rule(original.replace("a * 2", "a + 2")) == "on_unreachable_line"
    assert rule(original.replace("y = a * 2", "z = a * 2")) is None


DEAD = textwrap.dedent('''\
    import sys


    def after_jumps(x):
        if x > 0:
            return 1
            x = 2
        for i in range(3):
            if i == x:
                break
                x = 3
            if i < 0:
                continue
                x = 4
        if x == -5:
            raise ValueError("five")
            x = 5
        return 0


    def constants(x):
        if True:
            x += 1
        else:
            x -= 1
        if False:
            x = 0
        while 0:
            x = 0
        return x


    def loops(items):
        while True:
            if items:
                break
            items = [0]
        while True:
            return len(items)
        return -1


    def late(c):
        if c:
            return "early"
        return "late"


    def platform_name():
        if sys.platform == "win32":
            return "windows"
        return "other"


    def placeholder():
        """Override me."""
        raise NotImplementedError


    def zero(x):
        if 0:
            x = 1
        return x


    def same_line(x):
        return x + 1; y = 2


    from typing import TYPE_CHECKING

    if TYPE_CHECKING:
        import os


    if __name__ == "__main__":
        print(constants(1))
    ''')
REACHING = textwrap.dedent('''\
    import importlib
    import typing

    import pytest

    import dead
    from dead import after_jumps, constants, late, loops, same_line, zero


    def test_after_jumps():
        assert after_jumps(1) == 1
        assert after_jumps(0) == 0
        assert after_jumps(-1) == 0
        with pytest.raises(ValueError):
            after_jumps(-5)


    def test_constants_and_loops():
        assert constants(1) == 2
        assert loops([]) == 1 and loops([1, 2]) == 2


    def test_late():
        assert late(True) == "early" and late(False) == "late"


    def test_zero_and_same_line():
        assert zero(5) == 5 and same_line(1) == 2


    def test_type_checking(monkeypatch):
        monkeypatch.setattr(typing, "TYPE_CHECKING", True)
        importlib.reload(dead)
        assert dead.os.sep
    ''')
LIKELY = textwrap.dedent('''\
    import runpy
    import sys
    from pathlib import Path

    import pytest

    import dead


    def test_the_module_as_a_script():
        runpy.run_path(str(Path(dead.__file__)), run_name="__main__")


    def test_the_other_platform(monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux" if sys.platform == "win32" else "win32")
        assert dead.platform_name() in ("windows", "other")


    def test_the_placeholder():
        with pytest.raises(NotImplementedError):
            dead.placeholder()
    ''')


def _dead_project(tmp_path, tests):
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "dead.py").write_text(DEAD, encoding="utf-8")
    (root / "tests" / "test_dead.py").write_text(tests, encoding="utf-8")
    adapter = PythonAdapter(lb.ProjectContext(root=str(root), interpreter=lb.Interpreter(sys.executable)))
    run = adapter.run_suite(SuiteRunRequest(lb.Suite(str(root / "tests"), ("test_dead.py",)), 120,
                                            coverage_target="dead.py"))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    listed = adapter.tests.excluded_items(lb.ExcludedItemsRequest("dead.py"))
    assert listed.outcome is lb.Outcome.COMPLETED, listed.reason
    return run.coverage, listed


def test_no_proven_item_is_reached_by_a_suite_that_reaches_the_rest(tmp_path):
    """Tasks 6.1 and 6.2: a suite that reaches every reachable line reaches no
    line or branch after_jump or constant_branch excludes. An interpreter
    that compiles the dead code away lists none of it, so the controls are
    what lets the test fail there. They are covered and not excluded: the
    statement after a conditional return, the statement after a loop with
    its own break, and a line that holds a return and a later statement.
    An ``if TYPE_CHECKING:`` block that a test reaches by reloading the
    module is not excluded, and covered where coverage.py lists it: the
    coverage.py of Python 3.14 leaves such a block out of the statements by
    default."""
    coverage, listed = _dead_project(tmp_path, REACHING)
    result = coverage.excluding(listed)
    assert not [item for item in result.reached if item.certainty == "proven"]
    excluded_lines = {item.line for item in listed.lines}
    for control in (38, 46, 67):
        assert control in coverage.covered and control not in excluded_lines, control
    assert 73 not in excluded_lines and (73 in coverage.covered or 73 not in coverage.statements)
    assert 73 in coverage.traced_lines
    assert not [item for item in listed.branches if item.line == 72]


def test_a_suite_that_reaches_the_likely_items_finds_them_reached(tmp_path):
    """Task 7.1: the main guard run as a script, the other platform's branch
    with sys.platform set by the test, and a NotImplementedError body called
    directly are each reached, so each rejoins."""
    coverage, listed = _dead_project(tmp_path, LIKELY)
    reached = {item.rule for item in coverage.excluding(listed).reached}
    assert {"main_guard", "other_platform", "not_implemented"} <= reached
