"""A C run whose stopped command may still run: each handler of a timeout
re-raises the error that carries the unresolved command, as Java's and
Python's handlers do, instead of returning its own outcome. An error whose
command was disposed of stays the handler's outcome."""
from __future__ import annotations

import json
import subprocess
import time
from types import SimpleNamespace

import pytest

import langadapter as la
from langadapter.c import _build, _ctest, _exclusions, _programs, _timing, _utest
from langadapter.c.adapter import CAdapter
from langadapter.runs import BenchmarkRequest

TIMED_OUT = la.Outcome.TIMED_OUT


def _error(kind, *, disposed):
    """A failed run's error carrying its command, which may still run unless
    disposed of."""
    error = subprocess.TimeoutExpired(["test"], 60) if kind is subprocess.TimeoutExpired \
        else OSError("the command's output could not be read")
    error._langadapter_command = SimpleNamespace(_langadapter_command_disposed=disposed)
    return error


def _raising(error):
    def run(argv, **options):
        raise error
    return run


def _flags_build(tmp_path, run):
    """A flags build whose c_link names one further source, compiled first."""
    (tmp_path / "src").mkdir()
    for name in ("calc.c", "other.c"):
        (tmp_path / "src" / name).write_text("int f(void) { return 0; }\n", encoding="utf-8")
    return _build.record_build(_build.BuildRequest(
        root=tmp_path, target="src/calc.c", compiler="gcc", scratch_dir=tmp_path, run=run,
        kind="flags", env={}, link="src/other.c"))


def _ctest_test(tmp_path, run):
    spec = {"reason": "", "program": "t", "arguments": [], "environment": [], "timeout": None,
            "cwd": str(tmp_path), "pass": [], "fail": [], "skip": [], "skip_code": None}
    (tmp_path / _ctest.SPECS).write_text(json.dumps({"t": spec}), encoding="utf-8")
    return _ctest.run_one(tmp_path, "t", run, cwd=str(tmp_path), env={}, timeout_s=60)


def _measured(tmp_path, run):
    """A benchmark of one test program."""
    request = BenchmarkRequest(suite=la.Suite(str(tmp_path), ("test_calc.c",)), runs=1,
                               warmup_runs=0, timeout_s=60, serialize=False)
    steps = _timing.program_steps({"test_calc.c": tmp_path / "program"}, str(tmp_path),
                                  own_programs=False)
    return _timing.measure(request, steps, run, cwd=str(tmp_path), identity=None)


def _steps_only(run):
    """``run`` for a repetition's steps, the processors' read failing alone."""
    def only(argv, **options):
        if "grep" in argv:
            raise subprocess.CalledProcessError(1, argv)
        return run(argv, **options)
    return only


def _adapter(tmp_path, **replaced):
    adapter = CAdapter(la.ProjectContext(root=str(tmp_path),
                                         interpreter=la.Interpreter(path="gcc")))
    for name, value in replaced.items():
        setattr(adapter, name, value)
    return adapter


def _merging(run):
    """The counts' merge, which runs gcov through ``run``."""
    def merged(build, target_object, counters, counts_dir):
        return run(["gcov"])
    return merged


#: Each handler: the error it catches, its call with the command runner
#: ``run``, and whether a value is its outcome for an ended command.
HANDLERS = {
    "build step": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _build._step(run, ["make"], str(tmp_path), {}, 60, "the build"),
        lambda problem: problem.outcome is TIMED_OUT),
    "c_link source": (
        subprocess.TimeoutExpired, _flags_build, lambda problem: problem.outcome is TIMED_OUT),
    "main symbol": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _build._object_has_main(tmp_path / "test.o", run),
        lambda defined: defined is False),
    "ctest listing": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _ctest.list_suite(SimpleNamespace(scratch_dir=tmp_path),
                                                tmp_path / "tests", run, 60),
        lambda listed: listed[0] is TIMED_OUT),
    "ctest test": (
        subprocess.TimeoutExpired, _ctest_test, lambda one: one.outcome == "timed_out"),
    "binutils": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _exclusions._binutils(
            SimpleNamespace(_run=run, _tool_environment=dict), ["nm", "target.o"], tmp_path),
        lambda failed: failed.outcome is TIMED_OUT),
    "own program": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _programs.run_one(tmp_path / "program", "main", run,
                                                cwd=str(tmp_path), env={}, timeout_s=60),
        lambda one: one.outcome == "timed_out"),
    "utest test": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _utest.run_one(tmp_path / "program", "calc.adds", run,
                                             cwd=str(tmp_path), env={}, timeout_s=60),
        lambda one: one.outcome == "timed_out"),
    "utest program": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _utest.run_program(tmp_path / "program", run, cwd=str(tmp_path),
                                                 env={}, timeout_s=60),
        lambda ran: ran.timed_out is True),
    "benchmark processors": (
        subprocess.TimeoutExpired, _measured,
        lambda benchmark: benchmark.outcome is TIMED_OUT),
    "benchmark step": (
        subprocess.TimeoutExpired, lambda tmp_path, run: _measured(tmp_path, _steps_only(run)),
        lambda benchmark: benchmark.outcome is TIMED_OUT),
    "benchmark step failure": (
        OSError, lambda tmp_path, run: _measured(tmp_path, _steps_only(run)),
        lambda benchmark: benchmark.outcome is la.Outcome.INFRASTRUCTURE_FAILURE),
    "refused counts' search": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _adapter(tmp_path, _merged_counts=_merging(run))._search_read(
            SimpleNamespace(build=None, target_object=None), time.monotonic() + 60,
            tmp_path / "counters", tmp_path / "counts"),
        lambda read: read is None),
    "compile": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _adapter(tmp_path, _run=run)._compile(
            ["gcc", "-c", "test.c"], str(tmp_path), time.monotonic() + 60),
        lambda done: done is None),
    "test listing": (
        subprocess.TimeoutExpired,
        lambda tmp_path, run: _adapter(tmp_path, _run_test=run)._listed(
            tmp_path / "program", {}, str(tmp_path), 60),
        lambda listed: listed[0] == () and listed[1].outcome == "timed_out"),
}


@pytest.mark.parametrize("name", HANDLERS)
def test_an_error_whose_command_may_still_run_is_raised(tmp_path, name):
    kind, call, _ = HANDLERS[name]
    error = _error(kind, disposed=False)
    with pytest.raises(kind) as caught:
        call(tmp_path, _raising(error))
    assert caught.value is error


@pytest.mark.parametrize("name", HANDLERS)
def test_an_error_whose_command_ended_is_the_outcome(tmp_path, name):
    kind, call, ended = HANDLERS[name]
    assert ended(call(tmp_path, _raising(_error(kind, disposed=True))))
