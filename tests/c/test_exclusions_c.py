"""The C adapter's excluded items: the rules on tree-sitter-c, Mull's
mutants read from the object, compiler equivalence in Mull's own build, the
falsification tests of the proven rules with their controls, and the
likely rules reached by a test."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import langadapter as la
from langadapter.exclusions import ExcludedItemsRequest
from langadapter.mutation import (DETECTED_STATUSES, KILLED_STATUS, SURVIVED_STATUS, Catalogue,
                                  MutationRequest)
from langadapter.runs import SuiteRunRequest

from langadapter.c import _exclusions, _gcov, _mull, _toolchain
from conftest import needs_gcc, needs_mull


def _source(text: str) -> bytes:
    return textwrap.dedent(text).encode("utf-8")


def _line(data: bytes, marker: str) -> int:
    """The line, from 1, that holds ``marker``."""
    lines = data.decode("utf-8").splitlines()
    found = [number for number, text in enumerate(lines, 1) if marker in text]
    assert len(found) == 1, (marker, found)
    return found[0]


def _excluded(data: bytes, enumerations=(), macros=()):
    """The excluded lines as (line, rule, certainty) and the counted
    branches as (line, rule, certainty, count, enters)."""
    declared = _exclusions._Declared(tuple(enumerations), frozenset(macros))
    lines, branches = _exclusions._items(data, *_exclusions._found(data, declared))
    return ({(item.line, item.rule, item.certainty) for item in lines},
            {(item.line, item.rule, item.certainty, item.count, item.enters)
             for item in branches})


JUMPS = _source("""\
    int jumps(int x) {
        if (x > 100) {
            return x;
            x = x + 1; /* after return */
        }
        for (int i = 0; i < 3; i++) {
            if (i == 1) {
                continue;
                x = x * 3; /* after continue */
            }
            if (i == 2) {
                break;
                x = x - 5; /* after break */
            }
            x = x + i;
        }
        goto done;
        x = x * 7; /* after goto */
    done:
        return x;
    }
    """)


def test_after_jump_excludes_the_rest_of_the_block_after_each_jump():
    """The code of the block after return, continue, break and goto is
    excluded, proven, and the lines that hold a jump or a label are not."""
    lines, branches = _excluded(JUMPS)
    assert lines == {(_line(JUMPS, f"after {jump}"), "after_jump", "proven")
                     for jump in ("return", "continue", "break", "goto")}
    assert branches == set()


def test_after_jump_ends_before_a_label_at_any_depth_and_before_a_directive():
    """A later statement that holds a label, nested or a case label inside a
    loop as in Duff's device, ends the region before it, and so does a
    preprocessor directive."""
    data = _source("""\
        int nested(int x) {
            if (x > 0) goto again;
            return x;
            x = x + 1; /* dead */
            {
                x = x - 1;
            again:
                x = x * 2;
            }
            return x;
        }
        int duff(int n) {
            int s = 0;
            switch (n % 2) {
            case 0:
                do {
                    s = s + 2;
                    break;
                    s = s + 9; /* dead too */
            case 1:
                    s = s + 1;
                } while (0);
            }
            return s;
        }
        int directive(int x) {
            return x;
            x = x + 3; /* dead before the directive */
        #define LATER 1
            x = x + LATER;
            return x;
        }
        """)
    lines, _ = _excluded(data)
    assert lines == {(_line(data, "/* dead */"), "after_jump", "proven"),
                     (_line(data, "dead too"), "after_jump", "proven"),
                     (_line(data, "dead before the directive"), "after_jump", "proven")}


def test_after_jump_does_not_fire_for_a_jump_inside_a_preprocessor_region():
    """With the fast path's return inside #ifdef, the #else group is the
    live path when the macro is unset: nothing of it is excluded."""
    data = _source("""\
        int fast(int x) {
        #ifdef HAVE_X
            return x + 10;
            x = x + 1;
        #else
            x = x + 20;
        #endif
            return x;
        }
        """)
    assert _excluded(data) == (set(), set())


def test_a_line_that_also_holds_the_jump_is_not_excluded():
    """Only lines wholly inside the region are excluded: a line that holds
    the return and a later statement runs."""
    data = _source("""\
        int one_line(int x) {
            if (x > 0) {
                return x + 1; x = 0;
                x = x - 2; /* wholly after */
            }
            return x;
        }
        """)
    lines, _ = _excluded(data)
    assert lines == {(_line(data, "wholly after"), "after_jump", "proven")}


def test_constant_branch_takes_0_1_and_their_negation():
    """The dead side of if (0), if (!1), the else of if (1) and if (!0), and
    the body of while (0) and of a for loop with the condition 0. while (1)
    and do while (0) have no dead side."""
    data = _source("""\
        int constant(int x) {
            if (0) {
                x = x + 1; /* if 0 */
            }
            if (!1) {
                x = x + 2; /* if not 1 */
            }
            if (1) {
                x = x + 3;
            } else {
                x = x + 4; /* else of if 1 */
            }
            if (!0) {
                x = x + 5;
            } else {
                x = x + 6; /* else of if not 0 */
            }
            while (0) {
                x = x * 7; /* while 0 */
            }
            for (; 0;) {
                x = x - 8; /* for 0 */
            }
            while (1) {
                if (x > 9) break;
                x = x + 9;
            }
            do {
                x = x + 10;
            } while (0);
            return x;
        }
        """)
    lines, branches = _excluded(data)
    markers = ("if 0", "if not 1", "else of if 1", "else of if not 0", "while 0", "for 0")
    assert lines == {(_line(data, marker), "constant_branch", "proven") for marker in markers}
    assert branches == set()


def test_constant_branch_does_not_fire_through_a_macro_a_region_or_a_label():
    """A macro, a literal other than 0 and 1, a construct in a preprocessor
    conditional region and one that holds a label of any kind give
    nothing."""
    data = _source("""\
        #define DEBUG 0
        int not_constant(int x) {
            if (DEBUG) {
                x = x + 1;
            }
            if (0x0) {
                x = x + 2;
            }
            if ((0)) {
                x = x + 3;
            }
        #ifndef NDEBUG
            if (0) {
                x = x + 4;
            }
        #endif
            if (x > 5) goto inside;
            while (0) {
            inside:
                x = x * 2;
            }
            switch (x) {
            case 1:
                if (0) {
            case 2:
                    x = x + 6;
                }
            }
            return x;
        }
        """)
    assert _excluded(data) == (set(), set())


def test_a_project_macro_ends_after_jump_and_gives_constant_branch_nothing():
    """tree-sitter-c reads the source before preprocessing, so a project
    macro may hide a label: after_jump ends before a statement that invokes
    one, and constant_branch gives nothing for a construct that holds one."""
    data = _source("""\
        #define RESUME(n) case n:
        #define MARK(l) l:
        int step(int state, int *x) {
            switch (state) {
            case 0:
                *x = 1;
                return 1;
                *x = 9; /* dead */
                RESUME(1)
                *x = 2;
                return 2;
            }
            return 0;
        }
        int jump(int x) {
            if (x) goto inside;
            while (0) {
                MARK(inside)
                x = x + 5;
            }
            return x;
        }
        """)
    assert _excluded(data, macros={"RESUME", "MARK"}) == (
        {(_line(data, "/* dead */"), "after_jump", "proven")}, set())


ENUM = _source("""\
    enum shade { LIGHT, DARK, GREY };
    int shade_value(enum shade s) {
        switch (s) {
        case LIGHT:
            return 1;
        case DARK:
            return 2;
        case GREY:
            return 3;
        default:
            return 0; /* default body */
        }
    }
    """)
SHADES = (frozenset({"LIGHT", "DARK", "GREY"}),)


def test_enum_default_counts_one_branch_entering_the_default_body():
    """A lone default after a case that ends in a jump, in a switch whose
    labels name every constant of the enumeration: the default body's lines
    and a count of 1 on the switch line entering them, likely."""
    body = _line(ENUM, "default body")
    assert _excluded(ENUM, SHADES) == (
        {(body, "enum_default", "likely")},
        {(_line(ENUM, "switch (s)"), "enum_default", "likely", 1, (body,))})


@pytest.mark.parametrize("change", [
    ("        return 3;\n", "        s = LIGHT;\n"),
    ("    case GREY:\n", "    case GREY:\n    case 7:\n"),
    ("    default:\n", "    case 9:\n    default:\n"),
    ("    case GREY:\n        return 3;\n", ""),
])
def test_enum_default_needs_a_lone_default_no_fall_through_and_every_constant(change):
    """A case before default that falls through, a label that is no
    constant, a default grouped with another label, and a missing constant
    each leave the switch counted."""
    data = ENUM.replace(change[0].encode(), change[1].encode())
    assert data != ENUM
    assert _excluded(data, SHADES) == (set(), set())


@pytest.mark.parametrize("included", [b'"shade.h"', b"<shade.h>"])
def test_the_project_headers_give_their_enumerations_and_macros(tmp_path, included):
    """The enumerations and the macros of the target and of the project
    headers it includes, by a quoted or an angle-bracket name, directly or
    through another project header, count for the rules. A system header
    does not."""
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "shade.h").write_text(
        "#include <base.h>\nenum shade { LIGHT, DARK, GREY };\n#define MARK(l) l:\n",
        encoding="utf-8")
    (tmp_path / "include" / "base.h").write_text(
        "enum base { ONE, TWO };\n#define RESUME(n) case n:\n", encoding="utf-8")
    target = tmp_path / "src" / "shade.c"
    target.parent.mkdir()
    target.write_bytes(b"#include <stdlib.h>\n#include " + included + b"\n#define OWN 1\n"
                       + ENUM.split(b"\n", 1)[1])
    found = _exclusions.declarations(tmp_path, target)
    assert set(found.enumerations) == {frozenset({"LIGHT", "DARK", "GREY"}),
                                       frozenset({"ONE", "TWO"})}
    assert found.macros == {"MARK", "RESUME", "OWN"}


def test_abort_guard_counts_its_branch_only_without_and_or_or_a_conditional():
    """A block whose only statement calls abort, assert(0) or
    __builtin_unreachable: its lines, and a count of 1 on its condition line
    unless the condition holds && or || or ?:. A guard on its condition's
    line excludes no line."""
    data = _source("""\
        #include <assert.h>
        #include <stdlib.h>
        int guarded(int x, int y) {
            if (x < 0) {
                abort(); /* braced */
            }
            if (x > 1000 && y > 0) {
                assert(0); /* with and */
            }
            if (y < 0) abort();
            if (x == 7) {
                return 1;
            } else {
                __builtin_unreachable(); /* else side */
            }
        }
        """)
    braced, anded = _line(data, "braced"), _line(data, "with and")
    one_line, otherwise = _line(data, "if (y < 0)"), _line(data, "else side")
    assert _excluded(data) == (
        {(braced, "abort_guard", "likely"), (anded, "abort_guard", "likely"),
         (otherwise, "abort_guard", "likely")},
        {(braced - 1, "abort_guard", "likely", 1, (braced,)),
         (one_line, "abort_guard", "likely", 1, ()),
         (_line(data, "if (x == 7)"), "abort_guard", "likely", 1, (otherwise,))})


#: objdump -d -r text of an original copy and two clones that call a static
#: function at the same displacement from different places.
DISASSEMBLY = """\
0000000000000130 <mull_f_original>:
 130:\tpush   %rax
 131:\tcall   40 <helper>
 136:\tret

