"""A run with ``PytestOptions.leave_out_timing_plugins`` leaves pytest-cov's
and pytest-benchmark's measurement and pytest-xdist's workers out where the
project's pytest loads them, and keeps the project's options for them
valid. A coverage run and a mutation run leave out pytest-cov's tracer and
pytest-xdist's workers without the option. Real pytest runs, the project's
interpreter this one. Each run without the option shows the plugin at work."""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

import langadapter as lb
from langadapter.execution import LocalExecutor
from langadapter.mutation import Catalogue, MutationRequest
from langadapter.preparation import prepare_project
from langadapter.python import _runs
from langadapter.python.adapter import PythonAdapter
from langadapter.python.project import PytestOptions
from langadapter.runs import (
    BenchmarkRequest, PerTestEvidenceRequest, SuiteProfileRequest, SuiteRunRequest,
)

# pytest-xdist gives a worker's configuration its worker input. The
# environment variable would also reach a run started inside a worker.
IN_THE_MAIN_PROCESS = ("def test_in_the_main_process(request):\n"
                       "    assert not hasattr(request.config, 'workerinput')\n")


@pytest.fixture(autouse=True)
def stand_in_pytest_configuration():
    """pytest itself answers here, in place of the session's stand-in."""


def _project(tmp_path: Path, addopts: str, test: str) -> Path:
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "pytest.ini").write_text(
        f"[pytest]\naddopts = {addopts}\nfilterwarnings = error\n", encoding="utf-8")
    (root / "tests" / "test_one.py").write_text(test, encoding="utf-8")
    return root


def _adapter(root: Path):
    return lb.create("python", lb.ProjectContext(
        root=str(root), interpreter=lb.Interpreter(path=sys.executable)))


def _recording_adapter(root: Path, events: list):
    """An adapter that adds ``probe`` to ``events`` at each pytest start that
    asks for the project's configuration and plugins."""
    class Recording(LocalExecutor):
        def run(self, argv, **options):
            if any("pytest.main" in part for part in argv):
                events.append("probe")
            return super().run(argv, **options)

    return PythonAdapter(lb.ProjectContext(
        root=str(root), interpreter=lb.Interpreter(path=sys.executable)), executor=Recording())


def _suite(root: Path) -> lb.Suite:
    return lb.Suite(str(root), ("tests/test_one.py",))


def _run(root: Path, leave_out: bool):
    return _adapter(root).tests.run_suite(SuiteRunRequest(
        _suite(root), timeout_s=120.0,
        runner_options=PytestOptions(leave_out_timing_plugins=leave_out)))


def test_a_projects_coverage_option_traces_nothing_and_warns_nothing(tmp_path):
    """--no-cov follows the project's --cov, so pytest-cov starts no tracer,
    writes no data file and raises no CovDisabledWarning, which the strict
    warning filter would turn into an error."""
    pytest.importorskip("pytest_cov")
    root = _project(tmp_path, "--cov=calc", "from calc import total\n\n\n"
                    "def test_total():\n    assert total([1, 2]) == 3\n")
    (root / "calc.py").write_text("def total(v):\n    return sum(v)\n", encoding="utf-8")

    measured = _run(root, leave_out=False)
    assert measured.outcome is lb.Outcome.COMPLETED, measured.reason
    assert (root / ".coverage").is_file()
    (root / ".coverage").unlink()

    run = _run(root, leave_out=True)
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert not (root / ".coverage").exists()
    assert "CovDisabledWarning" not in run.output


def test_a_projects_workers_are_left_out(tmp_path):
    """-n 0 follows the project's -n 2, so the tests run in the main
    process."""
    pytest.importorskip("xdist")
    root = _project(tmp_path, "-n 2 --dist loadfile", IN_THE_MAIN_PROCESS)

    assert _run(root, leave_out=False).outcome is lb.Outcome.TEST_FAILURES
    run = _run(root, leave_out=True)
    assert run.outcome is lb.Outcome.COMPLETED, run.reason


