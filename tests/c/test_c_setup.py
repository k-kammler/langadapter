"""The C adapter's setup check, and its refusal on a system other than Linux
and macOS in every report: operations, the capability probe, the setup
checks and `langadapter check c`."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

import langadapter as la
from langadapter.capabilities import Availability
from langadapter.runs import SuiteRunRequest

from conftest import needs_gcc

#: The refusal on Windows names WSL, on another system only Linux and macOS.
OTHER = "the C adapter runs on Linux and macOS in this version"
WINDOWS = OTHER + ", on Windows in WSL"


@pytest.fixture
def elsewhere(monkeypatch):
    """The refusal this system gives: on Windows itself its own, else as on
    FreeBSD, through the adapter's function of the system."""
    from langadapter.c import _toolchain

    if sys.platform == "win32":
        return WINDOWS
    monkeypatch.setattr(_toolchain, "system", lambda: "freebsd")
    return OTHER


def _project(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "calc.c").write_text("int one(void) { return 1; }\n", encoding="ascii")
    (tmp_path / "test_calc.c").write_text(
        '#include "utest.h"\nint one(void);\nUTEST(one, is_one) { ASSERT_EQ(1, one()); }\n'
        "UTEST_MAIN()\n", encoding="ascii")
    return tmp_path


def test_off_linux_every_run_and_probe_names_the_system_first(tmp_path, elsewhere):
    """Without a compiler off Linux, a run, the capability probe and each
    operation that runs a tool name the system first, not the missing
    runtime."""
    root = _project(tmp_path)
    adapter = la.create("c", la.ProjectContext(str(root)))
    run = adapter.tests.run_suite(SuiteRunRequest(la.Suite(str(root), ("test_calc.c",)),
                                                  timeout_s=60))
    assert (run.outcome, run.reason) == (la.Outcome.MISSING_SETUP, elsewhere)
    probe = adapter.probe_capabilities()
    assert (probe.outcome, probe.reason) == (la.Outcome.MISSING_SETUP, elsewhere)
    backed = [o for o in adapter.operation_capabilities() if o.supported and o.execution_backed]
    assert backed and {o.reason for o in backed} == {elsewhere}


@pytest.mark.parametrize("compiler, reason", [
    ("", "no C compiler was found (set c_compiler or CC, or put gcc on PATH)"),
    (sys.executable, "no project runtime is available"),
])
def test_on_linux_a_context_without_a_compiler_names_the_one_in_reach(
        tmp_path, monkeypatch, compiler, reason):
    """On Linux a context that names no compiler gives, in a run, the
    capability probe and each operation that runs a tool, the reason of the
    setup check when no compiler is in reach, and the missing runtime when
    the context only leaves out the one in reach."""
    from langadapter.c import _toolchain

    monkeypatch.setattr(_toolchain, "system", lambda: "linux")
    root = _project(tmp_path / "project")
    empty = tmp_path / "empty"
    empty.mkdir()
    adapter = la.create("c", la.ProjectContext(
        str(root), environment=la.Environment({"PATH": str(empty), "CC": compiler})))
    run = adapter.tests.run_suite(SuiteRunRequest(la.Suite(str(root), ("test_calc.c",)),
                                                  timeout_s=60))
    assert (run.outcome, run.reason) == (la.Outcome.MISSING_SETUP, reason)
    probe = adapter.probe_capabilities()
    assert (probe.outcome, probe.reason) == (la.Outcome.MISSING_SETUP, reason)
    backed = [o for o in adapter.operation_capabilities() if o.supported and o.execution_backed]
    assert backed and {o.reason for o in backed} == {reason}


def test_off_linux_the_setup_checks_name_the_system(tmp_path, elsewhere):
    """Off Linux the inspection and the tool check read missing setup with the
    system's refusal on the runtime item, whose next step names Linux, and
    WSL on Windows."""
    root = _project(tmp_path)
    request = la.ProjectSetupRequest(la.ProjectContext(str(root)), ("calc.c",),
                                     ("tests.run_suite",))
    for check in (la.inspect_project, la.verify_project):
        report = check("c", request)
        assert (report.outcome, report.reason) == (la.Outcome.MISSING_SETUP, elsewhere)
        [item] = report.items
        assert (item.key, item.readiness, item.reason) == (
            "runtime", Availability.MISSING_SETUP, elsewhere)
        assert item.action.startswith("run it on Linux or macOS")
        assert ("WSL" in item.action) is (sys.platform == "win32")
        run_suite = next(o for o in report.operations if o.name == "tests.run_suite")
        assert (run_suite.readiness, run_suite.reason) == (Availability.MISSING_SETUP, elsewhere)