0000000000000140 <cxx_add_to_sub:/p/f.c:2:3:2:4>:
 140:\tpush   %rax
 141:\tcall   50 <other>
 146:\tret

0000000000000150 <cxx_sub_to_add:/p/f.c:2:5:2:6>:
 150:\tpush   %rax
 151:\tcall   40 <helper>
 156:\tret
 157:\tnop

0000000000000160 <f>:
 160:\tlea    -0x30(%rip),%rax        # 140 <cxx_add_to_sub:/p/f.c:2:3:2:4>
 167:\tlea    -0x27(%rip),%rcx        # 150 <cxx_sub_to_add:/p/f.c:2:5:2:6>
 16e:\tret
"""


def test_the_comparison_reads_call_targets_not_their_bytes():
    """A clone that calls another static function than its original copy is
    not equivalent, whatever its bytes. A clone that calls the same one from
    another place is, its padding left aside by the symbol's size."""
    sizes = {"mull_f_original": (0x130, 7), "cxx_add_to_sub:/p/f.c:2:3:2:4": (0x140, 7),
             "cxx_sub_to_add:/p/f.c:2:5:2:6": (0x150, 7), "f": (0x160, 15)}
    clones = {"cxx_add_to_sub:/p/f.c:2:3:2:4", "cxx_sub_to_add:/p/f.c:2:5:2:6"}
    assert _exclusions.equivalent_clones(DISASSEMBLY, sizes, clones) == {
        "cxx_sub_to_add:/p/f.c:2:5:2:6"}


