"""Excluded items: their types, the test operation that lists them, their
application to a coverage observation and the coverage matrix reader."""
import subprocess
import sys
import pytest

import langadapter as lb
from langadapter.c import _gcov
from langadapter.java import _jacoco
from langadapter.mutation import Catalogue, MutantKey
from langadapter.outcomes import FileIdentity
from langadapter.python import _runs
from langadapter.runs import CoverageObservation
from langadapter.suites import BranchItem

TARGET = FileIdentity("calc.py", "0" * 64)


def line(number, rule="after_jump", certainty="proven"):
    return lb.ExcludedLine(number, rule, certainty)


def exact(source, destination, rule="constant_branch"):
    return lb.ExcludedBranch(source, rule, "proven", branch=BranchItem("calc.py", source, destination))


def counted(number, count=1, enters=(), rule="enum_default"):
    return lb.ExcludedBranch(number, rule, "likely", count=count, enters=enters)


def items(lines=(), branches=(), target="calc.py"):
    return lb.ExcludedItems(lb.Outcome.COMPLETED, target, lines=lines, branches=branches)


def observation(statements, covered, branches=(), taken=(), traced=None):
    return CoverageObservation(TARGET, tuple(statements), tuple(covered),
                               tuple(BranchItem("calc.py", s, d) for s, d in branches),
                               tuple(BranchItem("calc.py", s, d) for s, d in taken), traced)


# The item types and the request


@pytest.mark.parametrize("make, field", [
    (lambda: lb.ExcludedLine(0, "after_jump", "proven"), "line"),
    (lambda: lb.ExcludedLine(True, "after_jump", "proven"), "line"),
    (lambda: lb.ExcludedLine(3, "", "proven"), "rule"),
    (lambda: lb.ExcludedLine(3, "after_jump", " "), "certainty"),
    (lambda: lb.ExcludedBranch(3, "enum_default", "likely"), "branch"),
    (lambda: lb.ExcludedBranch(3, "enum_default", "likely", branch=BranchItem("calc.py", 3, 4),
                               count=1), "branch"),
    (lambda: lb.ExcludedBranch(3, "constant_branch", "proven", branch=BranchItem("calc.py", 4, 5)),
     "branch"),
    (lambda: lb.ExcludedBranch(3, "constant_branch", "proven", branch=BranchItem("calc.py", 3, 5),
                               enters=(4,)), "enters"),
    (lambda: lb.ExcludedBranch(3, "enum_default", "likely", count=0), "count"),
    (lambda: lb.ExcludedBranch(3, "enum_default", "likely", count=1, enters=(0,)), "enters"),
    (lambda: lb.ExcludedMutant(("calc.py",), "id", "on_unreachable_line", "proven"), "key"),
    (lambda: lb.ExcludedMutant(MutantKey("calc.py", "op", 0, 3, 4, None), "", "on_unreachable_line",
                               "proven"), "mutant_id"),
    (lambda: lb.ExcludedItems("completed", "calc.py", lines=(), branches=()), "outcome"),
    (lambda: lb.ExcludedItems(lb.Outcome.COMPLETED, "calc.py", branches=()), "lines"),
    (lambda: lb.ExcludedItems(lb.Outcome.COMPLETED, "calc.py", lines=(3,), branches=()), "lines"),
    (lambda: items(branches=(counted(3), counted(3, rule="abort_guard"))), "branches"),
])
def test_an_invalid_item_is_refused_by_its_field(make, field):
    with pytest.raises(lb.InvalidRequest) as refused:
        make()
    assert refused.value.field == field


@pytest.mark.parametrize("request_, field", [
    (lb.ExcludedItemsRequest(""), "target"),
    (lb.ExcludedItemsRequest("calc.py", catalogues=(Catalogue(),)), "catalogues"),
    (lb.ExcludedItemsRequest("calc.py", engine="cosmic_ray"), "catalogues"),
    (lb.ExcludedItemsRequest("calc.py", engine="cosmic_ray", catalogues=("full",)), "catalogues"),
    (lb.ExcludedItemsRequest("calc.py", engine="cosmic_ray", catalogues=(Catalogue(), Catalogue())),
     "catalogues"),
])
def test_an_invalid_request_is_refused_by_its_field(request_, field):
    with pytest.raises(lb.InvalidRequest) as refused:
        request_.validate()
    assert refused.value.field == field


