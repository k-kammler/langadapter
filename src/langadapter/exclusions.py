"""Excluded items of a target: its lines, branches and mutants that no
execution reaches, or that a run reaches without effect, each named with
the rule that excludes it and that rule's certainty.

``adapter.tests.excluded_items`` lists them without running a test, and
``CoverageObservation.excluding`` applies excluded lines and branches to a
coverage observation. An excluded mutant is still measured when a run
includes it. A consumer may build ``ExcludedItems`` of its own, such as a
user's marks, under rule names of its own.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple, Union

from langadapter.errors import InvalidRequest
from langadapter.mutation import Catalogue, MutantKey
from langadapter.outcomes import ObservationIdentity, Outcome
from langadapter.runs import CoverageObservation
from langadapter.suites import BranchItem

#: The listing's rules, each with its certainty, in the order that decides
#: the rule of an item several rules match: the first.
_RULES = (
    ("after_jump", "proven"), ("constant_branch", "proven"),
    ("on_unreachable_line", "proven"), ("compiler_equivalent", "proven"),
    ("main_guard", "likely"), ("other_platform", "likely"), ("not_implemented", "likely"),
    ("enum_default", "likely"), ("abort_guard", "likely"),
)


class _ListingFailed(Exception):
    """A step of a language's listing that did not complete: its outcome and
    reason, which the listing gives with unknown items."""

    def __init__(self, outcome: Outcome, reason: str) -> None:
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason


def _text(value: object, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequest(name, "must be non-empty text")


def _line_number(value: object, name: str) -> None:
    if type(value) is not int or value < 1:
        raise InvalidRequest(name, "must be a line number from 1")


@dataclass(frozen=True)
class ExcludedLine:
    """A line, as coverage observations list it, with the rule that
    excludes it and its certainty."""

    line: int
    rule: str
    certainty: str

    def __post_init__(self) -> None:
        _line_number(self.line, "line")
        _text(self.rule, "rule")
        _text(self.certainty, "certainty")


@dataclass(frozen=True)
class ExcludedBranch:
    """Excluded branches of ``line``: one ``branch`` exactly as observations
    list it, or a ``count`` of the line's branches where the language
    cannot name them before a run. A count lists the lines its branches
    enter (``enters``), which the same rule excludes, so that a run which
    covers one of them shows a counted branch taken."""

    line: int
    rule: str
    certainty: str
    branch: Optional[BranchItem] = None
    count: Optional[int] = None
    enters: Tuple[int, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "enters", tuple(self.enters))
        _line_number(self.line, "line")
        _text(self.rule, "rule")
        _text(self.certainty, "certainty")
        if (self.branch is None) == (self.count is None):
            raise InvalidRequest("branch", "names one branch or gives a count, never both or neither")
        if self.branch is not None:
            if not isinstance(self.branch, BranchItem) or self.branch.source != self.line:
                raise InvalidRequest("branch", "must be a BranchItem that leaves the line")
            if self.enters:
                raise InvalidRequest("enters", "goes with a count only")
        elif type(self.count) is not int or self.count < 1:
            raise InvalidRequest("count", "must be a whole number from 1")
        for entered in self.enters:
            _line_number(entered, "enters")


@dataclass(frozen=True)
class ExcludedMutant:
    """A mutant by the ``MutantKey`` and the kill-matrix ``mutant_id`` a
    measurement of its catalogue gives it, with the rule that excludes it
    and its certainty. Match it to a kill matrix's rows by ``mutant_id`` or
    ``key``: a row's ``id`` can change with each session."""

    key: MutantKey
    mutant_id: str
    rule: str
    certainty: str

    def __post_init__(self) -> None:
        if not isinstance(self.key, MutantKey):
            raise InvalidRequest("key", "must be a MutantKey")
        _text(self.mutant_id, "mutant_id")
        _text(self.rule, "rule")
        _text(self.certainty, "certainty")