def test_on_macos_the_listing_is_unsupported(tmp_path, monkeypatch):
    """On macOS the C adapter's listing reports unsupported, with unknown
    items."""
    from langadapter.c.adapter import CAdapter

    monkeypatch.setattr(_toolchain, "system", lambda: "macos")
    (tmp_path / "f.c").write_bytes(JUMPS)
    context = la.ProjectContext(str(tmp_path), la.Interpreter(path=__file__))
    listed = CAdapter(context).tests.excluded_items(ExcludedItemsRequest("f.c"))
    assert (listed.outcome, listed.reason) == (
        la.Outcome.UNSUPPORTED,
        "the C adapter lists no excluded items on macOS in this version")
    assert (listed.lines, listed.branches, listed.mutants) == (None, None, None)


def _project(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "fixture.c").write_bytes(_source(text))
    return root


def _listed(adapter, catalogues=(Catalogue(),)):
    listed = adapter.tests.excluded_items(ExcludedItemsRequest(
        "fixture.c", engine=_mull.ENGINE, catalogues=catalogues))
    assert listed.outcome is la.Outcome.COMPLETED, listed.reason
    return listed


def _measured(adapter, suite):
    with adapter.mutations.open_session(_mull.ENGINE) as session:
        run = session.run(MutationRequest(target="fixture.c", suite=suite))
    assert run.outcome is la.Outcome.COMPLETED, run.reason
    return {mutant.engine_id: mutant for mutant in run.mutants}


