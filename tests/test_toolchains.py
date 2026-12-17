"""The toolchain recipe's command: parts found by language and system, the
languages named, the order and the stop at a failing part, the listing and an
extension's part, with fake parts and no network."""
import os
import re
import shlex
import shutil
import sys

import pytest

import langadapter as lb
from langadapter import toolchains
from langadapter.cli import main

#: The system reader itself, which the fixture below replaces.
REAL_CURRENT_SYSTEM = toolchains._current_system
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")

#: A part that records its arguments and writes its environment file.
RECORDING = """#!/bin/sh
# download checked: {name} 1.0, by its SHA-256
# download archive: {name}-tools from the archive
set -eu
echo "$2" > "$1/{name}.ran"
echo "export {name}_HOME=$1" > "$1/{name}.env"
exit {status}
"""


@pytest.fixture
def system(tmp_path, monkeypatch):
    """A parts directory with alpha, beta and a failing gamma for the system
    testos-1, and that system as the running one."""
    parts = tmp_path / "parts"
    parts.mkdir()
    for name, status in (("alpha", 0), ("beta", 0), ("gamma", 3)):
        (parts / f"{name}.testos-1.sh").write_text(RECORDING.format(name=name, status=status),
                                                   encoding="utf-8")
    (parts / "delta.otheros-2.sh").write_text(RECORDING.format(name="delta", status=0),
                                              encoding="utf-8")
    monkeypatch.setattr(toolchains, "_PARTS", parts)
    monkeypatch.setattr(toolchains, "_current_system", lambda: "testos-1")
    return tmp_path


@pytest.mark.parametrize("text, expected", [
    ('NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\n', "ubuntu-24.04"),
    ("ID='debian'\nVERSION_ID='12'\n", "debian-12"),
    ("ID=arch\n", None),
])
def test_the_system_is_read_from_os_release(tmp_path, monkeypatch, text, expected):
    release = tmp_path / "os-release"
    release.write_text(text, encoding="utf-8")
    monkeypatch.setattr(toolchains, "_OS_RELEASE", release)
    assert REAL_CURRENT_SYSTEM() == expected
    monkeypatch.setattr(toolchains, "_OS_RELEASE", tmp_path / "absent")
    assert REAL_CURRENT_SYSTEM() is None



@pytest.mark.parametrize("version, expected", [
    ("26.1", "macos-26"),
    ("15.5", "macos-15"),
    ("10.16", "macos-10"),
    ("", None),
])
def test_a_mac_is_named_by_its_major_version(monkeypatch, version, expected):
    """A Mac's system is macos-<major>, from its product version, and a Mac
    whose version cannot be read names none."""
    import platform

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), ""))
    assert REAL_CURRENT_SYSTEM() == expected


@pytest.mark.parametrize("system", ["macos-26", "macos-28"])
def test_an_extensions_part_for_a_mac_is_found_by_its_name(monkeypatch, system):
    """An extension's langadapter_toolchain entry for a Mac is the part of its
    language there, on a release of the list and on one outside it."""
    import types

    module = types.ModuleType("mac_extension")
    module.langadapter_toolchain = {system: "#!/bin/sh\n"}
    monkeypatch.setitem(sys.modules, "mac_extension", module)
    extension = types.SimpleNamespace(module="mac_extension", languages=("lua",), kind="file",
                                      file="lua.py", item="")
    assert toolchains._parts(system, [extension])["lua"] == ("lua.py", "#!/bin/sh\n", "lua.py")


def test_a_mac_release_outside_the_list_has_no_built_in_part():
    assert toolchains._parts("macos-28") == {}


@pytest.mark.parametrize("version, refusal", [
    ("10.16", "no part for c on macos-10. The parts for a Mac are verified for macos-26 and "
              "macos-27. The guide lists the steps: "),
    ("28.0", "no part for c on macos-28. The parts for a Mac are verified for macos-26 and "
             "macos-27. The guide lists the steps: "),
    ("", "the product version of this Mac could not be read, and a Mac's parts are found by "
         "it. The parts for a Mac are verified for macos-26 and macos-27. The guide lists the "
         "steps: "),
])
def test_a_mac_without_a_part_names_the_guide(monkeypatch, capsys, tmp_path, version, refusal):
    """A Mac of a version without a part, and a Mac whose version cannot be
    read, exit with status 2 and name the guide."""
    import platform

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), ""))
    assert main(["toolchains", "c", "--into", str(tmp_path / "tools")]) == 2
    assert capsys.readouterr().err == f"langadapter toolchains: {refusal}{toolchains._GUIDE}\n"
    assert not (tmp_path / "tools").exists()