def test_a_projects_benchmarks_run_once_and_save_nothing(tmp_path):
    """--benchmark-disable keeps the benchmark test and its verdict, runs
    the function once and saves no run, without a warning the strict filter
    would turn into an error."""
    pytest.importorskip("pytest_benchmark")
    root = _project(tmp_path, "--benchmark-autosave --benchmark-json=benchmark.json",
                    "def test_sum(benchmark):\n    assert benchmark(sum, [1, 2]) == 3\n")

    measured = _run(root, leave_out=False)
    assert measured.outcome is lb.Outcome.COMPLETED, measured.reason
    assert (root / "benchmark.json").stat().st_size > 0
    assert list((root / ".benchmarks").rglob("*.json"))
    (root / "benchmark.json").unlink()
    shutil.rmtree(root / ".benchmarks")

    run = _run(root, leave_out=True)
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.counts.passed == 1
    # No data goes into the --benchmark-json file. pytest-benchmark 5.1
    # creates it empty when it reads its options (argparse.FileType), 5.3
    # opens it only to save, so it is absent.
    json_file = root / "benchmark.json"
    assert not json_file.exists() or json_file.read_bytes() == b""
    assert not list((root / ".benchmarks").rglob("*.json"))


def test_benchmark_only_refuses_the_option(tmp_path):
    """pytest-benchmark refuses --benchmark-disable beside a project's
    --benchmark-only, and the run says so."""
    pytest.importorskip("pytest_benchmark")
    root = _project(tmp_path, "--benchmark-only",
                    "def test_sum(benchmark):\n    assert benchmark(sum, [1]) == 1\n")

    run = _run(root, leave_out=True)
    assert run.outcome is lb.Outcome.INFRASTRUCTURE_FAILURE
    assert "--benchmark-only and --benchmark-disable" in run.reason_text(None)


def test_a_profiled_run_gets_the_flags(tmp_path):
    """profile_suite passes its runner options to its run."""
    pytest.importorskip("xdist")
    root = _project(tmp_path, "-n 2", IN_THE_MAIN_PROCESS)

    def profile(leave_out):
        return _adapter(root).tests.profile_suite(SuiteProfileRequest(
            _suite(root), 120.0, runner_options=PytestOptions(leave_out_timing_plugins=leave_out)))

    assert profile(False).outcome is not lb.Outcome.COMPLETED
    profiled = profile(True)
    assert profiled.outcome is lb.Outcome.COMPLETED, profiled.reason


#: A target of four statements, one of them run by no test.
CALC = "def total(v):\n    if not v:\n        return 0\n    return sum(v)\n"
CALC_TEST = "from calc import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"


def _calc_project(tmp_path: Path, addopts: str, test: str = CALC_TEST) -> Path:
    root = _project(tmp_path, addopts, test)
    (root / "calc.py").write_text(CALC, encoding="utf-8")
    return root


@pytest.mark.parametrize(("plugin", "addopts"), [
    ("pytest_cov", "--cov=calc"), ("pytest_cov", "--cov=calc --cov-fail-under=100"),
    ("xdist", "-n 2")])
def test_a_staged_coverage_run_traces_the_target_itself(tmp_path, plugin, addopts):
    """A coverage run of a staged suite with the options of a test run
    measures the target, whichever plugin the project's options start."""
    pytest.importorskip(plugin)
    root = _calc_project(tmp_path, addopts)
    context = lb.ProjectContext(root=str(root), interpreter=lb.Interpreter(path=sys.executable))
    with prepare_project(context).use() as copy:
        staged = Path(copy.root) / "staged"
        staged.mkdir()
        (staged / "test_calc.py").write_text(CALC_TEST, encoding="utf-8")
        adapter = lb.create("python", copy)
        run = adapter.tests.run_suite(SuiteRunRequest(
            lb.Suite(str(staged), ("test_calc.py",)), 120.0, coverage_target="calc.py",
            **adapter.request_options("run", target="calc.py")))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.coverage.line_percent == 75.0
    assert run.coverage.missing() == (3,)