def _covered(adapter, suite):
    run = adapter.tests.run_suite(SuiteRunRequest(suite, timeout_s=120,
                                                  coverage_target="fixture.c"))
    assert run.outcome is la.Outcome.COMPLETED, run.reason
    assert run.coverage is not None
    return run.coverage


@needs_gcc
def test_the_listing_without_an_engine_gives_lines_and_branches(project, adapter, tmp_path):
    """Without an engine the listing runs no test and builds nothing: its
    lines and branches, and no mutants."""
    root = _project(tmp_path, JUMPS.decode() + ENUM.decode().replace("enum shade", "enum tone"))
    listed = adapter(root).tests.excluded_items(ExcludedItemsRequest("fixture.c"))
    assert listed.outcome is la.Outcome.COMPLETED, listed.reason
    assert (listed.target, listed.mutants) == ("fixture.c", None)
    assert {item.rule for item in listed.lines} == {"after_jump", "enum_default"}
    assert [(item.rule, item.count) for item in listed.branches] == [("enum_default", 1)]


@needs_mull
def test_the_object_reader_gives_the_dry_runs_mutants(project, adapter, suite):
    """The mutants read from the object's .mull_mutants sections are those
    the measurement's dry run lists, ids and keys alike, for the default
    group and a named set."""
    from test_runs import CLAMP_TESTS

    root = project("calc_make")
    c = adapter(root)
    data = (root / "src" / "calc.c").read_bytes()
    build = c._target_build("src/calc.c")
    for catalogue in (Catalogue(), Catalogue(name="all")):
        with c.mutations.open_session(_mull.ENGINE) as session:
            run = session.run(MutationRequest(target="src/calc.c", suite=suite(CLAMP_TESTS),
                                              catalogue=catalogue))
        assert run.outcome is la.Outcome.COMPLETED, run.reason
        mutants, _ = _exclusions.object_mutants(c, build, c._mull_tool(), catalogue, data,
                                                root.parent / f"listing-{catalogue.kind}")
        assert {(m.engine_id, m.key(data, "src/calc.c")) for m in mutants} == {
            (m.engine_id, m.key) for m in run.mutants}