@dataclass(frozen=True)
class ExcludedItemsRequest:
    """List the excluded items of ``target``, a project source file relative
    to the root or absolute under it: its lines and branches, and with an
    ``engine`` of the adapter the mutants of each of the distinct
    ``catalogues``. No test runs, and no mutant is measured."""

    target: str
    engine: Optional[str] = None
    catalogues: Tuple[Catalogue, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "catalogues", tuple(self.catalogues))

    def validate(self) -> None:
        """Refuse a request the adapter cannot interpret, naming the field."""
        _text(self.target, "target")
        if self.engine is None:
            if self.catalogues:
                raise InvalidRequest("catalogues", "need an engine")
            return
        _text(self.engine, "engine")
        if not self.catalogues:
            raise InvalidRequest("catalogues", "must list at least one catalogue of the engine")
        if not all(isinstance(catalogue, Catalogue) for catalogue in self.catalogues):
            raise InvalidRequest("catalogues", "must be Catalogue values")
        if len(set(self.catalogues)) != len(self.catalogues):
            raise InvalidRequest("catalogues", "must be distinct")


@dataclass(frozen=True)
class ExcludedItems:
    """A target's excluded items. ``target`` is its path from the project
    root, as coverage observations name it. A completed listing holds the
    excluded ``lines`` and ``branches``, and with an engine the excluded
    ``mutants`` of each requested catalogue. Any other ``outcome``, such as
    ``unsupported``, ``missing_setup`` or ``infrastructure_failure``, leaves
    them None, unknown, with its ``reason``, and a listing never gives a
    partial result. A line has at most one count, and the listing gives
    no line both a count and exact branches. A consumer may build one of
    its own with items under its own rule names, such as exact branches of
    a line the listing counts, and leave ``reason``, ``identity`` and
    ``mutants`` at their defaults."""

    outcome: Outcome
    target: str
    reason: str = ""
    identity: Optional[ObservationIdentity] = None
    lines: Optional[Tuple[ExcludedLine, ...]] = None
    branches: Optional[Tuple[ExcludedBranch, ...]] = None
    mutants: Optional[Dict[Catalogue, Tuple[ExcludedMutant, ...]]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, Outcome):
            raise InvalidRequest("outcome", "must be Outcome")
        _text(self.target, "target")
        completed = self.outcome is Outcome.COMPLETED
        if not completed and (self.lines, self.branches, self.mutants) != (None, None, None):
            raise InvalidRequest("outcome", f"is {self.outcome.value}, which leaves the items unknown")
        for name, kind in (("lines", ExcludedLine), ("branches", ExcludedBranch)):
            if getattr(self, name) is None and completed:
                raise InvalidRequest(name, "a completed listing holds its lines and branches")
            object.__setattr__(self, name, _items(getattr(self, name), kind, name))
        if self.mutants is not None:
            object.__setattr__(self, "mutants", {
                catalogue: _items(found, ExcludedMutant, "mutants")
                for catalogue, found in dict(self.mutants).items()})
            if not all(isinstance(catalogue, Catalogue) for catalogue in self.mutants):
                raise InvalidRequest("mutants", "must map Catalogue values to their mutants")
        counted = [item.line for item in self.branches or () if item.count is not None]
        if len(counted) != len(set(counted)):
            raise InvalidRequest("branches", "a line has at most one count")


def _items(value, kind: type, name: str):
    """``value`` as a tuple of ``kind`` items, None as None, else refused by
    ``name``."""
    if value is None:
        return None
    found = tuple(value)
    if not all(isinstance(item, kind) for item in found):
        raise InvalidRequest(name, f"must be {kind.__name__} items")
    return found


@dataclass(frozen=True)
class RemainingCoverage:
    """What ``CoverageObservation.excluding`` gives: ``remaining``, the
    observation without the excluded items it did not reach, whose values
    and missing items are those over the remaining items, and ``reached``,
    the excluded lines and branches the observation covered or took, in the
    listing's order. A reached item stays in ``remaining``, since the
    observation shows it reachable."""

    remaining: CoverageObservation
    reached: Tuple[Union[ExcludedLine, ExcludedBranch], ...]
