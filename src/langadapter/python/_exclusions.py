"""Python's excluded items.

A helper in the project's interpreter (``_exclusions_helper``) finds the
regions LangAdapter's rules exclude, with the run's grammar and platform
values. Their lines and arcs are named as coverage.py names them for the
run: the statements and branches of its report of an empty data file, which
a run that never imports the target gives too. Cosmic Ray's mutants of a
catalogue come from the measurement's own configuration, init and operator
filter, and the helper applies and compiles each with the run's
optimization level.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from langadapter._execution_scope import reraise_unresolved
from langadapter.execution import execution_identity
from langadapter.exclusions import (
    _RULES, ExcludedBranch, ExcludedItems, ExcludedItemsRequest, ExcludedLine, ExcludedMutant,
    _ListingFailed as ListingFailed,
)
from langadapter.mutation import Catalogue, mutant_key
from langadapter.outcomes import FileIdentity, ObservationIdentity, Outcome
from langadapter.python._cosmic_ray import (
    CosmicRayEngine, MutationSession, _resolve_project_tooling, filter_command, init_command,
)
from langadapter.python._cr_verify import mutant_id
from langadapter.python._plugins import TEMPDIR_PREFIX
from langadapter.python._project_files import file_identity, project_file, project_root
from langadapter.python._runs import _coverage_json, _file_entry, coverage_observation
from langadapter.python.cosmic_ray import CosmicRaySettings
from langadapter.runs import CoverageObservation
from langadapter.suites import BranchItem

_HELPER = Path(__file__).with_name("_exclusions_helper.py")
_RANK = {rule: index for index, (rule, _certainty) in enumerate(_RULES)}
_CERTAINTY = dict(_RULES)
#: The time each helper run and each coverage report may take, in seconds.
_TIMEOUT_S = 120


def helper(adapter: Any, operation: str, argument: str, env: Dict[str, str], cwd: str) -> Dict[str, Any]:
    """The JSON ``_exclusions_helper`` prints for ``operation`` on
    ``argument``, run by the project interpreter with the run's flags in
    isolated mode, else ``ListingFailed``."""
    command = [adapter.interpreter, *adapter._runtime_flags(), "-I", "-c",
               _HELPER.read_text(encoding="utf-8"), operation, argument]
    try:
        done = adapter._executor().run(command, cwd=cwd, env=env, timeout=_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        reraise_unresolved(exc)
        raise ListingFailed(Outcome.TIMED_OUT,
                            f"the listing's {operation} step took over {_TIMEOUT_S} s") from None
    lines = (done.stdout or "").strip().splitlines()
    try:
        found = json.loads(lines[-1]) if lines else {}
    except ValueError:
        found = {}
    if done.returncode != 0 or "error" in found or not found:
        detail = found.get("error") or (done.stderr or "").strip()[-500:] or f"exit {done.returncode}"
        raise ListingFailed(Outcome.INFRASTRUCTURE_FAILURE,
                            f"the listing's {operation} step failed: {detail}")
    return found


def unrun_observation(adapter: Any, target: str, identity: FileIdentity, root: str,
                      env: Dict[str, str]) -> CoverageObservation:
    """The target's observation with nothing covered: every statement and
    branch a run lists for it, from coverage.py's report of an empty data
    file."""
    with adapter._work_dir_tempdir(prefix=f"{TEMPDIR_PREFIX}excluded_") as scratch:
        data = str(Path(scratch) / "empty.coverage")
        helper(adapter, "empty", data, env, root)
        try:
            report = _coverage_json(adapter, data, str(Path(scratch) / "coverage.json"),
                                    target, env, root)
        except subprocess.TimeoutExpired as exc:
            reraise_unresolved(exc)
            raise ListingFailed(Outcome.TIMED_OUT, "coverage.py's report did not finish") from None
        except Exception as exc:
            raise ListingFailed(Outcome.INFRASTRUCTURE_FAILURE,
                                f"coverage.py's report could not be read ({exc})") from None
    entry = _file_entry(report.get("files") or {}, target, root)
    if entry is None:
        raise ListingFailed(Outcome.INFRASTRUCTURE_FAILURE,
                            "coverage.py's report does not name the target")
    return coverage_observation(identity, entry, (), ())


def _keep_first(rules: Dict[Any, str], key: Any, rule: str) -> None:
    """Record ``rule`` for ``key`` unless a rule earlier in the order holds it."""
    if key not in rules or _RANK[rule] < _RANK[rules[key]]:
        rules[key] = rule


def _arc_in(branch: BranchItem, arcs: Dict[str, Any]) -> bool:
    """Whether ``branch`` is one of the arcs a region excludes: those from its
    line ``into`` a span of lines, or ``outside`` one."""
    if branch.source != arcs["from"]:
        return False
    if "into" in arcs:
        low, high = arcs["into"]
        return low <= branch.destination <= high
    low, high = arcs["outside"]
    return not low <= branch.destination <= high


def coverage_items(regions: Sequence[Dict[str, Any]], observation: CoverageObservation
                   ) -> Tuple[Tuple[ExcludedLine, ...], Tuple[ExcludedBranch, ...]]:
    """The excluded lines and branches ``regions`` give, as ``observation``
    lists its statements and branches, each with the first rule that
    excludes it. A branch that leaves an excluded line is left out, since it
    is excluded with the line."""
    line_rules: Dict[int, str] = {}
    for region in regions:
        if region.get("lines"):
            low, high = region["lines"]
            for line in observation.statements:
                if low <= line <= high:
                    _keep_first(line_rules, line, region["rule"])
    arc_rules: Dict[BranchItem, str] = {}
    for region in regions:
        if region.get("arcs"):
            for branch in observation.branches:
                if branch.source not in line_rules and _arc_in(branch, region["arcs"]):
                    _keep_first(arc_rules, branch, region["rule"])
    lines = tuple(ExcludedLine(line, rule, _CERTAINTY[rule]) for line, rule in sorted(line_rules.items()))
    branches: List[ExcludedBranch] = [
        ExcludedBranch(branch.source, rule, _CERTAINTY[rule], branch=branch)
        for branch, rule in sorted(arc_rules.items(), key=lambda item: (item[0].source, item[0].destination))]
    return lines, tuple(branches)


def _run(adapter: Any, command: Sequence[str], step: str, env: Dict[str, str], cwd: str,
         timeout: int) -> None:
    """Run ``command`` where the project runs, else ``ListingFailed``."""
    try:
        done = adapter._executor().run(list(command), cwd=cwd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        reraise_unresolved(exc)
        raise ListingFailed(Outcome.TIMED_OUT, f"{step} did not finish") from None
    if done.returncode != 0:
        raise ListingFailed(Outcome.INFRASTRUCTURE_FAILURE, f"{step} exited {done.returncode}: "
                            f"{(done.stderr or '').strip()[-500:]}")


def optimization(adapter: Any, env: Dict[str, str], cwd: str) -> int:
    """The optimization level of the run's interpreter, with its flags and
    environment."""
    command = [adapter.interpreter, *adapter._runtime_flags(), "-c",
               "import sys; print(sys.flags.optimize)"]
    try:
        done = adapter._executor().run(command, cwd=cwd, env=env, timeout=_TIMEOUT_S)
        return int((done.stdout or "").strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError) as exc:
        reraise_unresolved(exc)
        raise ListingFailed(Outcome.INFRASTRUCTURE_FAILURE,
                            "the run's optimization level could not be read") from None


def catalogue_mutants(adapter: Any, engine: CosmicRayEngine, catalogue: Catalogue, module: str,
                      spec: Dict[str, Any], env: Dict[str, str], root: str
                      ) -> Tuple[ExcludedMutant, ...]:
    """The excluded mutants of ``catalogue``: the measurement's configuration
    (``_write_config_toml``), ``cosmic-ray init`` and, for a catalogue that
    restricts operators, ``cr-filter-operators``, then the helper's rules."""
    operators = MutationSession._operators(catalogue)
    executable, cosmic_ray = _resolve_project_tooling(adapter.interpreter)
    timeout = int(engine.config["cosmic_ray_init_timeout_s"])
    with adapter._work_dir_tempdir(prefix=f"{TEMPDIR_PREFIX}excluded_") as scratch:
        config, session = Path(scratch) / "cosmic-ray.toml", Path(scratch) / "catalogue.sqlite"
        engine._write_config_toml(config, module_path=module, test_command="true",
                                  per_mutant_timeout=1, operators=operators)
        _run(adapter, init_command(engine._cosmic_ray_command(cosmic_ray), config, session),
             "cosmic-ray init", env, root, timeout)
        if operators:
            _run(adapter, filter_command(executable, session, config), "cr-filter-operators",
                 env, str(session.parent), timeout)
        spec_path = Path(scratch) / "spec.json"
        spec_path.write_text(json.dumps({**spec, "session": str(session)}), encoding="utf-8")
        found = helper(adapter, "mutants", str(spec_path), env, root)["mutants"]
    return tuple(ExcludedMutant(
        mutant_key(item["module_path"], item["operator"], item["occurrence"], item["line"],
                   item["column"], item["diff"]),
        mutant_id(item["module_path"], item["operator"], item["occurrence"]),
        item["rule"], _CERTAINTY[item["rule"]]) for item in found)