def test_check_c_names_the_system_off_linux(tmp_path, elsewhere, capsys, monkeypatch):
    """`langadapter check c` off Linux says first that the adapter does not
    run on this system, reads no consumer as ready and ends with status 1."""
    from langadapter.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["check", "c"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == ["Language: c", f"This system: {elsewhere}."]
    assert not [line for line in lines if "everything required is there" in line]


def _request(root, *operations, path=None, **settings):
    """A setup request for the project at ``root``, with the C ``settings``
    in its environment and ``path`` as its PATH when given."""
    from langadapter.c.adapter import CAdapter

    variables = dict(CAdapter.context_environment(settings), **({"PATH": path} if path else {}))
    context = la.ProjectContext(str(root), environment=la.Environment(variables)
                                if variables else None)
    return la.ProjectSetupRequest(context, ("calc.c",), operations or ("tests.run_suite",))


@needs_gcc
def test_the_inspection_reads_the_compiler_and_finds_the_tools(tmp_path):
    """On Linux the inspection starts the compiler and its gcov for their
    versions and finds the extra's modules and stdbuf. stdbuf is tried by the
    tool check."""
    report = la.inspect_project("c", _request(_project(tmp_path)))
    assert report.outcome is la.Outcome.COMPLETED, report.reason
    items = {item.key: item for item in report.items}
    runtime = items["runtime"]
    assert runtime.readiness is Availability.AVAILABLE and re.fullmatch(r"\d+\.\d+\.\d+",
                                                                        runtime.version)
    assert all(items[name].readiness is Availability.AVAILABLE
               for name in ("tree-sitter-c", "gcovr", "setuptools"))
    assert (items["stdbuf"].readiness, items["stdbuf"].tried_by) == (None, "verification")
    assert report.context.interpreter.path == runtime.selected


@needs_gcc
def test_the_inspection_without_a_compiler_reads_missing_setup(tmp_path):
    """On Linux without a compiler the inspection reads missing setup with the
    toolchain's own reason, and each operation that runs a tool gives it."""
    empty = tmp_path / "empty"
    empty.mkdir()
    report = la.inspect_project("c", _request(_project(tmp_path / "project"), path=str(empty)))
    reason = "no C compiler was found (set c_compiler or CC, or put gcc on PATH)"
    assert (report.outcome, report.reason) == (la.Outcome.MISSING_SETUP, reason)
    assert [(item.key, item.readiness) for item in report.items] == [
        ("runtime", Availability.MISSING_SETUP)]
    run_suite = next(o for o in report.operations if o.name == "tests.run_suite")
    assert (run_suite.readiness, run_suite.reason) == (Availability.MISSING_SETUP, reason)


def test_on_macos_the_system_is_no_refusal(tmp_path, monkeypatch):
    """On macOS the setup check and a run go on to the compiler: without one
    on PATH each names the missing compiler, not the system."""
    from langadapter.c import _toolchain

    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    empty = tmp_path / "empty"
    empty.mkdir()
    request = _request(_project(tmp_path / "project"), path=str(empty))
    report = la.inspect_project("c", request)
    reason = "no C compiler was found (set c_compiler or CC, or put gcc on PATH)"
    assert (report.outcome, report.reason) == (la.Outcome.MISSING_SETUP, reason)
    assert [item.key for item in report.items] == ["runtime"]
    assert "Linux" not in la.create("c", request.context).execution_setup_issue()


@needs_gcc
def test_on_macos_the_setup_check_lists_no_stdbuf(tmp_path, monkeypatch):
    """On macOS a utest.h program holds the adapter's line-buffering object,
    so the setup check and a run need no stdbuf."""
    from langadapter.c import _toolchain

    gcc = _toolchain.find_compiler()
    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "gcc").symlink_to(gcc)
    (tools / "gcov").symlink_to(_toolchain.gcov_beside(gcc))
    request = _request(_project(tmp_path / "project"), path=str(tools))
    report = la.inspect_project("c", request)
    assert "stdbuf" not in [item.key for item in report.items]
    assert la.create("c", request.context).execution_setup_issue() == ""


@needs_gcc
def test_the_inspection_names_a_missing_stdbuf(tmp_path):
    """On Linux the inspection names stdbuf when a C suite needs it and no
    stdbuf is on the command's PATH."""
    from langadapter.c import _toolchain

    gcc = _toolchain.find_compiler()
    empty = tmp_path / "empty"
    empty.mkdir()
    report = la.inspect_project("c", _request(_project(tmp_path / "project"), path=str(empty),
                                              c_compiler=gcc))
    stdbuf = next(item for item in report.items if item.key == "stdbuf")
    assert stdbuf.readiness is Availability.MISSING_SETUP and "coreutils" in stdbuf.action
    run_suite = next(o for o in report.operations if o.name == "tests.run_suite")
    assert (run_suite.readiness, run_suite.reason) == (Availability.MISSING_SETUP, stdbuf.reason)


@needs_gcc
def test_the_tool_check_starts_each_tool_it_found(tmp_path):
    """The tool check starts the compiler, its gcov and stdbuf once, and they
    read available."""
    report = la.verify_project("c", _request(_project(tmp_path)))
    assert report.outcome is la.Outcome.COMPLETED, report.reason
    items = {item.key: item for item in report.items}
    assert items["stdbuf"].readiness is Availability.AVAILABLE
    assert items["stdbuf"].reason == "starts, not yet run on the project"
    assert os.path.isabs(items["stdbuf"].selected) and Path(items["runtime"].selected).is_file()


