"""Java's excluded items.

Java's compiler refuses a statement after a jump and emits no code for a
constant false condition, so Java has no proven rule. ``enum_default``
takes the lone ``default`` of a switch whose case labels name exactly the
constants of one enumeration of the project's sources, when fall-through
cannot reach it. Its mutants come from the measurement's own PIT session
over a suite that holds no test, so PIT reports every mutant of the
catalogue without running it, keyed as a measurement keys it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

from langadapter import _treesitter
from langadapter.execution import execution_identity
from langadapter.exclusions import (
    _RULES, ExcludedBranch, ExcludedItems, ExcludedItemsRequest, ExcludedLine, ExcludedMutant,
    _ListingFailed,
)
from langadapter.java._env import JavaEnv
from langadapter.java._java_source import GRAMMAR
from langadapter.mutation import Catalogue, MutationRequest
from langadapter.outcomes import ObservationIdentity, Outcome
from langadapter.suites import Suite

_RULE = "enum_default"
_CERTAINTY = dict(_RULES)[_RULE]
_JUMPS = frozenset({"break_statement", "return_statement", "continue_statement",
                    "throw_statement", "yield_statement"})
#: The test class of the suite that holds no test.
_NO_TESTS = "LangadapterNoTests"


def _text(node: Any) -> str:
    return node.text.decode("utf-8", "replace")


def enum_constants(texts: Iterable[str]) -> List[FrozenSet[str]]:
    """The constants of each enumeration the sources ``texts`` declare."""
    found = []
    for text in texts:
        for node in _treesitter.walk(_treesitter.parse(GRAMMAR, text).root_node):
            if node.type == "enum_declaration" and node.child_by_field_name("body") is not None:
                names = frozenset(_text(child.child_by_field_name("name"))
                                  for child in node.child_by_field_name("body").named_children
                                  if child.type == "enum_constant")
                if names:
                    found.append(names)
    return found


def _case_names(groups: Sequence[Any]) -> Optional[List[str]]:
    """The names the case labels give, else None when one is not a name."""
    names = []
    for group in groups:
        for label in (child for child in group.named_children if child.type == "switch_label"):
            for value in label.named_children:
                if value.type == "identifier":
                    names.append(_text(value))
                elif value.type == "field_access":
                    names.append(_text(value.child_by_field_name("field")))
                else:
                    return None
    return names


def _statements(group: Any) -> List[Any]:
    return [child for child in group.named_children if child.type != "switch_label"]


def _falls_into(groups: Sequence[Any], index: int) -> bool:
    """Whether control can fall from the group before ``index`` into it: an
    old-style group whose predecessor does not end in a jump."""
    if groups[index].type != "switch_block_statement_group" or index == 0:
        return False
    before = _statements(groups[index - 1])
    return not before or before[-1].type not in _JUMPS


def _wholly(body: Any, groups: Sequence[Any], index: int) -> Tuple[int, ...]:
    """The lines from the default's label to its last statement that hold no
    other code of the switch: a row it shares with the code before its label,
    or with the next group or the closing brace after it, is left out."""
    statements = _statements(groups[index])
    if not statements:
        return ()
    label = groups[index].start_point[0]
    before = groups[index - 1].end_point[0] if index else body.start_point[0]
    after = groups[index + 1].start_point[0] if index + 1 < len(groups) else body.end_point[0]
    last = statements[-1].end_point[0]
    return tuple(range(label + 1 + (before == label), last + 1 + (after != last)))


def _lone_default(body: Any, groups: Sequence[Any]) -> Optional[Tuple[int, ...]]:
    """The lines of the default when its label stands alone and fall-through
    cannot reach it (``_wholly``), else None."""
    for index, group in enumerate(groups):
        labels = [child for child in group.named_children if child.type == "switch_label"]
        if not any(_text(label).strip().startswith("default") for label in labels):
            continue
        if len(labels) != 1 or labels[0].named_children or _falls_into(groups, index):
            return None
        return _wholly(body, groups, index)
    return None


def default_regions(text: str, enums: Sequence[FrozenSet[str]]) -> List[Tuple[int, Tuple[int, ...]]]:
    """For each switch over one enumeration's constants with a lone default
    fall-through cannot reach: the switch's line and the default's lines."""
    found = []
    for node in _treesitter.walk(_treesitter.parse(GRAMMAR, text).root_node):
        body = node.child_by_field_name("body") if node.type in ("switch_expression",
                                                                   "switch_statement") else None
        if body is None:
            continue
        groups = [child for child in body.named_children
                  if child.type in ("switch_block_statement_group", "switch_rule")]
        lines, names = _lone_default(body, groups), _case_names(groups)
        if lines is not None and names and frozenset(names) in enums:
            found.append((node.start_point[0] + 1, lines))
    return found


def coverage_items(regions: Sequence[Tuple[int, Tuple[int, ...]]]
                   ) -> Tuple[Tuple[ExcludedLine, ...], Tuple[ExcludedBranch, ...]]:
    """The default's lines, and a count of 1 branch on each switch's line
    that enters them. A second switch on a line already counted gives no
    count."""
    lines = sorted({line for _switch, body in regions for line in body})
    counted: Set[int] = set()
    branches = []
    for switch, body in regions:
        if switch not in counted:
            counted.add(switch)
            branches.append(ExcludedBranch(switch, _RULE, _CERTAINTY, count=1, enters=body))
    return (tuple(ExcludedLine(line, _RULE, _CERTAINTY) for line in lines), tuple(branches))


def _java_files(env: JavaEnv, directories: Sequence[str]) -> List[str]:
    if not env.container:
        return [str(path) for directory in directories for path in sorted(Path(directory).rglob("*.java"))]
    files: List[str] = []
    for directory in directories:
        done = env.run(["find", str(directory), "-name", "*.java", "-type", "f"], 60, "source listing")
        files += sorted(line for line in (done.stdout or "").splitlines() if line.strip())
    return files


def catalogue_mutants(adapter: Any, target: str, catalogue: Catalogue,
                      lines: Set[int]) -> Tuple[ExcludedMutant, ...]:
    """The mutants of ``catalogue`` on ``lines``, from a PIT session over a
    suite that holds no test, else ``_ListingFailed`` with the run's outcome."""
    with adapter._scratch("excluded") as scratch:
        (Path(scratch) / f"{_NO_TESTS}.java").write_text(f"class {_NO_TESTS} {{\n}}\n", encoding="utf-8")
        with adapter.mutations.open_session("pit") as session:
            run = session.run(MutationRequest(target, Suite(str(scratch), (f"{_NO_TESTS}.java",)),
                                              catalogue=catalogue))
    if run.outcome is not Outcome.COMPLETED:
        raise _ListingFailed(run.outcome, run.reason)
    return tuple(ExcludedMutant(mutant.key, mutant.mutant_id, _RULE, _CERTAINTY)
                 for mutant in run.mutants if mutant.key.line in lines)