def test_parts_are_found_by_language_and_system(system):
    assert sorted(toolchains._parts("testos-1")) == ["alpha", "beta", "gamma"]
    assert sorted(toolchains._parts("otheros-2")) == ["delta"]


def test_a_system_naming_a_directory_names_no_part(system, monkeypatch):
    """The system read from os-release is compared with the parts' names,
    never joined into a path, so an ID such as ../ finds nothing."""
    (system / "outside.sh").write_text(RECORDING.format(name="outside", status=0),
                                       encoding="utf-8")
    # A directory whose name a joined pattern would walk through.
    (system / "parts" / "x.testos-1").mkdir()
    release = system / "os-release"
    release.write_text("ID=x/../..\nVERSION_ID=/outside\n", encoding="utf-8")
    monkeypatch.setattr(toolchains, "_OS_RELEASE", release)
    crafted = REAL_CURRENT_SYSTEM()
    assert toolchains._parts(crafted) == {}
    assert toolchains._parts("testos-1/../../outside") == {}


def test_the_built_in_parts_are_found_for_ubuntu():
    assert {"python", "java", "c"} <= set(toolchains._parts("ubuntu-24.04"))


@needs_sh
def test_the_named_parts_run_in_order_and_name_their_environment_files(system, capsys):
    into = system / "tools"
    assert main(["toolchains", "beta", "alpha", "--into", str(into)]) == 0
    assert (into / "alpha.ran").read_text(encoding="utf-8").strip() == sys.executable
    assert (into / "beta.ran").exists() and not (into / "gamma.ran").exists()
    printed = capsys.readouterr().out.splitlines()
    assert printed[-2:] == [f". {shlex.quote(str(into / 'beta.env'))}",
                            f". {shlex.quote(str(into / 'alpha.env'))}"]


@needs_sh
def test_a_failing_part_stops_the_command_with_its_status(system):
    into = system / "tools"
    assert main(["toolchains", "gamma", "alpha", "--into", str(into)]) == 3
    assert (into / "gamma.ran").exists() and not (into / "alpha.ran").exists()


def test_a_language_without_a_part_names_the_guide(system, capsys):
    assert main(["toolchains", "delta", "--into", str(system / "tools")]) == 2
    error = capsys.readouterr().err
    assert "no part for delta on testos-1" in error and toolchains._GUIDE in error
    assert not (system / "tools").exists()


def test_a_system_without_os_release_names_the_guide(system, monkeypatch, capsys):
    monkeypatch.setattr(toolchains, "_current_system", lambda: None)
    monkeypatch.setattr(sys, "platform", "linux")
    assert main(["toolchains", "alpha", "--into", str(system / "tools")]) == 2
    error = capsys.readouterr().err
    assert "/etc/os-release names no ID and VERSION_ID here." in error
    assert toolchains._GUIDE in error


@pytest.mark.parametrize("arguments", [["all", "--list"], ["python"]])
def test_windows_is_told_where_the_parts_run(arguments, monkeypatch, capsys):
    """On Windows a listing and an install say that the parts run on Ubuntu
    24.04, also in WSL, and where the steps by hand are."""
    monkeypatch.setattr(toolchains, "_current_system", lambda: None)
    monkeypatch.setattr(sys, "platform", "win32")
    assert main(["toolchains", *arguments]) == 2
    assert capsys.readouterr().err == (
        "langadapter toolchains: this system is Windows, and the parts run on Ubuntu 24.04, "
        "also in WSL. Run the command there, or install the tools by hand as the guide's "
        f"section Windows and macOS says: {toolchains._GUIDE}#windows-and-macos\n")


def test_the_listing_names_every_download_and_runs_nothing(system, capsys):
    assert main(["toolchains", "all", "--list", "--into", str(system / "tools")]) == 0
    printed = capsys.readouterr().out
    assert "alpha on testos-1 (built in):" in printed and "gamma on testos-1" in printed
    assert "  checked: beta 1.0, by its SHA-256" in printed
    assert "  archive: beta-tools from the archive" in printed
    assert not (system / "tools").exists()


