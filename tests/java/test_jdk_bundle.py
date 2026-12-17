"""JDKs on macOS. A JDK bundle (``<name>.jdk``) keeps its home in
``Contents/Home``: the bundle, its home and its ``java`` all name the same
JDK. Apple's launcher ``/usr/bin/java`` names the JDK it runs."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

import pytest

import langadapter as la
from langadapter.errors import InvalidRequest
from langadapter.java import _env as jdks
from langadapter.java.adapter import JavaAdapter

posix = pytest.mark.skipif(os.name == "nt", reason="the stand-ins are shell scripts")


def test_a_macos_jdk_bundle_is_read_from_its_contents_home(tmp_path):
    home = tmp_path / "temurin-21.jdk" / "Contents" / "Home"
    (home / "bin").mkdir(parents=True)
    suffix = ".exe" if os.name == "nt" else ""
    for tool in ("java", "javac"):
        (home / "bin" / f"{tool}{suffix}").write_text("", encoding="utf-8")
    (home / "release").write_text('JAVA_VERSION="21.0.11"\n', encoding="utf-8")
    found = jdks.read(str(tmp_path / "temurin-21.jdk"))
    assert found is not None and found.home == str(home) and found.feature == 21
    assert jdks.read(str(home)) == found
    assert jdks.read(str(home / "bin" / f"java{suffix}")) == found
    assert jdks.read(str(tmp_path / "temurin-21.jdk" / "Contents")) is None


def _jdk(home: Path, version: str) -> Path:
    """A JDK home with its release file, java and javac."""
    (home / "bin").mkdir(parents=True)
    for tool in ("java", "javac"):
        (home / "bin" / tool).write_text("", encoding="utf-8")
    (home / "release").write_text(f'JAVA_VERSION="{version}"\n', encoding="utf-8")
    return home


def _apple(tmp_path: Path, monkeypatch, printed: Optional[Path]) -> Path:
    """On darwin, stand-ins for Apple's launcher and for
    /usr/libexec/java_home, which prints ``printed`` or fails without it.
    Each leaves a file when it runs. Returns the launcher."""
    monkeypatch.setattr(jdks, "_platform", lambda: "darwin", raising=False)
    monkeypatch.delenv("JAVA_HOME", raising=False)
    usr = tmp_path / "usr"
    launcher, tool = usr / "bin" / "java", usr / "libexec" / "java_home"
    answer = (f"echo '{printed}'\n" if printed else
              "echo 'Unable to find any JVMs.' >&2\nexit 1\n")
    for path, body in ((launcher, f"touch '{usr / 'launcher-ran'}'\n"),
                       (tool, f"touch '{usr / 'java_home-ran'}'\n" + answer)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
    monkeypatch.setattr(jdks, "APPLE_LAUNCHER", str(launcher), raising=False)
    monkeypatch.setattr(jdks, "JAVA_HOME_TOOL", str(tool), raising=False)
    return launcher


def _context(root: Path, java: Path, environment=None) -> la.ProjectContext:
    root.mkdir(exist_ok=True)
    return la.ProjectContext(str(root), la.Interpreter(str(java)), environment=environment)


@posix
def test_apple_launcher_is_read_as_the_jdk_it_runs(tmp_path, monkeypatch):
    """On macOS a context whose java is Apple's launcher, made through the
    API or from a selection, runs the JDK the launcher runs: the one the
    JAVA_HOME of the context's environment names, the calling process's when
    the context inherits it, else the one /usr/libexec/java_home prints. The
    launcher itself does not run. On Linux the path is read as it is."""
    jdk21 = _jdk(tmp_path / "jdk21", "21.0.12")
    jdk17 = _jdk(tmp_path / "jdk17", "17.0.18")
    launcher = _apple(tmp_path, monkeypatch, jdk21)
    root = tmp_path / "project"

    def jdk_of(environment=None):
        return la.create("java", _context(root, launcher, environment))._read_jdk()

    assert jdk_of() == jdks.Jdk(str(jdk21), 21, "21.0.12")
    assert jdk_of().tool("java") == str(jdk21 / "bin" / "java")
    selected = JavaAdapter.discover_runtime(str(root), {"java_home": str(launcher)})
    assert selected.interpreter.path == str(launcher)
    assert jdk_of({"JAVA_HOME": str(jdk17)}).home == str(jdk17)
    monkeypatch.setenv("JAVA_HOME", str(jdk17))
    assert jdk_of().home == str(jdk17)
    assert jdk_of(la.Environment({"PATH": "/usr/bin:/bin"}, inherit=False)).home == str(jdk21)
    assert not (tmp_path / "usr" / "launcher-ran").exists()
    monkeypatch.setattr(jdks, "_platform", lambda: "linux")
    assert jdk_of() is None


@posix
def test_the_check_commands_example_on_a_mac_runs_the_launchers_jdk(tmp_path, monkeypatch):
    """langadapter check --example takes the java on PATH, Apple's launcher
    on a Mac, and runs the JDK the launcher runs."""
    from langadapter.cli import _example

    jdk21 = _jdk(tmp_path / "jdk21", "21.0.12")
    launcher = _apple(tmp_path, monkeypatch, jdk21)
    monkeypatch.setenv("PATH", f"{launcher.parent}{os.pathsep}/bin")
    tests = tmp_path / "project" / "src" / "test" / "java" / "demo"
    tests.mkdir(parents=True)
    (tests / "CalcTest.java").write_text("class CalcTest {}\n", encoding="utf-8")
    (tmp_path / "project" / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    example = _example("java", tmp_path / "project")
    assert example.context.interpreter.path == str(launcher)
    assert la.create("java", example.context)._read_jdk().home == str(jdk21)
    assert not (tmp_path / "usr" / "launcher-ran").exists()


@posix
def test_apple_launcher_without_a_jdk_is_refused_by_name(tmp_path, monkeypatch):
    """Without a JDK for the launcher the context is refused with a reason
    that names /usr/libexec/java_home -V, and the launcher does not run."""
    launcher = _apple(tmp_path, monkeypatch, None)
    adapter = la.create("java", _context(tmp_path / "project", launcher))
    with pytest.raises(InvalidRequest) as refused:
        adapter._jdk()
    assert f"{jdks.JAVA_HOME_TOOL} -V lists the installed JDKs" in str(refused.value)
    assert f"{jdks.JAVA_HOME_TOOL} -V lists the installed JDKs" in adapter.capabilities().reason
    assert not (tmp_path / "usr" / "launcher-ran").exists()


@posix
def test_the_setup_inspection_on_a_mac_names_apples_launcher(tmp_path, monkeypatch):
    """The setup inspection runs nothing, so for Apple's launcher it reports
    no JDK with a reason that names the launcher and an action that names
    /usr/libexec/java_home -V. Neither stand-in runs."""
    launcher = _apple(tmp_path, monkeypatch, _jdk(tmp_path / "jdk21", "21.0.12"))
    root = tmp_path / "project"
    root.mkdir()
    (root / "Calc.java").write_text("class Calc {}\n", encoding="ascii")
    (root / "pom.xml").write_text("<project/>\n", encoding="ascii")
    context = _context(root, launcher)
    request = la.ProjectSetupRequest(context, ("Calc.java",), ("tests.run_suite",))
    report = la.create("java", context).inspect_project(request)
    runtime = next(item for item in report.items if item.key == "runtime")
    assert runtime.outcome is la.Outcome.MISSING_SETUP
    assert runtime.reason.startswith(f"the selected java {launcher} is Apple's launcher")
    assert f"{jdks.JAVA_HOME_TOOL} -V" in runtime.action
    assert not any((tmp_path / "usr" / name).exists()
                   for name in ("launcher-ran", "java_home-ran"))


class _Machine:
    """A probe for the setup questions: the real file system, the java on
    PATH, no JAVA_HOME, and commands that run, each recorded."""

    def __init__(self, java: str):
        self.java, self.ran = java, []

    def is_dir(self, path):
        return path.is_dir()

    def is_file(self, path):
        return path.is_file()

    def which(self, name):
        return self.java if name == "java" else ""

    def environment(self, name):
        return ""

    def read_text(self, path):
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def run(self, argv, timeout):
        self.ran.append(list(argv))
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout


@posix
@pytest.mark.parametrize("installed", [True, False])
def test_the_setup_questions_on_a_mac_ask_java_home_for_the_jdk(tmp_path, monkeypatch,
                                                                installed):
    """On macOS the JDK proposed for Apple's launcher on PATH is the one
    /usr/libexec/java_home prints, and the questions never run the
    launcher."""
    jdk21 = _jdk(tmp_path / "jdk21", "21.0.12")
    launcher = _apple(tmp_path, monkeypatch, jdk21 if installed else None)
    machine = _Machine(str(launcher))
    (tmp_path / "project").mkdir()
    home = next(iter(JavaAdapter.setup_questions(tmp_path / "project", machine)))
    assert home.default == (str(jdk21) if installed else "")
    assert home.choices() == ((str(jdk21),) if installed else ())
    assert machine.ran and all(argv == [jdks.JAVA_HOME_TOOL] for argv in machine.ran)
    assert not (tmp_path / "usr" / "launcher-ran").exists()