@pytest.mark.parametrize(("plugin", "addopts"), [
    ("pytest_cov", "-p pytest_cov.plugin --cov=calc"), ("xdist", "-p xdist.plugin -n 2")])
def test_a_plugin_named_by_its_module_is_left_out(tmp_path, monkeypatch, plugin, addopts):
    """pytest registers such a plugin under the module's name."""
    pytest.importorskip(plugin)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    root = _calc_project(tmp_path, addopts)
    run = _adapter(root).tests.run_suite(SuiteRunRequest(
        _suite(root), 120.0, coverage_target="calc.py"))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.coverage.line_percent == 75.0


@pytest.mark.parametrize("name", ["cov", "pytest_cov"])
def test_a_coverage_run_whose_request_turns_pytest_cov_off_gets_no_flag(tmp_path, name):
    """pytest's -p no:cov turns pytest_cov off, and --no-cov with it."""
    pytest.importorskip("pytest_cov")
    root = _calc_project(tmp_path, "-ra")
    run = _adapter(root).tests.run_suite(SuiteRunRequest(
        _suite(root), 120.0, coverage_target="calc.py",
        runner_options=PytestOptions(disabled_plugins=(name,))))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.coverage.line_percent == 75.0


@pytest.mark.parametrize(("plugin", "addopts"), [("pytest_cov", "--cov=calc"), ("xdist", "-n 2")])
def test_per_test_evidence_traces_the_target_itself(tmp_path, plugin, addopts):
    pytest.importorskip(plugin)
    root = _calc_project(tmp_path, addopts)
    evidence = _adapter(root).tests.per_test_evidence(PerTestEvidenceRequest(
        _suite(root), "calc.py", 120.0))
    assert evidence.outcome is lb.Outcome.COMPLETED, evidence.reason
    assert [len(test.items) > 0 for test in evidence.tests] == [True]


def test_an_isolated_coverage_run_reads_none_of_the_projects_configuration(tmp_path):
    """The plugins of an isolated run are asked without the project's
    configuration, which need not work with the project's pytest. The
    environment's options start the workers here."""
    pytest.importorskip("xdist")
    root = _calc_project(tmp_path, "-ra\nminversion = 99")
    adapter = lb.create("python", lb.ProjectContext(
        root=str(root), interpreter=lb.Interpreter(path=sys.executable),
        environment={"PYTEST_ADDOPTS": "-n 2"},
        test_framework=lb.TestFrameworkConfig(source="isolated")))
    run = adapter.tests.run_suite(SuiteRunRequest(_suite(root), 120.0, coverage_target="calc.py"))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.coverage.line_percent == 75.0


@pytest.mark.mutation_tool
@pytest.mark.parametrize(("plugin", "addopts"), [
    ("pytest_cov", "--cov=calc --cov-fail-under=100"), ("xdist", "-n 2")])
def test_a_mutation_run_starts_neither_tracer_nor_workers(tmp_path, plugin, addopts):
    """A coverage threshold the suite misses refuses no mutation run, and the
    tests of each mutant run in its own pytest process."""
    pytest.importorskip(plugin)
    pytest.importorskip("cosmic_ray")
    root = _calc_project(tmp_path, addopts, CALC_TEST + "\n\n" + IN_THE_MAIN_PROCESS)
    with _adapter(root).mutations.open_session("cosmic_ray") as session:
        run = session.run(MutationRequest("calc.py", _suite(root), catalogue=Catalogue(
            operators=("core/AddNot", "core/NumberReplacer"))))
    assert run.outcome is lb.Outcome.COMPLETED and run.complete, run.reason
    killers = [killer for mutant in run.mutants for killer in mutant.killers]
    assert killers and set(killers) == {"tests/test_one.py::test_total"}
    assert [mutant.key.line for mutant in run.survivors()] == [3, 3]