#: An extension's part, whose check loads the extension the command names.
EXTENSION_PART = """#!/bin/sh
set -eu
printf '%s' "$3" > "$1/lua.extension"
"$2" -m langadapter.cli check lua --extension "$3" > "$1/lua.check"
"""


@needs_sh
def test_an_extension_brings_its_part_in_its_one_file(system, monkeypatch, capsys):
    """The extension's part comes from its one file, runs from a scratch file
    that goes afterwards, and its check finds the language through the
    extension the command passes as the third argument."""
    extension = system / "lua.py"
    extension.write_text(
        "import langadapter as la\n\n\n"
        "class LuaAdapter(la.LangAdapter):\n"
        "    language = 'lua'\n"
        "    file_extensions = ('.lua',)\n\n\n"
        "langadapter_language = LuaAdapter\n"
        "langadapter_toolchain = {'testos-1': " + repr(EXTENSION_PART)
        + "}\n", encoding="utf-8")
    scratch = system / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr("tempfile.tempdir", str(scratch))
    # The part's check imports the LangAdapter under test, as an installed
    # one imports from the environment the command runs in.
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(lb.__file__))))
    try:
        assert main(["toolchains", "lua", "--list", "--extension", str(extension)]) == 0
        assert f"lua on testos-1 ({extension.resolve()}):" in capsys.readouterr().out
        into = system / "tools"
        assert main(["toolchains", "lua", "--extension", str(extension),
                     "--into", str(into)]) == 0
        assert (into / "lua.extension").read_text(encoding="utf-8") == str(extension.resolve())
        assert "Language: lua" in (into / "lua.check").read_text(encoding="utf-8")
        assert list(scratch.iterdir()) == []
    finally:
        if "lua" in lb.names():
            lb.unregister("lua")


def test_an_install_directory_a_shell_would_read_is_refused(system, capsys):
    """A part writes the install directory into the environment file a shell
    sources, so a directory holding a quote or a dollar sign is refused."""
    into = system / 'tools "$HOME"'
    assert main(["toolchains", "alpha", "--into", str(into)]) == 2
    error = capsys.readouterr().err
    assert 'holds " and $, which a shell' in error and "--into" in error
    assert not into.exists()


#: A stand-in for the interpreter a part downloads through: it writes other
#: bytes than the archive to the download's target, its last argument.
WRONG_DOWNLOAD = """#!/bin/sh
for target; do :; done
printf 'not the archive' > "$target"
"""

#: A stand-in for dpkg-query that reports every package installed except
#: the one the variable MISSING names.
DPKG_QUERY = """#!/bin/sh
for package; do :; done
[ "$package" = "${MISSING:-}" ] && exit 1
echo 'install ok installed'
"""


#: Where the C part unpacks clang's and Mull's packages, below DIR.
C_ROOT = "c/root-18.1.3-1ubuntu1-mull-0.34.2"


def _stand_ins(tmp_path, **scripts):
    """A directory of stand-in commands, by name and text, and the variables
    with that directory first on PATH."""
    stand_in = tmp_path / "bin"
    stand_in.mkdir()
    for name, text in scripts.items():
        (stand_in / name.replace("_", "-")).write_text(text, encoding="utf-8", newline="\n")
        (stand_in / name.replace("_", "-")).chmod(0o755)
    return dict(os.environ, PATH=os.pathsep.join([str(stand_in), os.environ["PATH"]]))


@needs_sh
@pytest.mark.parametrize("language, unpacked", [("python", "python/bin/uv"),
                                                ("java", "java/jdk-21.0.12.1+1"),
                                                ("c", C_ROOT)])