def excluded_items(adapter: Any, request: ExcludedItemsRequest) -> ExcludedItems:
    """The excluded lines, branches and Cosmic Ray mutants of the request's
    target. A step that fails gives its outcome and reason, with no items."""
    target = project_file(adapter, "target", request.target)
    identity = file_identity(adapter, target)
    observed = ObservationIdentity(target=identity, suite=(), toolchain=adapter.toolchain_identity(),
                                   instrument=None, execution=execution_identity(adapter.context))
    root = str(project_root(adapter.context))
    env = adapter._build_env(root)
    try:
        regions = helper(adapter, "regions", str(target), env, root)["regions"]
        lines, branches = coverage_items(regions, unrun_observation(adapter, str(target), identity,
                                                                    root, env))
        mutants: Dict[Catalogue, Tuple[ExcludedMutant, ...]] = dict.fromkeys(request.catalogues, ())
        if request.engine == "cosmic_ray":
            engine = CosmicRayEngine(CosmicRaySettings()._engine_config("local"), adapter=adapter)
            spec = {"regions": regions, "order": [rule for rule, _certainty in _RULES],
                    "optimize": optimization(adapter, env, root)}
            mutants = {catalogue: catalogue_mutants(adapter, engine, catalogue, identity.path, spec,
                                                    env, root) for catalogue in request.catalogues}
    except ListingFailed as failed:
        return ExcludedItems(failed.outcome, identity.path, failed.reason, observed)
    return ExcludedItems(Outcome.COMPLETED, identity.path, "", observed, lines, branches, mutants)