def excluded_items(adapter: Any, request: ExcludedItemsRequest) -> ExcludedItems:
    """The target's excluded lines and branches, and with PIT the excluded
    mutants of each catalogue."""
    env = JavaEnv(adapter._executor)
    target = adapter._project_file("target", request.target)
    identity = env.identity(target, adapter.context.root)
    observed = ObservationIdentity(target=identity, suite=(), toolchain=adapter.toolchain_identity(),
                                   instrument=None, execution=execution_identity(adapter.context))
    resolution = adapter.project()
    if resolution.outcome is not Outcome.COMPLETED:
        return ExcludedItems(resolution.outcome, identity.path, resolution.reason, observed)
    sources = [env.read(path) for path in _java_files(env, resolution.project.main_sources)]
    regions = default_regions(env.read(target), enum_constants(sources))
    lines, branches = coverage_items(regions)
    mutants = dict.fromkeys(request.catalogues, ())
    if request.engine == "pit" and regions:
        body = {line for _switch, region in regions for line in region}
        try:
            mutants = {catalogue: catalogue_mutants(adapter, request.target, catalogue, body)
                       for catalogue in request.catalogues}
        except _ListingFailed as failed:
            return ExcludedItems(failed.outcome, identity.path, failed.reason, observed)
    return ExcludedItems(Outcome.COMPLETED, identity.path, "", observed, lines, branches, mutants)