def test_a_download_with_another_checksum_stops_the_part_before_unpacking(
        tmp_path, language, unpacked):
    """A built-in part checks each file it fetches against the checksum it
    holds, and a file with another checksum stops it before tar or dpkg
    runs. The C part's system packages read as installed."""
    import subprocess

    fake = tmp_path / "fake-python"
    fake.write_text(WRONG_DOWNLOAD, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    into = tmp_path / "tools"
    part = toolchains._PARTS / f"{language}.ubuntu-24.04.sh"
    done = subprocess.run(["sh", str(part), into.as_posix(), fake.as_posix(), ""],
                          capture_output=True, text=True,
                          env=_stand_ins(tmp_path, dpkg_query=DPKG_QUERY))
    assert done.returncode != 0
    assert "FAILED" in done.stdout + done.stderr
    assert not (into / unpacked).exists()
    assert not (into / f"{language}.env").exists()


@needs_sh
@pytest.mark.parametrize("language", ["python", "java", "c"])
def test_a_part_refuses_another_architecture_before_anything(tmp_path, language):
    """A built-in part installs x86_64 tools, so on another machine it stops
    with the guide's address before it makes or fetches anything. The
    refusal names the command, not the part's file."""
    import subprocess

    into = tmp_path / "tools"
    part = toolchains._PARTS / f"{language}.ubuntu-24.04.sh"
    done = subprocess.run(["sh", str(part), into.as_posix(), sys.executable, ""],
                          capture_output=True, text=True,
                          env=_stand_ins(tmp_path, uname="#!/bin/sh\necho aarch64\n"))
    assert done.returncode == 2
    assert (f"langadapter toolchains {language} installs x86_64 tools, and this machine is "
            "aarch64") in done.stderr
    assert "ubuntu-24.04.sh" not in done.stderr
    assert toolchains._GUIDE in done.stderr and not into.exists()


@needs_sh
def test_the_c_part_run_as_a_user_names_the_missing_system_packages(tmp_path):
    """Run as a user without GCC 13, the C part stops with the exact
    apt-get lines, the package lists updated first, before it makes or
    fetches anything, and never calls apt-get itself. The refusal names the
    command, not the part's file."""
    import subprocess

    into = tmp_path / "tools"
    part = toolchains._PARTS / "c.ubuntu-24.04.sh"
    env = _stand_ins(tmp_path, dpkg_query=DPKG_QUERY, id="#!/bin/sh\necho 1000\n",
                     apt_get="#!/bin/sh\necho apt-get ran >&2\nexit 9\n")
    done = subprocess.run(["sh", str(part), into.as_posix(), sys.executable, ""],
                          capture_output=True, text=True, env=dict(env, MISSING="gcc-13"))
    assert done.returncode == 1
    assert done.stderr.splitlines()[-1] == "sudo apt-get update && sudo apt-get install gcc-13"
    assert done.stderr.startswith("langadapter toolchains c needs system packages")
    assert "apt-get ran" not in done.stderr and not into.exists()


#: Stand-ins that let a built-in part run through without network: every file
#: reads as checked, dpkg -x records each package in its target directory,
#: tar writes a uv that does nothing, and the Python the command runs in
#: records each module it runs, the check, beside itself and prints an
#: interpreter's path for the Python part's provisioning.
PART_STAND_INS = {
    "dpkg_query": DPKG_QUERY,
    "sha256sum": "#!/bin/sh\ncat > /dev/null\n",
    "sha512sum": "#!/bin/sh\ncat > /dev/null\n",
    "dpkg": '#!/bin/sh\nmkdir -p "$3"\necho "${2##*/}" >> "$3/unpacked"\n',
    "tar": '#!/bin/sh\nprintf "#!/bin/sh\\n" > "$4/uv"\nchmod +x "$4/uv"\n',
    "fake_python": ('#!/bin/sh\nif [ "$1" = "-m" ]; then\n    echo "$*" >> "${0%/*}/checked"\n'
                    '    exit 0\nfi\necho /stand-in/environment/bin/python\n'),
}


def _run_through(tmp_path, language, part=None):
    """Run a built-in part, or ``part`` in its place, through with the
    stand-ins and no langadapter command on PATH: the finished process, the
    install directory and the module runs of the stand-in Python."""
    import subprocess

    env = _stand_ins(tmp_path, **PART_STAND_INS)
    env["PATH"] = os.pathsep.join(entry for entry in env["PATH"].split(os.pathsep)
                                  if entry and not shutil.which("langadapter", path=entry))
    into = tmp_path / "tools"
    part = part or toolchains._PARTS / f"{language}.ubuntu-24.04.sh"
    done = subprocess.run(["sh", str(part), into.as_posix(),
                           (tmp_path / "bin" / "fake-python").as_posix(), ""],
                          capture_output=True, text=True, env=env)
    checked = tmp_path / "bin" / "checked"
    return done, into, checked.read_text(encoding="utf-8").splitlines() if checked.exists() else []


@needs_sh
@pytest.mark.parametrize("language", ["python", "java", "c"])
def test_a_part_checks_with_the_python_the_command_runs_in(tmp_path, language):
    """A part's check runs LangAdapter through the Python the command runs
    in, so it needs no langadapter command on PATH, as when the command
    started with python -m from an environment that is not activated."""
    done, _, ran = _run_through(tmp_path, language)
    assert done.returncode == 0, done.stderr
    assert len(ran) == 1
    assert ran[0].startswith(f"-m langadapter.cli check {language} --example ")
    assert ran[0].endswith(f"/tools/{language}/example")


@needs_sh
def test_the_java_part_keeps_the_checks_downloads_below_the_install_directory(tmp_path):
    """The Java part's check fills LangAdapter's tool cache, which java.env
    names for later runs, and the example's Maven repository, both below
    the install directory rather than the home directory."""

    done, into, _ = _run_through(tmp_path, "java")
    assert done.returncode == 0, done.stderr
    assert re.search(r'^export LANGADAPTER_JAVA_TOOLS=".*/tools/java/tools"$',
                     (into / "java.env").read_text(encoding="utf-8"), flags=re.MULTILINE)
    config = into / "java" / "example" / ".mvn" / "maven.config"
    assert re.fullmatch(r"-Dmaven\.repo\.local=.*/tools/java/repository\n",
                        config.read_text(encoding="utf-8"))


@needs_sh
def test_a_part_searches_the_commands_own_path(system, monkeypatch):
    """The command puts no directory before its PATH, which every command
    of a part searches, apt-get and dpkg run as root among them, also when
    the command started from a file."""
    import subprocess

    started = system / "bin" / "langadapter"
    started.parent.mkdir()
    started.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [str(started), "toolchains"])
    (system / "parts" / "path.testos-1.sh").write_text('#!/bin/sh\necho "$PATH" > "$1/path"\n',
                                                       encoding="utf-8")
    into = system / "tools"
    assert main(["toolchains", "path", "--into", str(into)]) == 0
    own = subprocess.run(["sh", "-c", 'echo "$PATH"'], capture_output=True, text=True).stdout
    assert (into / "path").read_text(encoding="utf-8") == own