def test_a_consumer_builds_items_under_its_own_rule_names():
    """A model's marks are exclusions too: the types take any rule and
    certainty, and only a completed result needs its lines and branches."""
    built = lb.ExcludedItems(lb.Outcome.COMPLETED, "calc.py",
                             lines=(lb.ExcludedLine(4, "model_mark", "marked"),), branches=())
    assert built.reason == "" and built.identity is None and built.mutants is None
    unknown = lb.ExcludedItems(lb.Outcome.UNSUPPORTED, "calc.py", "no listing")
    assert unknown.lines is None and unknown.branches is None


# The application


def test_the_values_over_the_remaining_items():
    observed = observation(range(1, 11), (1, 2, 3, 4, 5, 6, 7, 8))
    result = observed.excluding(items(lines=(line(9), line(10))))
    assert result.remaining.line_percent == 100.0
    assert observed.line_percent == 80.0
    assert result.reached == ()


def test_a_reached_line_stays_among_the_remaining_items():
    observed = observation((1, 2, 3), (1, 2))
    mark = line(2, "main_guard", "likely")
    result = observed.excluding(items(lines=(mark,)))
    assert result.reached == (mark,)
    assert result.remaining.statements == (1, 2, 3) and result.remaining.covered == (1, 2)


def test_exact_branches_and_the_branches_leaving_a_dead_line():
    observed = observation((1, 2, 3, 5), (1, 2), branches=((1, 2), (1, 5), (3, 5), (3, -1), (2, 3)),
                           taken=((1, 2),), traced=(1, 2, 7))
    taken_mark, untaken_mark = exact(1, 2), exact(1, 5)
    result = observed.excluding(items(lines=(line(3),), branches=(taken_mark, untaken_mark)))
    remaining = result.remaining
    assert remaining.statements == (1, 2, 5)
    assert [(b.source, b.destination) for b in remaining.branches] == [(1, 2), (2, 3)]
    assert [(b.source, b.destination) for b in remaining.taken] == [(1, 2)]
    assert result.reached == (taken_mark,)
    assert remaining.traced_lines == (1, 2, 7) and remaining.target == TARGET


def test_items_the_observation_does_not_list_are_ignored():
    observed = observation((1, 2), (1,), branches=((1, 2),))
    result = observed.excluding(items(lines=(line(8),), branches=(exact(8, 9),)))
    assert result.remaining == observed and result.reached == ()


def switch(taken_ordinals, covered_default):
    """A C switch on line 10 with 3 cases and a lone default whose body is
    line 14, 4 branches by gcov's ordinals, the default's not named."""
    statements = (10, 11, 12, 13, 14)
    covered = (10, 11, 12, 13) + ((14,) if covered_default else ())
    return observation(statements, covered, branches=[(10, o) for o in range(4)],
                       taken=[(10, o) for o in taken_ordinals])


def test_a_count_reached_through_the_line_it_enters_removes_nothing():
    """A test reaches the default by a cast and two cases, and the third
    case stays untaken and missing."""
    count = counted(10, enters=(14,))
    result = switch((0, 1, 3), covered_default=True).excluding(
        items(lines=(line(14, "enum_default", "likely"),), branches=(count,)))
    remaining = result.remaining
    assert len(remaining.branches) == 4 and len(remaining.taken) == 3
    assert [b.destination for b in remaining.missing_branches()] == [2]
    assert count in result.reached


def test_a_count_not_reached_removes_an_untaken_branch_of_its_line():
    result = switch((0, 1), covered_default=False).excluding(items(branches=(counted(10, enters=(14,)),)))
    remaining = result.remaining
    assert [b.destination for b in remaining.branches] == [0, 1, 2]
    assert len(remaining.taken) == 2 and result.reached == ()


def test_a_count_with_more_taken_than_it_leaves_is_reached():
    count = counted(10)
    result = switch((0, 1, 2, 3), covered_default=False).excluding(items(branches=(count,)))
    assert len(result.remaining.branches) == 4 and result.reached == (count,)


def test_a_count_above_its_lines_branches_with_nothing_taken_is_not_reached():
    observed = observation((5, 6), (5,), branches=((5, 0), (5, 1)))
    result = observed.excluding(items(branches=(counted(5, count=3),)))
    assert result.remaining.branches == () and result.reached == ()
    bare = observation((5,), ()).excluding(items(branches=(counted(5, count=2),)))
    assert bare.remaining.branches == () and bare.reached == ()