DEAD_LOOPS = """\
int dead_loops(int x) {
    while (0) {
        x = x * 7; /* while 0 */
    }
    for (; 0;) {
        x = x - 3; /* for 0 */
    }
    return x + 1;
}

int entered_loop(int x) {
    if (x > 5) {
        goto inside;
    }
    while (0) {
    inside:
        x = x * 2; /* entered */
    }
    return x;
}

#define MARK(l) l:
int marked(int x) {
    if (x > 5) {
        goto inside;
    }
    while (0) {
        MARK(inside)
        x = x * 3; /* the macro's label */
    }
    return x;
}
"""
DEAD_LOOPS_TESTS = """\
#include "utest.h"
int dead_loops(int x);
int entered_loop(int x);
int marked(int x);

UTEST(loops, dead) {
    ASSERT_EQ(3, dead_loops(2));
    ASSERT_EQ(6, dead_loops(5));
}

UTEST(loops, entered) {
    ASSERT_EQ(12, entered_loop(6));
    ASSERT_EQ(1, entered_loop(1));
    ASSERT_EQ(18, marked(6));
    ASSERT_EQ(1, marked(1));
}

UTEST_MAIN()
"""


@needs_mull
def test_falsification_of_constant_branch_and_on_unreachable_line(adapter, suite, tmp_path):
    """The mutants in a while (0) body and in the body of a for loop with
    the condition 0, in a function the suite runs, are excluded and end not
    killed, and gcov lists no excluded line. A while (0) body that a goto
    enters, through a label or a project macro that hides one, is not
    excluded, and a test kills its mutant."""
    root = _project(tmp_path, DEAD_LOOPS)
    data = (root / "fixture.c").read_bytes()
    c = adapter(root, c_flags="-O2")
    listed = _listed(c)
    dead = {_line(data, "while 0"), _line(data, "for 0")}
    assert {(item.line, item.rule) for item in listed.lines} == {
        (line, "constant_branch") for line in dead}
    excluded = {item.mutant_id: item.rule for item in listed.mutants[Catalogue()]}
    measured = _measured(c, suite(DEAD_LOOPS_TESTS))
    assert {mutant_id: rule for mutant_id, rule in excluded.items()
            if int(mutant_id.split(":")[1]) in dead} == excluded
    assert excluded and set(excluded.values()) == {"on_unreachable_line"}
    assert not [m for m in excluded if measured[m].status in DETECTED_STATUSES]
    coverage = _covered(c, suite(DEAD_LOOPS_TESTS))
    assert not dead & set(coverage.statements)
    for marker in ("/* entered */", "/* the macro's label */"):
        entered = _line(data, marker)
        assert entered in coverage.covered, marker
        control = [m for m in measured.values() if m.key.line == entered]
        assert control and all(m.engine_id not in excluded for m in control), marker
        assert any(m.status == KILLED_STATUS for m in control), marker


