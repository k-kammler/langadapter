"""Python's excluded mutants against real Cosmic Ray measurements: the keys
the listing gives are the measurement's, and no mutant a proven rule
excludes is killed by a suite that kills every other mutant."""
import subprocess
import sys

import pytest

import langadapter as lb
from langadapter.mutation import Catalogue, MutationRequest
from langadapter.python import _cosmic_ray as engine_module
from langadapter.python import _exclusions as listing
from langadapter.python.adapter import PythonAdapter

TARGET = (
    "def add(a, b):\n"
    "    return a + b\n"
    "    y = a * 2\n"
    "    return y\n"
    "\n"
    "\n"
    "def check(x):\n"
    "    assert x > 0\n"
    "    return x\n"
    "\n"
    "\n"
    "def flag(x):\n"
    "    if False:\n"
    "        x = x - 1\n"
    "    return x\n"
    "\n"
    "\n"
    "def same(x):\n"
    "    return x + 1; y = 2\n"
    "\n"
    "\n"
    "if __name__ == \"__main__\":\n"
    "    print(add(1, 2))\n"
)
STRONG = (
    "import pytest\n\n"
    "from calc import add, check, flag, same\n\n\n"
    "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 4) == 3\n\n\n"
    "def test_flag_and_same():\n    assert flag(3) == 3\n    assert same(3) == 4\n\n\n"
    "def test_check():\n    assert check(3) == 3\n\n\n"
    "def test_check_refuses():\n    with pytest.raises(AssertionError):\n        check(0)\n"
)
OPTIMIZED = (
    "from calc import add, check, same\n\n\n"
    "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 4) == 3\n\n\n"
    "def test_same():\n    assert same(3) == 4\n\n\n"
    "def test_check():\n    assert check(3) == 3\n"
)
RESTRICTED = Catalogue(operators=("core/ReplaceBinaryOperator_Add_Sub",
                                  "core/ReplaceBinaryOperator_Mul_Add",
                                  "core/ReplaceComparisonOperator_Gt_Lt"))


def _cosmic_ray_runs() -> bool:
    executable = engine_module._project_bin("cosmic-ray", sys.executable)
    try:
        return subprocess.run([executable, "--help"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = [pytest.mark.mutation_tool,
              pytest.mark.skipif(not _cosmic_ray_runs(), reason="needs cosmic-ray beside the interpreter")]


def _project(tmp_path, tests, flags=()):
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text(TARGET, encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(tests, encoding="utf-8")
    adapter = PythonAdapter(lb.ProjectContext(root=str(root), interpreter=lb.Interpreter(sys.executable),
                                              interpreter_flags=flags))
    return adapter, lb.Suite(str(root / "tests"), ("test_calc.py",))


def _listed(adapter, *catalogues):
    found = adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py", "cosmic_ray", catalogues))
    assert found.outcome is lb.Outcome.COMPLETED, found.reason
    return found


def _measured(adapter, suite, catalogue):
    with adapter.mutations.open_session("cosmic_ray") as session:
        run = session.run(MutationRequest("calc.py", suite, catalogue=catalogue))
    assert run.outcome is lb.Outcome.COMPLETED and run.complete, run.reason
    return {mutant.mutant_id: mutant for mutant in run.mutants}


@pytest.mark.parametrize("catalogue", [Catalogue(), RESTRICTED], ids=["full", "restricted"])
def test_listed_mutants_carry_the_measurement_s_keys_and_survive(tmp_path, catalogue):
    """Tasks 3.4 and 6.3: each listed mutant is a measured row with the same
    key and mutant_id, and a suite that reaches every live line kills no
    mutant on an unreachable line. The controls are killed and not listed:
    the mutants of ``a + b``, of the return on a line it shares with a later
    statement, and of the ``if False:`` test line."""
    adapter, suite = _project(tmp_path, STRONG)
    listed = _listed(adapter, catalogue).mutants[catalogue]
    measured = _measured(adapter, suite, catalogue)
    assert listed and {item.rule for item in listed} <= {"on_unreachable_line", "main_guard"}
    for item in listed:
        assert item.mutant_id in measured, item
        assert measured[item.mutant_id].key == item.key
    for item in listed:
        if item.rule == "on_unreachable_line":
            assert measured[item.mutant_id].status == "survived", item
    listed_ids = {item.mutant_id for item in listed}
    controls = [m for m in measured.values()
                if m.key.line in (2, 13) or (m.key.line == 19 and m.key.column < 18)]
    assert {m.key.line for m in controls} == ({2, 13, 19} if catalogue == Catalogue() else {2, 19})
    assert all(m.status == "killed" and m.mutant_id not in listed_ids for m in controls)


def test_assert_mutants_compile_away_under_optimization(tmp_path):
    """Task 6.4: under -O the mutants of an assert's condition compile to the
    original and survive a suite that kills every other mutant of the
    fixture. The control: without -O none is excluded, and a test that
    expects the assertion kills them."""
    adapter, suite = _project(tmp_path, OPTIMIZED, flags=("-O",))
    listed = _listed(adapter, RESTRICTED).mutants[RESTRICTED]
    equivalent = [item for item in listed if item.rule == "compiler_equivalent"]
    assert equivalent and all(item.key.line == 8 for item in equivalent)
    measured = _measured(adapter, suite, RESTRICTED)
    for item in equivalent:
        assert measured[item.mutant_id].status == "survived", item
    listed_ids = {item.mutant_id for item in listed}
    assert all(m.status == "killed" for m in measured.values() if m.mutant_id not in listed_ids)
    plain, plain_suite = _project(tmp_path / "plain", STRONG)
    assert not [item for item in _listed(plain, RESTRICTED).mutants[RESTRICTED]
                if item.rule == "compiler_equivalent"]
    killed = _measured(plain, plain_suite, RESTRICTED)
    assert all(killed[item.mutant_id].status == "killed" for item in equivalent)


def test_a_failing_init_gives_its_exit_and_unknown_items(tmp_path, monkeypatch):
    """The scenario "Cosmic Ray's init fails": the listing gives
    infrastructure_failure with the exit in its reason and no items."""
    adapter, _suite = _project(tmp_path, STRONG)
    monkeypatch.setattr(listing, "init_command",
                        lambda *args: [*engine_module.init_command(*args), "--no-such-option"])
    found = adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py", "cosmic_ray", (Catalogue(),)))
    assert found.outcome is lb.Outcome.INFRASTRUCTURE_FAILURE
    assert "cosmic-ray init exited 2" in found.reason
    assert found.lines is None and found.branches is None and found.mutants is None