def test_an_install_directory_with_a_colon_is_refused(system, capsys):
    """A part puts the install directory on PATH in its environment file,
    where a colon would split it into two entries."""
    into = system / "tools:bin"
    assert main(["toolchains", "alpha", "--into", str(into)]) == 2
    assert "holds a colon, which a shell" in capsys.readouterr().err
    assert not (system / "tools").exists()


@needs_sh
def test_the_c_part_unpacks_another_pin_into_a_directory_of_its_own(tmp_path):
    """The C part's unpacked packages are named by clang's and Mull's
    versions, so a part with another pin, run on an install of the old one,
    unpacks its packages and its environment file names them."""
    into = tmp_path / "tools"
    text = (toolchains._PARTS / "c.ubuntu-24.04.sh").read_text(encoding="utf-8")
    for version in ("0.34.2", "0.35.0"):
        part = tmp_path / f"c-{version}.sh"
        part.write_text(text.replace("MULL_VERSION=0.34.2", f"MULL_VERSION={version}"),
                        encoding="utf-8", newline="\n")
        if (tmp_path / "bin").exists():
            shutil.rmtree(tmp_path / "bin")
        done, _, _ = _run_through(tmp_path, "c", part)
        assert done.returncode == 0, done.stderr
        root = into / "c" / f"root-18.1.3-1ubuntu1-mull-{version}"
        unpacked = (root / "unpacked").read_text(encoding="utf-8").splitlines()
        assert f"Mull-18-{version}-LLVM-18.1.3-ubuntu-amd64-24.04.deb" in unpacked
        assert len(unpacked) == 7
        assert f'/c/{root.name}/usr/bin:' in (into / "c.env").read_text(encoding="utf-8")