AFTER_JUMPS = JUMPS.decode() + """\
int fast(int x) {
#ifdef HAVE_X
    return x + 10;
#else
    x = x + 20; /* the else group */
#endif
    return x;
}

int nested(int x) {
    if (x > 0) goto again;
    return x;
    {
    again:
        x = x * 2; /* the nested label */
    }
    return x;
}

int duff(int n) {
    int s = 0;
    switch (n % 2) {
    case 0:
        do {
            s = s + 2;
            break;
    case 1:
            s = s + 1; /* the case in the loop */
        } while (0);
    }
    return s;
}

int one_line(int x) {
    if (x > 0) {
        return x + 1; x = 0; /* the jump's own line */
    }
    return x;
}

#define RESUME(n) case n:
int resume(int state, int x) {
    switch (state) {
    case 0:
        x = x + 1;
        return x;
        RESUME(1)
        x = x + 2; /* the macro's case */
    }
    return x;
}
"""
AFTER_JUMPS_TESTS = """\
#include "utest.h"
int jumps(int x);
int fast(int x);
int nested(int x);
int duff(int n);
int one_line(int x);
int resume(int state, int x);

UTEST(after, jumps) {
    ASSERT_EQ(103, jumps(103));
    ASSERT_EQ(5, jumps(5));
}

UTEST(after, controls) {
    ASSERT_EQ(21, fast(1));
    ASSERT_EQ(6, nested(3));
    ASSERT_EQ(-1, nested(-1));
    ASSERT_EQ(2, duff(4));
    ASSERT_EQ(1, duff(5));
    ASSERT_EQ(2, one_line(1));
    ASSERT_EQ(-4, one_line(-4));
    ASSERT_EQ(4, resume(0, 3));
    ASSERT_EQ(5, resume(1, 3));
}

UTEST_MAIN()
"""


@needs_mull
def test_falsification_of_after_jump(adapter, suite, tmp_path):
    """The code after each of the four jumps is excluded, and no measurement
    covers an excluded line or kills an excluded mutant. The controls are
    reachable code after a jump that GCC emits, gcov lists and Mull mutates:
    the #else group of a return inside #ifdef, a nested goto label, a case
    label inside a loop, a project macro that hides a case label, and the
    line that holds the jump. Each stays counted, is covered, and has a
    mutant a test kills."""
    root = _project(tmp_path, AFTER_JUMPS)
    data = (root / "fixture.c").read_bytes()
    c = adapter(root, c_flags="-O2")
    listed = _listed(c)
    dead = {_line(data, f"after {jump}") for jump in ("return", "continue", "break", "goto")}
    assert {(item.line, item.rule) for item in listed.lines} == {
        (line, "after_jump") for line in dead}
    coverage = _covered(c, suite(AFTER_JUMPS_TESTS))
    assert not dead & set(coverage.covered)
    remaining = coverage.excluding(listed)
    assert remaining.reached == ()
    excluded = {item.mutant_id for item in listed.mutants[Catalogue()]}
    measured = _measured(c, suite(AFTER_JUMPS_TESTS))
    assert not [m for m in excluded if measured[m].status in DETECTED_STATUSES]
    for marker in ("the else group", "the nested label", "the case in the loop",
                   "the macro's case", "the jump's own line"):
        line = _line(data, marker)
        assert line in remaining.remaining.statements and line in coverage.covered, marker
        control = [m for m in measured.values() if m.key.line == line]
        assert control and not [m for m in control if m.engine_id in excluded], marker
        assert any(m.status == KILLED_STATUS for m in control), marker


EQUIVALENT = """\
__attribute__((noinline)) static int helper(int x) {
    return x * 3 + 1;
}

int always(int x) {
    if (x > 1 || 1) x = x + 13; /* always */
    return x;
}

int calls(int x) {
    int y = helper(x);
    if (y > 1 || 1) y = y + 2; /* calls */
    return y;
}

int looped(int x) {
    while (0) {
        x = x * 7; /* looped */
    }
    return x + 3;
}
"""
EQUIVALENT_TESTS = """\
#include "utest.h"
int always(int x);
int calls(int x);
int looped(int x);

UTEST(equivalent, values) {
    ASSERT_EQ(14, always(1));
    ASSERT_EQ(15, always(2));
    ASSERT_EQ(6, calls(1));
    ASSERT_EQ(9, calls(2));
    ASSERT_EQ(4, looped(1));
}

UTEST_MAIN()
"""