def _argument_reader(root: Path, scratch: Path):
    """The pytest arguments of a run of the project's suite."""
    scratch.mkdir()

    def arguments(leave_out=False, disabled=(), target=None):
        return _runs._SuiteRunner(_adapter(root), SuiteRunRequest(
            _suite(root), 60.0, coverage_target=target, runner_options=PytestOptions(
                disabled_plugins=disabled, leave_out_timing_plugins=leave_out))
        )._pytest_args(scratch)
    return arguments


def test_the_arguments_hold_only_the_flags_of_loaded_plugins(tmp_path):
    """The flags follow the run's own arguments, with the option for every
    timing plugin, without it in a coverage run for pytest-cov and
    pytest-xdist."""
    arguments = _argument_reader(_calc_project(tmp_path, "-ra"), tmp_path / "scratch")
    loaded = {name: flags for name, flags in (
        ("pytest_cov", ["--no-cov"]), ("xdist", ["-n", "0"]),
        ("pytest_benchmark", ["--benchmark-disable"]))
        if importlib.util.find_spec(name)}
    plain = arguments()
    assert not set(plain) & {"--no-cov", "-n", "--benchmark-disable"}
    assert arguments(leave_out=True) == plain + [flag for flags in loaded.values() for flag in flags]
    loaded.pop("pytest_benchmark", None)
    assert arguments(target="calc.py") == plain + [flag for flags in loaded.values() for flag in flags]
    assert "-n" not in arguments(target="calc.py", disabled=("xdist",))


@pytest.mark.parametrize(("addopts", "variable"), [
    ("-p no:cov -p no:xdist -p no:benchmark", None), ("-ra", "PYTEST_DISABLE_PLUGIN_AUTOLOAD")])
def test_without_the_plugins_every_argument_stays(tmp_path, monkeypatch, addopts, variable):
    """Where the project's pytest loads none of the plugins, its options or
    its environment having turned them off, no run gets a flag pytest would
    refuse: a coverage run's and a mutation run's arguments are a plain
    run's."""
    if variable:
        monkeypatch.setenv(variable, "1")
    root = _calc_project(tmp_path, addopts)
    arguments = _argument_reader(root, tmp_path / "scratch")
    assert arguments(target="calc.py") == arguments(leave_out=True) == arguments()
    assert _adapter(root)._measured_run_flags(str(root), ()) == []
    run = _adapter(root).tests.run_suite(SuiteRunRequest(
        _suite(root), 120.0, coverage_target="calc.py"))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert run.coverage.line_percent == 75.0


def test_one_pytest_start_answers_for_the_configuration_and_the_plugins(tmp_path):
    """A coverage run starts pytest once before its own, as a plain run
    does, and later runs of the adapter in the same directory not at all."""
    events = []
    root = _calc_project(tmp_path, "-ra")
    adapter = _recording_adapter(root, events)
    for _ in range(2):
        run = adapter.tests.run_suite(SuiteRunRequest(_suite(root), 120.0, coverage_target="calc.py"))
        assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert events == ["probe"]


def test_the_probe_ends_before_a_timed_command_is_built(tmp_path, monkeypatch):
    """A run and a benchmark take their start time right after building
    the command, and pytest's start for the configuration and the plugins
    runs before that, so their wall time leaves it out."""
    root = _project(tmp_path, "-ra", "def test_one():\n    pass\n")
    events = []
    command = _runs.pytest_command

    monkeypatch.setattr(_runs, "pytest_command",
                        lambda *args: events.append("command") or command(*args))
    options = PytestOptions(leave_out_timing_plugins=True)

    run = _recording_adapter(root, events).tests.run_suite(SuiteRunRequest(
        _suite(root), 120.0, runner_options=options))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    assert events == ["probe", "command"]
    events.clear()
    timed = _recording_adapter(root, events).tests.benchmark(BenchmarkRequest(
        _suite(root), runs=2, timeout_s=120.0, warmup_runs=0, runner_options=options))
    assert timed.outcome is lb.Outcome.COMPLETED, timed.reason
    assert events[0] == "probe" and events.count("probe") == 1 and "command" in events