@pytest.mark.parametrize("language", ["python", "java", "c"])
def test_each_pinned_version_is_named_in_a_download_line(language):
    """A part's download lines, which --list prints, name each version the
    part pins."""

    text = (toolchains._PARTS / f"{language}.ubuntu-24.04.sh").read_text(encoding="utf-8")
    pins = re.findall(r"^[A-Z]+_(?:VERSION|RELEASE)=(\S+)$", text, flags=re.MULTILINE)
    downloads = [line for line in text.splitlines() if line.startswith(toolchains._DOWNLOAD)]
    assert pins and all(any(pin in line for line in downloads) for pin in pins)


#: C's part for every Mac of the list, and where it unpacks Mull, below DIR.
MAC_PART = toolchains._PARTS / "c.macos.sh"
MAC_MULL = "c/mull-0.34.2-llvm-18"
#: A stand-in for Homebrew that has every formula but the one the variable
#: MISSING names, and gives a formula's prefix below /opt/homebrew/opt.
BREW = """#!/bin/sh
if [ "$1" = "--prefix" ]; then echo "/opt/homebrew/opt/$2"; exit 0; fi
for formula; do :; done
[ "$formula" = "${MISSING:-}" ] && exit 1
echo "$formula 1.0"
"""


def _mac(tmp_path, *, machine="arm64", tools="exit 0", **variables):
    """The variables that make this machine a Mac to the part: uname, the
    Command Line Tools and Homebrew as stand-ins."""
    env = _stand_ins(tmp_path, uname=f"#!/bin/sh\necho {machine}\n",
                     xcode_select=f"#!/bin/sh\n{tools}\n", brew=BREW)
    return dict(env, **variables)