@needs_mull
def test_falsification_of_compiler_equivalent(adapter, suite, tmp_path):
    """At -O2 the mutants of x > 1 in x > 1 || 1 compile to the original
    copy's code, also where the function calls a static function at another
    displacement, and each survives a suite that kills every other mutant of
    its line. The while (0) body's mutant carries on_unreachable_line, the
    first rule. At -O0 the rule lists none."""
    root = _project(tmp_path, EQUIVALENT)
    data = (root / "fixture.c").read_bytes()
    optimized = _listed(adapter(root, c_flags="-O2"))
    rules = {(int(item.mutant_id.split(":")[1]), item.mutant_id.split(":")[0], item.rule)
             for item in optimized.mutants[Catalogue()]}
    always, calls, looped = (_line(data, f"/* {marker} */")
                             for marker in ("always", "calls", "looped"))
    assert rules == {
        (always, "cxx_gt_to_le", "compiler_equivalent"),
        (always, "cxx_gt_to_ge", "compiler_equivalent"),
        (calls, "cxx_gt_to_le", "compiler_equivalent"),
        (calls, "cxx_gt_to_ge", "compiler_equivalent"),
        (looped, "cxx_mul_to_div", "on_unreachable_line")}
    measured = _measured(adapter(root, c_flags="-O2"), suite(EQUIVALENT_TESTS))
    equivalent = {item.mutant_id for item in optimized.mutants[Catalogue()]
                  if item.rule == "compiler_equivalent"}
    for mutant_id in equivalent:
        assert measured[mutant_id].status == SURVIVED_STATUS, mutant_id
        line = int(mutant_id.split(":")[1])
        others = [m for m in measured.values() if m.key.line == line
                  and m.engine_id not in equivalent]
        assert others and all(m.status == KILLED_STATUS for m in others), line
    unoptimized = _listed(adapter(root, c_flags="-O0"))
    assert {item.rule for item in unoptimized.mutants[Catalogue()]} == {"on_unreachable_line"}


LIKELY = ENUM.decode() + """\
#include <stdlib.h>
int checked(int x) {
    if (x < 0) {
        abort(); /* guard */
    }
    return x * 2;
}
"""
LIKELY_TESTS = """\
#include <setjmp.h>
#include "utest.h"
enum shade { LIGHT, DARK, GREY };
int shade_value(enum shade s);
int checked(int x);

/* The test program's own abort returns to the test, which then passes, so
   the run keeps its counters. A test that ends the process instead counts
   as a crash, and its counters leave the coverage. */
static jmp_buf guarded;
void abort(void) {
    longjmp(guarded, 1);
}

UTEST(likely, cast) {
    ASSERT_EQ(1, shade_value(LIGHT));
    ASSERT_EQ(2, shade_value(DARK));
    ASSERT_EQ(0, shade_value((enum shade)7));
}

UTEST(likely, guard) {
    ASSERT_EQ(4, checked(2));
    if (setjmp(guarded) == 0) {
        checked(-1);
    }
}

UTEST_MAIN()
"""


@needs_gcc
def test_the_likely_rules_are_reached_by_a_test(adapter, suite, tmp_path):
    """A default reached by a cast shows its count and its line reached,
    while the switch line's untaken case is still missing. A guard reached
    through the test program's own abort, which returns to the test by
    longjmp, shows its line and count reached."""
    root = _project(tmp_path, LIKELY)
    data = (root / "fixture.c").read_bytes()
    c = adapter(root)
    listed = c.tests.excluded_items(ExcludedItemsRequest("fixture.c"))
    assert listed.outcome is la.Outcome.COMPLETED, listed.reason
    coverage = _covered(c, suite(LIKELY_TESTS))
    remaining = coverage.excluding(listed)
    switch, body, guard = (_line(data, marker)
                           for marker in ("switch (s)", "default body", "guard"))
    reached = {(item.line, item.rule, getattr(item, "count", None))
               for item in remaining.reached}
    assert reached == {(body, "enum_default", None), (switch, "enum_default", 1),
                       (guard, "abort_guard", None), (guard - 1, "abort_guard", 1)}
    assert f"{switch}->1 of 4 branches untaken" in _gcov.missed_branch_texts(
        remaining.remaining)