def test_a_consumers_exact_branch_on_a_counted_line():
    """A model's mark names the shown untaken branch of a line the listing
    counts. The mark may name the branch the count stands for, so the count
    drops to 0 and the line reads 2 of 3 taken, which hides no reachable
    branch."""
    mark = lb.ExcludedBranch(10, "model_mark", "marked", branch=BranchItem("calc.py", 10, 2))
    result = switch((0, 1), covered_default=False).excluding(
        items(branches=(counted(10, enters=(14,)), mark)))
    remaining = result.remaining
    assert [b.destination for b in remaining.branches] == [0, 1, 3]
    assert len(remaining.taken) == 2 and result.reached == ()
    two = switch((0,), covered_default=False).excluding(
        items(branches=(counted(10, count=2, enters=(14,)), mark)))
    assert [b.destination for b in two.remaining.branches] == [0, 1]


def test_the_application_reads_no_rule_name_or_certainty():
    observed = observation((1, 2, 3), (1, 2))
    mark = lb.ExcludedLine(3, "model_mark", "marked")
    result = observed.excluding(items(lines=(mark,)))
    assert result.remaining.statements == (1, 2) and result.remaining.line_percent == 100.0
    marked = lb.ExcludedBranch(10, "model_mark", "marked", count=1, enters=(14,))
    listed = counted(10, enters=(14,))
    for taken, covered_default in (((0, 1), False), ((0, 1, 3), True)):
        assert (switch(taken, covered_default).excluding(items(branches=(marked,))).remaining
                == switch(taken, covered_default).excluding(items(branches=(listed,))).remaining)


def test_the_application_refuses_another_target_and_unknown_items():
    observed = observation((1,), (1,))
    with pytest.raises(lb.InvalidRequest, match="other.py"):
        observed.excluding(items(target="other.py"))
    with pytest.raises(lb.InvalidRequest, match="unsupported"):
        observed.excluding(lb.ExcludedItems(lb.Outcome.UNSUPPORTED, "calc.py", "no listing"))
    with pytest.raises(lb.InvalidRequest):
        observed.excluding(observed)


# The coverage matrix reader


def python_observation():
    entry = {"missing_lines": [4], "executed_branches": [[2, 6], [6, -1]], "missing_branches": [[2, 4]]}
    return _runs.coverage_observation(TARGET, entry, (1, 2, 6), (1, 2, 3, 6))


def java_observation(tmp_path):
    source = tmp_path / "Calc.java"
    source.write_text("class Calc {}\n", encoding="utf-8")
    return _jacoco.observation(["3:1:2:0", "5:0:0:", "7:1:3:0,2"], source, str(tmp_path))


def c_observation(tmp_path):
    source = tmp_path / "calc.c"
    source.write_text("int f(void) { return 1; }\n", encoding="utf-8")
    counts = _gcov.Counts(lines={4: 2, 2: 1, 6: 0}, branches={4: (1, 0), 2: (0, 3, 1)}, functions=())
    return _gcov.observation(counts, source, tmp_path)


@pytest.mark.parametrize("make", ["python", "java", "c"])
def test_a_matrix_reads_back_to_its_observation(tmp_path, make):
    original = {"python": lambda: python_observation(), "java": lambda: java_observation(tmp_path),
                "c": lambda: c_observation(tmp_path)}[make]()
    read = CoverageObservation.from_coverage_matrix(original.to_coverage_matrix(), original.target)
    assert read == CoverageObservation(original.target, original.statements, original.covered,
                                       original.branches, original.taken)
    assert read.traced_lines is None


def test_a_stamped_matrix_reads_as_the_unstamped_one():
    original = python_observation()
    matrix = original.to_coverage_matrix()
    stamped = {**matrix, "target_file": "src/renamed.py", "suite_sha256": "1" * 64, "suite": "t.py"}
    assert (CoverageObservation.from_coverage_matrix(stamped, TARGET)
            == CoverageObservation.from_coverage_matrix(matrix, TARGET))


@pytest.mark.parametrize("change, field, words", [
    ({"schema_version": 2}, "schema_version", ("2", "1")),
    ({"schema_version": None}, "schema_version", ("None", "1")),
    ({"schema_version": True}, "schema_version", ("True", "1")),
    ({"lines": None}, "lines", ()),
    ({"branches": {"from": 2}}, "branches", ()),
    ({"lines": [{"line": "2", "status": "covered"}]}, "lines.line", ()),
    ({"lines": [{"line": 2, "status": "taken"}]}, "lines.status", ()),
    ({"lines": [3]}, "lines", ()),
    ({"branches": [{"from": 2, "status": "taken"}]}, "branches.to", ()),
    ({"branches": [{"from": 2, "to": 4, "status": "covered"}]}, "branches.status", ()),
])
def test_a_malformed_matrix_is_refused_by_its_field(change, field, words):
    matrix = {**python_observation().to_coverage_matrix(), **change}
    with pytest.raises(lb.InvalidRequest) as refused:
        CoverageObservation.from_coverage_matrix(matrix, TARGET)
    assert refused.value.field == field
    for word in words:
        assert word in refused.value.message


