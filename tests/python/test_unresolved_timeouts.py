"""A Python run whose stopped command may still run: the collection, the
suite run, the per-test evidence run and a benchmark repetition re-raise the
timeout that carries the unresolved command, as Java's benchmark does,
instead of returning a plain ``timed_out``. A timeout whose command was
disposed stays the run's outcome."""
import subprocess
import sys
from types import SimpleNamespace

import pytest

import langadapter as lb
from langadapter import placement
from langadapter.execution import LocalExecutor
from langadapter.mutation import Catalogue
from langadapter.outcomes import Outcome
from langadapter.python.adapter import PythonAdapter
from langadapter.runs import (
    BenchmarkRequest, CollectionRequest, PerTestEvidenceRequest, SuiteRunRequest,
)

TARGET = "def sign(x):\n    return 1 if x > 0 else -1\n"
TESTS = "from sign import sign\n\n\ndef test_sign():\n    assert sign(2) == 1\n"


def _project(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "sign.py").write_text(TARGET, encoding="utf-8")
    (root / "tests" / "test_sign.py").write_text(TESTS, encoding="utf-8")
    adapter = PythonAdapter(lb.ProjectContext(
        root=str(root), interpreter=lb.Interpreter(path=sys.executable)))
    return adapter, lb.Suite(str(root / "tests"), ("test_sign.py",))


def _timeout(disposed):
    """A timeout carrying its command, which may still run unless disposed."""
    error = subprocess.TimeoutExpired(["pytest"], 60)
    error._langadapter_command = SimpleNamespace(_langadapter_command_disposed=disposed)
    return error


def _runs_the_tests(argv):
    return any(str(arg).endswith("test_sign.py") for arg in argv)


#: Each operation, the command of it that times out, and its call.
OPERATIONS = {
    "collection": (
        lambda argv, options: "--collect-only" in argv,
        lambda adapter, suite: adapter.tests.collect_suite(
            CollectionRequest(suite=suite, timeout_s=60))),
    "suite run": (
        lambda argv, options: _runs_the_tests(argv) and "--collect-only" not in argv,
        lambda adapter, suite: adapter.tests.run_suite(
            SuiteRunRequest(suite=suite, timeout_s=60))),
    "per-test evidence": (
        lambda argv, options: _runs_the_tests(argv) and "--collect-only" not in argv,
        lambda adapter, suite: adapter.tests.per_test_evidence(PerTestEvidenceRequest(
            suite=suite, target="sign.py", timeout_s=60, warmup=False))),
}


def _time_out(monkeypatch, times_out, error):
    real_run = LocalExecutor.run

    def run(executor, argv, **options):
        if times_out([str(arg) for arg in argv], options):
            raise error
        return real_run(executor, argv, **options)

    monkeypatch.setattr(LocalExecutor, "run", run)


@pytest.mark.parametrize("name", OPERATIONS)
def test_a_timeout_whose_command_may_still_run_is_raised(tmp_path, monkeypatch, name):
    times_out, call = OPERATIONS[name]
    adapter, suite = _project(tmp_path)
    error = _timeout(disposed=False)
    _time_out(monkeypatch, times_out, error)
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        call(adapter, suite)
    assert caught.value is error


@pytest.mark.parametrize("name", OPERATIONS)
def test_a_timeout_whose_command_ended_is_the_outcome(tmp_path, monkeypatch, name):
    times_out, call = OPERATIONS[name]
    adapter, suite = _project(tmp_path)
    _time_out(monkeypatch, times_out, _timeout(disposed=True))
    assert call(adapter, suite).outcome is Outcome.TIMED_OUT


@pytest.mark.parametrize("disposed", [False, True])
def test_a_benchmark_repetition_raises_only_a_timeout_whose_command_may_run(
        tmp_path, monkeypatch, disposed):
    adapter, suite = _project(tmp_path)
    error = _timeout(disposed=disposed)

    def run_timed(command, **options):
        raise error

    monkeypatch.setattr(placement, "run_timed", run_timed)
    request = BenchmarkRequest(suite=suite, runs=1, warmup_runs=0, timeout_s=60)
    if disposed:
        assert adapter.tests.benchmark(request).outcome is Outcome.TIMED_OUT
    else:
        with pytest.raises(subprocess.TimeoutExpired) as caught:
            adapter.tests.benchmark(request)
        assert caught.value is error


#: Each source operation that runs a command, the command of it that times
#: out, and its call: the target validation and the load check.
SOURCE_OPERATIONS = {
    "validate_source": (
        lambda argv, options: "input" in options,
        lambda adapter: adapter.sources.validate_source(TESTS)),
    "prune_collection_breakers": (
        lambda argv, options: "--collect-only" in argv,
        lambda adapter: adapter.sources.prune_collection_breakers(TESTS, timeout_s=60)),
}


@pytest.mark.parametrize("name", SOURCE_OPERATIONS)
def test_a_source_operation_raises_a_timeout_whose_command_may_still_run(
        tmp_path, monkeypatch, name):
    times_out, call = SOURCE_OPERATIONS[name]
    adapter, _suite = _project(tmp_path)
    error = _timeout(disposed=False)
    _time_out(monkeypatch, times_out, error)
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        call(adapter)
    assert caught.value is error


@pytest.mark.parametrize("name", SOURCE_OPERATIONS)
def test_a_source_operation_answers_a_timeout_whose_command_ended(tmp_path, monkeypatch, name):
    times_out, call = SOURCE_OPERATIONS[name]
    adapter, _suite = _project(tmp_path)
    _time_out(monkeypatch, times_out, _timeout(disposed=True))
    call(adapter)


#: Each step of the excluded-items listing that runs a command: the
#: listing's helper, coverage.py's report, Cosmic Ray's catalogue and the
#: run's optimization level.
LISTING_STEPS = {
    "helper": lambda argv, options: "-I" in argv and "regions" in argv,
    "coverage report": lambda argv, options: any(arg.endswith("coverage.json") for arg in argv),
    "catalogue": lambda argv, options: "init" in argv,
    "optimization level": lambda argv, options: any("sys.flags.optimize" in arg
                                                    for arg in argv),
}


@pytest.mark.parametrize("step", LISTING_STEPS)
def test_the_excluded_items_listing_raises_a_timeout_whose_command_may_still_run(
        tmp_path, monkeypatch, step):
    adapter, _suite = _project(tmp_path)
    error = _timeout(disposed=False)
    _time_out(monkeypatch, LISTING_STEPS[step], error)
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        adapter.tests.excluded_items(lb.ExcludedItemsRequest(
            "sign.py", engine="cosmic_ray", catalogues=(Catalogue(),)))
    assert caught.value is error


@pytest.mark.parametrize("disposed", [False, True])
def test_the_checks_collection_raises_only_a_timeout_whose_command_may_run(
        monkeypatch, disposed):
    """The tool check's collection, which gave up a timed-out collection
    silently, raises one whose command may still run, and still reports
    one whose command ended as a check that ran out of time."""
    from langadapter.python import _runs, _setup

    error = _timeout(disposed=disposed)

    def collection(adapter, selected, timeout_s):
        raise error

    monkeypatch.setattr(_runs, "verification_collection", collection)
    request = SimpleNamespace(source_files=("sign.py",), remaining_timeout=lambda *a, **k: 60.0)
    if disposed:
        items = _setup._collection_items(None, request)
        assert items[0].reason == "the check ran out of time before it collected the tests"
    else:
        with pytest.raises(subprocess.TimeoutExpired) as caught:
            _setup._collection_items(None, request)
        assert caught.value is error
