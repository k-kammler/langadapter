"""Java's excluded items: enum_default on sources, and against PIT and
JaCoCo runs, the listed mutants' keys and the code javac leaves out."""
from __future__ import annotations

import os

import pytest

import langadapter as lb
from langadapter.java import _exclusions
from langadapter.mutation import Catalogue, MutationRequest

from conftest import write_project

COLOR = "package demo;\n\npublic enum Color { RED, GREEN, BLUE }\n"
PAINT = """\
package demo;

public class Paint {
    public static int classic(Color c) {
        switch (c) {
            case RED:
                return 1;
            case GREEN:
                return 2;
            case BLUE:
                return 3;
            default:
                return c.ordinal() + 10;
        }
    }

    public static int arrow(Color c) {
        return switch (c) {
            case RED -> 1;
            case Color.GREEN -> 2;
            case BLUE -> 3;
            default -> c.ordinal() * 2;
        };
    }
}
"""


def regions(text, *enums):
    return _exclusions.default_regions(text, _exclusions.enum_constants(enums))


def test_the_constants_of_each_enumeration():
    assert _exclusions.enum_constants([COLOR, "enum Two { A, B; int x; }"]) == [
        frozenset({"RED", "GREEN", "BLUE"}), frozenset({"A", "B"})]


def test_a_lone_default_after_every_constant_is_excluded():
    assert regions(PAINT, COLOR) == [(5, (12, 13)), (18, (22,))]


@pytest.mark.parametrize("change", [
    ("            case BLUE:\n                return 3;\n", ""),
    ("            case BLUE:\n                return 3;\n            default:",
     "            case BLUE:\n            default:"),
    ("                return 3;\n            default:", "                c = null;\n            default:"),
], ids=["a constant missing", "grouped with a case", "fall-through"])
def test_what_enum_default_leaves(change):
    old, new = change
    classic = PAINT.split("    public static int arrow")[0] + "}\n"
    assert regions(classic.replace(old, new), COLOR) == []


def test_a_default_line_shared_with_a_live_case_stays_counted():
    classic = PAINT.split("    public static int arrow")[0] + "}\n"
    shared = classic.replace(
        "            case BLUE:\n                return 3;\n            default:\n"
        "                return c.ordinal() + 10;",
        "            case BLUE: return 3; default: return c.ordinal() + 10;")
    assert regions(shared, COLOR) == [(5, ())]
    after = classic.replace("                return c.ordinal() + 10;\n        }",
                            "                return c.ordinal() + 10; }")
    assert regions(after, COLOR) == [(5, (12,))]


def test_a_switch_over_numbers_is_left():
    source = "class N { int f(int x) { switch (x) { case 1: return 1; default: return 0; } } }"
    assert regions(source, COLOR) == []


def test_the_items_of_the_regions():
    lines, branches = _exclusions.coverage_items([(5, (13, 14)), (19, (23,)), (19, (30,))])
    assert [(item.line, item.rule, item.certainty) for item in lines] == [
        (13, "enum_default", "likely"), (14, "enum_default", "likely"),
        (23, "enum_default", "likely"), (30, "enum_default", "likely")]
    assert [(item.line, item.count, item.enters) for item in branches] == [(5, 1, (13, 14)), (19, 1, (23,))]


PAINT_TEST = """\
package demo;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class PaintTest {
    @Test
    void classic() {
        assertEquals(1, Paint.classic(Color.RED));
        assertEquals(2, Paint.classic(Color.GREEN));
        assertEquals(3, Paint.classic(Color.BLUE));
    }

    @Test
    void arrow() {
        assertEquals(1, Paint.arrow(Color.RED));
        assertEquals(2, Paint.arrow(Color.GREEN));
        assertEquals(3, Paint.arrow(Color.BLUE));
    }
}
"""
FLAGS = """\
package demo;

public class Flags {
    static final boolean DEBUG = false;

    public static int value(int x) {
        if (false) {
            x = x + 100;
        }
        if (DEBUG) {
            x = x * 3;
        }
        return x + 1;
    }
}
"""
FLAGS_TEST = """\
package demo;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class FlagsTest {
    @Test
    void value() {
        assertEquals(3, Flags.value(2));
    }
}
"""


def _project(tmp_path, jdks, maven, gradle, files, feature=21):
    if feature not in jdks:
        pytest.skip(f"needs a JDK {feature}")
    root = write_project(tmp_path / "paint", "maven", release=21)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    java = jdks[feature] / "bin" / ("java.exe" if os.name == "nt" else "java")
    adapter = lb.create("java", lb.ProjectContext(
        root=str(root), interpreter=lb.Interpreter(path=str(java)),
        environment={"LANGADAPTER_MAVEN": maven, "LANGADAPTER_GRADLE": gradle}))
    return adapter, root


@pytest.mark.mutation_tool
def test_listed_mutants_carry_the_measurement_s_keys(tmp_path, jdks, maven, gradle):
    """Task 4.3: each mutant the listing gives on a default's lines is a
    measured row with the same key and mutant_id, and the listing ran no
    test (its own session had a suite without tests)."""
    adapter, root = _project(tmp_path, jdks, maven, gradle, {
        "src/main/java/demo/Color.java": COLOR, "src/main/java/demo/Paint.java": PAINT,
        "src/test/java/demo/PaintTest.java": PAINT_TEST})
    target = "src/main/java/demo/Paint.java"
    found = adapter.tests.excluded_items(lb.ExcludedItemsRequest(target, "pit", (Catalogue(),)))
    assert found.outcome is lb.Outcome.COMPLETED, found.reason
    assert {item.line for item in found.lines} == {12, 13, 22}
    listed = found.mutants[Catalogue()]
    assert listed and {item.key.line for item in listed} <= {12, 13, 22}
    with adapter.mutations.open_session("pit") as session:
        run = session.run(MutationRequest(target, lb.Suite(str(root / "src" / "test" / "java"),
                                                           ("demo/PaintTest.java",))))
    assert run.outcome is lb.Outcome.COMPLETED, run.reason
    measured = {mutant.mutant_id: mutant for mutant in run.mutants}
    for item in listed:
        assert measured[item.mutant_id].key == item.key, item


@pytest.mark.mutation_tool
def test_javac_leaves_no_code_in_a_constant_false_branch(tmp_path, jdks, maven, gradle):
    """Task 4.4: javac emits no line and PIT no mutant in the dead side of
    if (false) and of if (DEBUG) for a constant DEBUG. The test fails if
    javac emits code there, which would call for constant_branch in Java."""
    adapter, root = _project(tmp_path, jdks, maven, gradle, {
        "src/main/java/demo/Flags.java": FLAGS, "src/test/java/demo/FlagsTest.java": FLAGS_TEST})
    target = "src/main/java/demo/Flags.java"
    suite = lb.Suite(str(root / "src" / "test" / "java"), ("demo/FlagsTest.java",))
    run = adapter.tests.run_suite(lb.runs.SuiteRunRequest(suite, 300, coverage_target=target))
    assert run.outcome is lb.Outcome.COMPLETED and run.coverage is not None, run.reason
    assert not {8, 11} & set(run.coverage.statements)
    with adapter.mutations.open_session("pit") as session:
        measured = session.run(MutationRequest(target, suite))
    assert measured.outcome is lb.Outcome.COMPLETED, measured.reason
    assert not [m for m in measured.mutants if m.key.line in (8, 11)]