def test_a_summary_file_without_lists_is_refused():
    """Testuary's summary files of schema 1 hold a target_file and no lists."""
    summary = {"schema_version": 1, "target_file": "calc.py", "covered_lines": [1, 2]}
    with pytest.raises(lb.InvalidRequest) as refused:
        CoverageObservation.from_coverage_matrix(summary, TARGET)
    assert refused.value.field == "lines"
    del summary["schema_version"]
    with pytest.raises(lb.InvalidRequest) as refused:
        CoverageObservation.from_coverage_matrix(summary, TARGET)
    assert refused.value.field == "schema_version"
    with pytest.raises(lb.InvalidRequest) as refused:
        CoverageObservation.from_coverage_matrix(python_observation().to_coverage_matrix(), "calc.py")
    assert refused.value.field == "target"


# The test operation


class Partial(lb.LangAdapter):
    language = "test-excluded-partial"
    file_extensions = (".test-excluded-partial",)


class Listing(lb.LangAdapter):
    language = "test-excluded-listing"
    file_extensions = (".test-excluded-listing",)
    native_mutation_engines = ("toy",)

    def excluded_items(self, request):
        return lb.ExcludedItems(lb.Outcome.COMPLETED, request.target,
                                lines=(lb.ExcludedLine(3, "after_jump", "proven"),), branches=(),
                                mutants={catalogue: () for catalogue in request.catalogues})


@pytest.fixture
def registered():
    names = []

    def register(cls):
        lb.register(cls.language, cls.file_extensions, cls)
        names.append(cls.language)
        return cls

    yield register
    for name in names:
        lb.unregister(name)


def test_an_adapter_without_the_hook_is_unsupported_without_tools(tmp_path, monkeypatch, registered):
    registered(Partial)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("listing launched a process"))
    adapter = lb.create(Partial.language, lb.ProjectContext(str(tmp_path)))
    assert not adapter.tests.supports("excluded_items")
    result = adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py"))
    assert result.outcome is lb.Outcome.UNSUPPORTED and result.reason
    assert result.lines is None and result.branches is None and result.mutants is None
    assert result.identity.suite == () and result.identity.target is None
    capability = next(item for item in adapter.operation_capabilities()
                      if item.name == "tests.excluded_items")
    assert not capability.supported and capability.execution_backed


def test_a_registered_listing_runs_through_the_operation(tmp_path, registered):
    registered(Listing)
    context = lb.ProjectContext(str(tmp_path), interpreter=lb.Interpreter(sys.executable),
                                runtime_version="1.0")
    adapter = lb.create(Listing.language, context)
    assert adapter.tests.supports("excluded_items")
    result = adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py"))
    assert result.outcome is lb.Outcome.COMPLETED
    assert result.lines == (lb.ExcludedLine(3, "after_jump", "proven"),) and result.branches == ()


def test_a_refused_listing_gives_its_outcome_with_unknown_items(tmp_path, registered):
    registered(Listing)
    adapter = lb.create(Listing.language, lb.ProjectContext(str(tmp_path)))
    result = adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py"))
    assert result.outcome is lb.Outcome.MISSING_SETUP and result.reason
    assert result.lines is None and result.mutants is None


def test_an_engine_the_adapter_does_not_offer_is_refused(tmp_path, registered):
    registered(Listing)
    adapter = lb.create(Listing.language, lb.ProjectContext(str(tmp_path)))
    with pytest.raises(lb.InvalidRequest) as refused:
        adapter.tests.excluded_items(lb.ExcludedItemsRequest("calc.py", "pit", (Catalogue(),)))
    assert refused.value.field == "engine"
    with pytest.raises(lb.InvalidRequest) as refused:
        adapter.tests.excluded_items("calc.py")
    assert refused.value.field == "request"


def test_the_hook_is_called_as_the_hook_table_says():
    from langadapter import hooks

    assert hooks._CALLS["excluded_items"] == (("request",), ())
    assert hooks.hook("excluded_items").operations == ("tests.excluded_items",)