def test_check_c_reads_no_consumer_ready_off_linux(tmp_path, elsewhere, monkeypatch):
    """Off Linux each installed consumer's line, and the line for a named one,
    reads not on this system instead of what the hooks give."""
    from langadapter import check, consumers
    from tests.test_consumers import TESTUARY, _dist

    site = tmp_path / "site"
    site.mkdir()
    _dist(site, "testuary", "0.2.0", profile=TESTUARY)
    installed = consumers.Installed([site])
    monkeypatch.chdir(tmp_path)
    report = check.report("c", environment=installed)
    assert report.system_issue == elsewhere
    assert "  Testuary 0.2.0: not on this system" in report.lines()
    named = check.report("c", consumer="testuary", environment=installed)
    assert "Ready: not on this system." in named.lines()


#: Why a C run on macOS takes no DYLD_ variable, before the variables it names.
DYLD = ("on macOS the C adapter's test processes take no DYLD_ variable, since macOS "
        "removes them where a suite run starts its programs through /bin/sh and a "
        "measurement starts them directly: ")


def test_on_macos_a_dyld_variable_refuses_the_run_naming_where_it_came_from(tmp_path,
                                                                            monkeypatch):
    """On macOS a DYLD_ variable the test processes would get is missing
    setup, named with where it came from, and no test process starts."""
    from langadapter.c import _toolchain
    from langadapter.c.adapter import CAdapter
    from langadapter.runs import SuiteRunRequest

    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/opt/x.dylib")
    root = _project(tmp_path)
    variables = CAdapter.context_environment({"c_test_environment": "DYLD_LIBRARY_PATH=lib"})
    adapter = la.create("c", la.ProjectContext(str(root), environment=la.Environment(variables),
                                               interpreter=la.Interpreter(path=sys.executable)))
    reason = (DYLD + "DYLD_LIBRARY_PATH from the context's variables, which c_test_environment "
              "sets, DYLD_INSERT_LIBRARIES from this process's environment")
    assert adapter.execution_setup_issue() == reason
    run = adapter.tests.run_suite(SuiteRunRequest(la.Suite(str(root), ("test_calc.c",)),
                                                  timeout_s=60))
    assert (run.outcome, run.reason, run.tests) == (la.Outcome.MISSING_SETUP, reason, ())


def test_on_linux_a_dyld_variable_is_no_refusal(tmp_path, monkeypatch):
    """On Linux a DYLD_ variable is an ordinary variable of the tests."""
    from langadapter.c import _toolchain
    from langadapter.c.adapter import CAdapter

    monkeypatch.setattr(_toolchain, "system", lambda: "linux")
    variables = CAdapter.context_environment({"c_test_environment": "DYLD_LIBRARY_PATH=lib"})
    adapter = la.create("c", la.ProjectContext(str(_project(tmp_path)),
                                               environment=la.Environment(variables)))
    assert "DYLD" not in adapter.execution_setup_issue()


def test_on_macos_an_address_space_limit_refuses_the_run(tmp_path, monkeypatch):
    """On macOS c_address_space_limit is missing setup, since what RLIMIT_AS
    counts there is not established, and no test process starts."""
    from langadapter.c import _toolchain
    from langadapter.c.adapter import CAdapter
    from langadapter.runs import SuiteRunRequest

    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    root = _project(tmp_path)
    variables = CAdapter.context_environment({"c_address_space_limit": "1G"})
    adapter = la.create("c", la.ProjectContext(str(root), environment=la.Environment(variables),
                                               interpreter=la.Interpreter(path=sys.executable)))
    reason = "c_address_space_limit applies on Linux only in this version"
    assert adapter.execution_setup_issue() == reason
    run = adapter.tests.run_suite(SuiteRunRequest(la.Suite(str(root), ("test_calc.c",)),
                                                  timeout_s=60))
    assert (run.outcome, run.reason, run.tests) == (la.Outcome.MISSING_SETUP, reason, ())


@needs_gcc
def test_on_macos_the_setup_check_refuses_the_address_space_limit(tmp_path, monkeypatch):
    """On macOS the setup check's prlimit item reads missing setup with the
    refusal, and its next step leaves the setting empty."""
    from langadapter.c import _toolchain

    gcc = _toolchain.find_compiler()
    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "gcc").symlink_to(gcc)
    (tools / "gcov").symlink_to(_toolchain.gcov_beside(gcc))
    request = _request(_project(tmp_path / "project"), path=str(tools),
                       c_address_space_limit="1G")
    items = {item.key: item for item in la.inspect_project("c", request).items}
    assert (items["prlimit"].readiness, items["prlimit"].reason, items["prlimit"].action) == (
        Availability.MISSING_SETUP, "c_address_space_limit applies on Linux only in this version",
        "leave c_address_space_limit empty on macOS")