@pytest.mark.parametrize("version, system", [("26.1", "macos-26"), ("27.0", "macos-27")])
def test_the_built_in_parts_for_a_mac(monkeypatch, capsys, version, system):
    """On a Mac of the list the built-in parts are C's, Java's and Python's,
    and the listing of C's part names each download, Homebrew's formulas by
    the kind formula."""
    import platform

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), "arm64"))
    assert sorted(toolchains._parts(system)) == ["c", "java", "python"]
    assert main(["toolchains", "c", "--list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"c on {system} (built in):",
        "  formula: GCC 15 with its gcov, Homebrew's gcc@15, which the part checks and does not "
        "install",
        "  formula: LLVM 18 with clang, Homebrew's llvm@18, which the part checks and does not "
        "install",
        "  checked: Mull 0.34.2 for LLVM 18, its macOS package from Mull's release, by its SHA-256",
        "  checked: uv 0.12.1, the aarch64-apple-darwin archive, by its SHA-256",
        "  pinned: CMake 4.4.4 through uv, from PyPI"]


def test_the_python_and_java_parts_for_a_mac_list_their_downloads(monkeypatch, capsys):
    """Python's and Java's parts for a Mac name each download: uv's and the
    JDK's archives and Maven checked by the part, the rest pinned."""
    import platform

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("26.1", ("", "", ""), "arm64"))
    assert main(["toolchains", "python", "java", "--list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "python on macos-26 (built in):",
        "  checked: uv 0.12.1, the aarch64-apple-darwin archive, by its SHA-256",
        "  pinned: CPython 3.12.13 through uv, which checks it against uv's own checksum",
        "  pinned: pytest, coverage.py and Cosmic Ray at LangAdapter's pinned versions, from PyPI "
        "through uv",
        "java on macos-26 (built in):",
        "  checked: Temurin JDK 21.0.12.1+1, the macOS AArch64 archive, by its SHA-256",
        "  checked: Maven 3.9.16, the binary archive, by its SHA-512",
        "  pinned: JaCoCo, PIT and the JUnit launcher at LangAdapter's pinned versions, from Maven "
        "Central on the check's first run, into LangAdapter's tool cache below the install "
        "directory, which java.env names",
        "  pinned: Maven's build plugins and the example's JUnit 5.14.4, from Maven Central, which "
        "Maven checks only with a warning, into the example's Maven repository below the install "
        "directory"]


@needs_sh
@pytest.mark.parametrize("language", ["python", "java"])
def test_the_python_and_java_parts_for_a_mac_refuse_an_intel_mac(tmp_path, language):
    """Python's and Java's parts for a Mac run on Apple silicon only, and
    refuse another processor before they make or fetch anything."""
    import subprocess

    into = tmp_path / "tools"
    done = subprocess.run(["sh", str(toolchains._PARTS / f"{language}.macos.sh"), into.as_posix(),
                           sys.executable, ""], capture_output=True, text=True,
                          env=_stand_ins(tmp_path, uname="#!/bin/sh\necho x86_64\n"))
    assert done.returncode == 2
    assert done.stderr == (f"langadapter toolchains {language} installs Apple silicon (arm64) "
                           "tools on a Mac, and this machine is x86_64. The guide lists the steps: "
                           "https://k-kammler.github.io/langadapter/guide/toolchains/\n")
    assert not into.exists()


@needs_sh
@pytest.mark.parametrize("language, unpacked", [("python", "python/bin/uv"),
                                                ("java", "java/jdk-21.0.12.1+1")])
def test_the_python_and_java_parts_for_a_mac_stop_at_another_checksum(tmp_path, language,
                                                                       unpacked):
    """Python's and Java's parts for a Mac check each file they fetch with
    shasum, and a file with another checksum stops them before tar runs."""
    import subprocess

    fake = tmp_path / "fake-python"
    fake.write_text(WRONG_DOWNLOAD, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    into = tmp_path / "tools"
    done = subprocess.run(["sh", str(toolchains._PARTS / f"{language}.macos.sh"), into.as_posix(),
                           fake.as_posix(), ""], capture_output=True, text=True,
                          env=_stand_ins(tmp_path, uname="#!/bin/sh\necho arm64\n"))
    assert done.returncode != 0
    assert "FAILED" in done.stdout + done.stderr
    assert not (into / unpacked).exists()
    assert not (into / f"{language}.env").exists()


def test_a_part_for_a_mac_names_no_release():
    """A Mac part serves every release of the list, so it names none and
    checks none: the list in the recipe is the only place that names them."""
    parts = sorted(toolchains._PARTS.glob("*.macos.sh"))
    assert parts
    for part in parts:
        text = part.read_text(encoding="utf-8")
        assert not re.search(r"macOS \d|macos-\d|sw_vers|mac_ver|productVersion", text), part.name


@needs_sh
@pytest.mark.parametrize("language", ["c", "python", "java"])
def test_the_part_for_a_mac_reads_as_a_shell_file(language):
    import subprocess

    done = subprocess.run(["sh", "-n", str(toolchains._PARTS / f"{language}.macos.sh")],
                          capture_output=True, text=True)
    assert (done.returncode, done.stderr) == (0, "")


@needs_sh
@pytest.mark.parametrize("machine, tools, missing, status, line", [
    ("x86_64", "exit 0", "", 2, "langadapter toolchains c installs Apple silicon (arm64) tools on a "
                                "Mac, and this machine is x86_64. The guide lists the steps: "),
    ("arm64", "exit 2", "", 1, "xcode-select --install"),
    ("arm64", "exit 0", "llvm@18", 1, "brew install llvm@18"),
])
def test_the_part_for_a_mac_stops_before_anything_without_its_tools(tmp_path, machine, tools,
                                                                    missing, status, line):
    """C's part for a Mac refuses an Intel Mac and stops with the exact line
    that installs the Command Line Tools or a missing Homebrew formula,
    before it makes or fetches anything, and installs neither."""
    import subprocess

    into = tmp_path / "tools"
    done = subprocess.run(["sh", str(MAC_PART), into.as_posix(), sys.executable, ""],
                          capture_output=True, text=True,
                          env=_mac(tmp_path, machine=machine, tools=tools, MISSING=missing))
    assert done.returncode == status
    assert line in done.stderr and not into.exists()


@needs_sh
def test_the_part_for_a_mac_stops_at_a_download_with_another_checksum(tmp_path):
    """C's part for a Mac checks Mull's archive against its SHA-256, and a
    file with another checksum stops it before unzip runs."""
    import subprocess

    fake = tmp_path / "fake-python"
    fake.write_text(WRONG_DOWNLOAD, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    into = tmp_path / "tools"
    done = subprocess.run(["sh", str(MAC_PART), into.as_posix(), fake.as_posix(), ""],
                          capture_output=True, text=True, env=_mac(tmp_path))
    assert done.returncode != 0
    assert "FAILED" in done.stdout + done.stderr
    assert not (into / MAC_MULL).exists() and not (into / "c.env").exists()
