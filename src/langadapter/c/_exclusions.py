"""A C target's excluded items: the rules on tree-sitter-c, Mull's mutants
read from the object a measurement's compile writes, and compiler
equivalence inside that object.

- ``after_jump`` and ``constant_branch`` give regions, spans of source
  positions. Only the lines wholly inside a region are excluded, and the
  mutants Mull places in one carry ``on_unreachable_line``. GCC emits no
  code there at the coverage build, so gcov lists none of these lines, but
  clang emits the bodies of ``while (0)`` and of a ``for`` loop with the
  condition 0, and Mull mutates them.
- Mull compiles each mutant as a clone of its function beside the original
  copy ``mull_<f>_original``, and the trampoline ``f`` calls the clone in
  its place while the mutant's switch is on. A clone whose code equals the
  original copy's runs the same instructions, so its mutant carries
  ``compiler_equivalent``. Both are decoded with ``objdump -d -r`` within
  their ELF symbol sizes, call and jump targets by symbol, since a call to a
  static function of the same section keeps no relocation and its bytes
  depend on where the caller sits.
- ``enum_default`` and ``abort_guard`` give lines and a count of 1 branch
  that enters them, since GCC does not document which ordinal a branch
  gets.
"""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Dict, FrozenSet, List, Mapping, Optional, Set, Tuple, Union

import langadapter as la
from langadapter._execution_scope import reraise_unresolved
from langadapter.errors import InvalidRequest
from langadapter.execution import execution_identity, work_dir_tempdir
from langadapter.exclusions import (
    _RULES, ExcludedBranch, ExcludedItems, ExcludedItemsRequest, ExcludedLine, ExcludedMutant,
)
from langadapter.runs import with_detail

from langadapter.c import _build, _mull, _mutation, _syntax, _toolchain

_ORDER = {name: index for index, (name, _) in enumerate(_RULES)}
_CERTAINTY = dict(_RULES)
#: The rules whose regions no execution enters.
_PROVEN_REGIONS = ("after_jump", "constant_branch")
#: tree-sitter-c's statements that jump unconditionally.
_JUMPS = frozenset({"return_statement", "goto_statement", "break_statement", "continue_statement"})
#: Labels of any kind: ordinary, ``case`` and ``default``.
_LABELS = frozenset({"labeled_statement", "case_statement"})
#: Preprocessor conditional regions.
_CONDITIONALS = frozenset({"preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif",
                           "preproc_elifdef"})
#: The calls whose only statement makes a block a guard, with their arguments.
_GUARDS = {"abort": (), "__builtin_unreachable": (), "assert": ("0",)}
_MACOS = "the C adapter lists no excluded items on macOS in this version"
#: A string of ``readelf -p``'s dump.
_DUMPED = re.compile(r"^\s*\[\s*[0-9a-f]+\]  (.*)$", re.MULTILINE)
#: A mutant Mull records: its id (operator, file, line, column, end line and
#: end column) and its replacement.
_RECORDED = re.compile(r"^([^:]+):(.*):(\d+):(\d+):(\d+):(\d+):(.*)$")
_HEADER = re.compile(r"^([0-9a-f]+) <(.+)>:$")
_RELOCATION = re.compile(r"^\s*([0-9a-f]+): (R_\S+)\s+(.*)$")
_INSTRUCTION = re.compile(r"^\s*([0-9a-f]+):\t(.*)$")
_TARGET = re.compile(r"\b[0-9a-f]+ <([^>]+)>")
_RIP = re.compile(r"[-+]?0x[0-9a-f]+\(%rip\)")


@dataclass(frozen=True)
class _Region:
    """A rule's span of source positions, tree-sitter's (row, column) from 0,
    its end excluded."""

    rule: str
    start: Tuple[int, int]
    end: Tuple[int, int]

    def holds(self, point: Tuple[int, int]) -> bool:
        return self.start <= point < self.end


@dataclass(frozen=True)
class _Declared:
    """What the target and the project headers it includes declare: the
    constants of each enumeration, and the names of the macros."""

    enumerations: Tuple[FrozenSet[str], ...] = ()
    macros: FrozenSet[str] = frozenset()


@dataclass(frozen=True)
class _Failed:
    outcome: la.Outcome
    reason: str


def excluded_items(adapter, request: ExcludedItemsRequest) -> ExcludedItems:
    """The excluded items of the request's target (design: the C listing)."""
    target = adapter._relative_target(request.target)
    if _toolchain.system() == "macos":
        return ExcludedItems(la.Outcome.UNSUPPORTED, target, _MACOS)
    root = Path(adapter.context.root)
    path = root / target
    if not path.is_file():
        raise InvalidRequest("target", f"not a file of the project: {request.target}")
    data = path.read_bytes()
    regions, counts = _found(data, declarations(root, path))
    lines, branches = _items(data, regions, counts)
    toolchain, mutants = adapter._toolchain_identity(), None
    if request.engine is not None:
        listed = _mutants(adapter, request, target, data, regions)
        if isinstance(listed, _Failed):
            return ExcludedItems(listed.outcome, target, listed.reason)
        toolchain, mutants = listed
    identity = la.ObservationIdentity(target=la.FileIdentity.of(path, root), suite=(),
                                      toolchain=toolchain, instrument=None,
                                      execution=execution_identity(adapter.context))
    return ExcludedItems(la.Outcome.COMPLETED, target, identity=identity, lines=lines,
                         branches=branches, mutants=mutants)


# The rules on tree-sitter-c.

def _found(data: bytes, declared: _Declared):
    """The regions of every rule, and each count as its rule, its line and
    the region its branch enters."""
    regions: List[_Region] = []
    counts: List[Tuple[str, Optional[int], _Region]] = []
    for node in _syntax.walk(_syntax.parse(data).root_node):
        if node.type in _JUMPS:
            regions += _after_jump(node, declared.macros)
        if node.type in ("if_statement", "while_statement", "for_statement"):
            regions += _constant_branch(node, declared.macros)
        if node.type == "if_statement":
            counts += _abort_guards(node)
        if node.type == "switch_statement":
            counts += _enum_default(node, declared.enumerations)
    regions += [region for _, _, region in counts]
    return regions, counts


def _holds(node, test) -> bool:
    return any(test(found) for found in _syntax.walk(node))


def _labelled(node, macros: FrozenSet[str]) -> bool:
    """Whether ``node`` holds a label of any kind, or invokes one of the
    project's ``macros``, which may expand to a label that tree-sitter-c,
    reading the source before preprocessing, does not see."""
    return _holds(node, lambda found: found.type in _LABELS or (
        not found.child_count and found.type.endswith("identifier")
        and found.text.decode("utf-8", "replace") in macros))


def _in_conditional(node) -> bool:
    """Whether ``node`` lies in a preprocessor conditional region."""
    parent = node.parent
    while parent is not None:
        if parent.type in _CONDITIONALS:
            return True
        parent = parent.parent
    return False


def _after_jump(jump, macros: FrozenSet[str]) -> List[_Region]:
    """The code of the block after ``jump``, a statement of the block itself,
    up to a later statement that holds a label, invokes one of the
    project's ``macros`` or holds a directive."""
    block = jump.parent
    if block is None or block.type not in ("compound_statement", "case_statement") \
            or _in_conditional(jump):
        return []
    end = block.end_point
    later = False
    for child in block.children:
        if child == jump:
            later = True
        elif later and (child.type == "}" or _labelled(child, macros) or _holds(
                child, lambda node: node.type.startswith("preproc_"))):
            end = child.start_point
            break
    return [_Region("after_jump", jump.end_point, end)] if jump.end_point < end else []


def _literal(condition) -> Optional[bool]:
    """The value of a condition that is ``0``, ``1`` or ``!`` of one, in one
    pair of parentheses for ``if`` and ``while``, else None."""
    if condition is None:
        return None
    if condition.type == "parenthesized_expression":
        inner = condition.named_children
        if len(inner) != 1:
            return None
        condition = inner[0]
    negated = condition.type == "unary_expression" and condition.children[0].type == "!"
    if negated:
        condition = condition.child_by_field_name("argument")
    if condition is None or condition.type != "number_literal" \
            or condition.text not in (b"0", b"1"):
        return None
    return (condition.text == b"1") != negated


def _constant_branch(node, macros: FrozenSet[str]) -> List[_Region]:
    """The dead side of ``node``, an ``if``, ``while`` or ``for`` whose
    condition is ``0``, ``1`` or ``!`` of one, outside preprocessor
    conditional regions, without a label of any kind inside and without an
    invocation of one of the project's ``macros``."""
    value = _literal(node.child_by_field_name("condition"))
    if value is None or _in_conditional(node) or _labelled(node, macros):
        return []
    if node.type == "if_statement":
        alternative = node.child_by_field_name("alternative")
        dead = (alternative.named_children[-1] if value and alternative is not None
                else None if value else node.child_by_field_name("consequence"))
    else:
        dead = None if value else node.child_by_field_name("body")
    return [] if dead is None else [_Region("constant_branch", dead.start_point, dead.end_point)]


def _one_line(node) -> Optional[int]:
    """The line, from 1, of ``node`` when it lies on one line, else None."""
    return node.start_point[0] + 1 if node.start_point[0] == node.end_point[0] else None


def _statements(case) -> list:
    value = case.child_by_field_name("value")
    return [child for child in case.named_children
            if child.type != "comment" and (value is None or child != value)]


def _cases(body) -> list:
    """The case statements of the switch whose body is ``body``, those of a
    nested switch left out."""
    found, stack = [], list(reversed(body.children))
    while stack:
        node = stack.pop()
        if node.type == "case_statement":
            found.append(node)
        if node.type != "switch_statement":
            stack.extend(reversed(node.children))
    return found


def _names_constants(cases, default, enumerations: Collection[FrozenSet[str]]) -> bool:
    """Whether the case labels other than ``default`` name exactly the
    constants of one of ``enumerations``, each once."""
    values = [case.child_by_field_name("value") for case in cases if case != default]
    names = [value.text.decode("utf-8", "replace") for value in values
             if value.type == "identifier"]
    return (len(names) == len(values) == len(set(names))
            and frozenset(names) in enumerations)


def _lone(cases, default) -> bool:
    """Whether ``default`` has statements of its own and the group before it,
    if any, ends in a jump, so that fall-through cannot reach it."""
    index = cases.index(default)
    before = _statements(cases[index - 1]) if index else [None]
    return bool(_statements(default)) and (not index or (
        bool(before) and before[-1].type in _JUMPS))


def _enum_default(switch, enumerations: Collection[FrozenSet[str]]):
    """The lone ``default`` of ``switch`` that fall-through cannot reach,
    when the case labels name exactly the constants of one of
    ``enumerations``: its body and a count on the switch line."""
    body, condition = switch.child_by_field_name("body"), switch.child_by_field_name("condition")
    if body is None or condition is None:
        return []
    cases = _cases(body)
    defaults = [case for case in cases if case.child_by_field_name("value") is None]
    if len(defaults) != 1 or any(case.parent != body for case in cases) \
            or not _names_constants(cases, defaults[0], enumerations) \
            or not _lone(cases, defaults[0]):
        return []
    default = defaults[0]
    colon = next(child for child in default.children if child.type == ":")
    return [("enum_default", _one_line(condition),
             _Region("enum_default", colon.end_point, default.end_point))]


def _guard(statement) -> bool:
    """Whether ``statement`` is a block whose only statement calls abort,
    ``assert(0)`` or ``__builtin_unreachable``."""
    if statement.type == "compound_statement":
        inner = [child for child in statement.named_children if child.type != "comment"]
        if len(inner) != 1:
            return False
        statement = inner[0]
    call = statement.named_children[0] if statement.type == "expression_statement" \
        and statement.named_children else None
    if call is None or call.type != "call_expression":
        return False
    function, arguments = call.child_by_field_name("function"), call.child_by_field_name("arguments")
    name = function.text.decode("utf-8", "replace") if function is not None else ""
    given = tuple(argument.text.decode("utf-8", "replace") for argument in
                  (arguments.named_children if arguments is not None else ())
                  if argument.type != "comment")
    return name in _GUARDS and given == _GUARDS[name]


def _logical(node) -> bool:
    """Whether ``node`` holds ``&&``, ``||`` or ``?:``, which make a condition
    line's branches more than its two sides."""
    return node.type == "conditional_expression" or (
        node.type == "binary_expression"
        and node.child_by_field_name("operator").type in ("&&", "||"))


def _abort_guards(node):
    """The guards of the ``if`` statement ``node``: each side that is a guard,
    with a count on the condition line when the condition is one line
    without ``&&``, ``||`` or ``?:``."""
    condition = node.child_by_field_name("condition")
    alternative = node.child_by_field_name("alternative")
    line = None if condition is None or _holds(condition, _logical) else _one_line(condition)
    sides = (node.child_by_field_name("consequence"),
             alternative.named_children[-1] if alternative is not None else None)
    return [("abort_guard", line, _Region("abort_guard", side.start_point, side.end_point))
            for side in sides if side is not None and _guard(side)]


def _tokens(data: bytes) -> Dict[int, List[Tuple[int, int]]]:
    """Each row's code tokens as column spans: tree-sitter's leaves without
    comments and braces, which hold no statement."""
    rows: Dict[int, List[Tuple[int, int]]] = {}
    for node in _syntax.walk(_syntax.parse(data).root_node):
        if node.child_count or node.type in ("comment", "{", "}"):
            continue
        (first, start), (last, end) = node.start_point, node.end_point
        for row in range(first, last + 1):
            rows.setdefault(row, []).append((start if row == first else 0,
                                             end if row == last else math.inf))
    return rows


def _whole_lines(tokens: Dict[int, List[Tuple[int, int]]], region: _Region) -> List[int]:
    """The lines, from 1, whose code tokens all lie inside ``region``."""
    return [row + 1 for row in range(region.start[0], region.end[0] + 1)
            if tokens.get(row) and all(region.start <= (row, start) and (row, end) <= region.end
                                       for start, end in tokens[row])]


def _first(held: Dict, key, rule: str, value) -> None:
    """Keep ``rule`` and ``value`` for ``key`` unless an earlier rule holds it."""
    if key not in held or _ORDER[rule] < _ORDER[held[key][0]]:
        held[key] = (rule, value)


def _items(data: bytes, regions: List[_Region], counts):
    tokens = _tokens(data)
    excluded: Dict[int, Tuple[str, None]] = {}
    for region in regions:
        for line in _whole_lines(tokens, region):
            _first(excluded, line, region.rule, None)
    counted: Dict[int, Tuple[str, Tuple[int, ...]]] = {}
    for rule, line, region in counts:
        if line is not None:
            _first(counted, line, rule, tuple(_whole_lines(tokens, region)))
    return (tuple(ExcludedLine(line, rule, _CERTAINTY[rule])
                  for line, (rule, _) in sorted(excluded.items())),
            tuple(ExcludedBranch(line, rule, _CERTAINTY[rule], count=1, enters=enters)
                  for line, (rule, enters) in sorted(counted.items())))


def declarations(root: Path, target: Path) -> _Declared:
    """The enumerations and the macros declared in ``target`` and in the
    project headers it includes, directly or through another project
    header."""
    enumerations: List[FrozenSet[str]] = []
    macros: Set[str] = set()
    pending, seen = [target], set()
    headers: List[Optional[List[Path]]] = [None]
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        try:
            data = path.read_bytes()
        except OSError:
            continue
        for node in _syntax.walk(_syntax.parse(data).root_node):
            if node.type == "enumerator_list":
                enumerations.append(frozenset(
                    child.child_by_field_name("name").text.decode("utf-8", "replace")
                    for child in node.named_children if child.type == "enumerator"))
            elif node.type in ("preproc_def", "preproc_function_def"):
                macros.add(node.child_by_field_name("name").text.decode("utf-8", "replace"))
            elif node.type == "preproc_include":
                header = _header(root, path, node.child_by_field_name("path"), headers)
                if header is not None:
                    pending.append(header)
    return _Declared(tuple(dict.fromkeys(names for names in enumerations if names)),
                     frozenset(macros))


def _header(root: Path, including: Path, named, headers: List[Optional[List[Path]]]):
    """The project header an include of ``named`` reads: for a quoted name
    the file beside the including file, else, and for an angle-bracket name
    such as a build with ``-Iinclude`` finds, the one header of the project
    whose path ends in the name, or None. ``headers`` holds the project's
    headers, found once."""
    if named is None or named.type not in ("string_literal", "system_lib_string"):
        return None
    name = named.text.decode("utf-8", "replace")[1:-1]
    beside = including.parent / name
    if named.type == "string_literal" and beside.is_file() and _under(root, beside):
        return beside.resolve()
    if headers[0] is None:
        headers[0] = [path for path in root.rglob("*.h") if path.is_file()]
    matches = [path for path in headers[0] if path.as_posix().endswith("/" + name)]
    return matches[0].resolve() if len(matches) == 1 else None


def _under(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


# Mull's mutants and compiler equivalence.

def _mutants(adapter, request: ExcludedItemsRequest, target: str, data: bytes,
             regions: List[_Region]):
    """The toolchain identity and each catalogue's excluded mutants, or the
    failure."""
    mull = adapter._mull_tool()
    if isinstance(mull, _mull.MullProblem):
        return _Failed(la.Outcome.MISSING_SETUP, mull.reason)
    build = adapter._target_build(target)
    if isinstance(build, _build.BuildProblem):
        return _Failed(build.outcome, with_detail(build.reason, build.detail))
    found = {}
    with work_dir_tempdir(adapter.context, adapter._executor(), prefix="langadapter_c_x_") as scratch:
        for index, catalogue in enumerate(request.catalogues):
            directory = Path(scratch) / f"catalogue-{index}"
            listed = object_mutants(adapter, build, mull, catalogue, data, directory)
            if isinstance(listed, _Failed):
                return listed
            mutants, compiled = listed
            equivalent = _equivalent(adapter, compiled, {mutant.switch for mutant in mutants})
            if isinstance(equivalent, _Failed):
                return equivalent
            found[catalogue] = tuple(_excluded_mutants(mutants, data, target, regions,
                                                       equivalent))
    return adapter._mutation_toolchain_identity(mull), found


def object_mutants(adapter, build, mull, catalogue, data: bytes, directory: Path):
    """The mutants of ``catalogue`` in the object the measurement's compile
    writes in ``directory``, read from its ``.mull_mutants`` sections, and
    the object, or the failure."""
    made = _mutation._mull_object(adapter, build, mull, _mutation.operators(catalogue), data,
                                  directory, math.inf)
    if isinstance(made, str):
        return _Failed(la.Outcome.INFRASTRUCTURE_FAILURE, made)
    compiled = made[0]
    dumped = _binutils(adapter, ["readelf", "-W", "-p", ".mull_mutants", str(compiled)],
                       directory)
    if isinstance(dumped, _Failed):
        return dumped
    entries = []
    for text in _DUMPED.findall(dumped):
        recorded = _RECORDED.match(text)
        if recorded is None:
            continue
        operator, name, line, column, end_line, end_column, replacement = recorded.groups()
        entries.append((name, {
            "id": text[:len(text) - len(replacement) - 1], "mutatorName": operator,
            "replacement": replacement,
            "location": {"start": {"line": int(line), "column": int(column)},
                         "end": {"line": int(end_line), "column": int(end_column)}}}))
    return _mutation.ordered(entries, build.staged_source(build.stage_dir(directory))), compiled


def _binutils(adapter, argv: List[str], cwd: Path) -> Union[str, _Failed]:
    """The output of the binutils tool ``argv`` on an object, or the
    failure."""
    try:
        done = adapter._run(argv, cwd=str(cwd), env=adapter._tool_environment(),
                            timeout=_build.BINUTILS_TIMEOUT_S)
    except OSError as error:
        return _Failed(la.Outcome.MISSING_SETUP, f"{argv[0]} did not start ({error}): listing "
                       "Mull's mutants needs binutils on PATH")
    except subprocess.TimeoutExpired as expired:
        reraise_unresolved(expired)
        return _Failed(la.Outcome.TIMED_OUT, f"{argv[0]} reached its timeout of "
                       f"{_build.BINUTILS_TIMEOUT_S:g} s")
    if done.returncode != 0:
        text = ((done.stdout or "") + (done.stderr or "")).strip()
        return _Failed(la.Outcome.INFRASTRUCTURE_FAILURE,
                       f"{argv[0]} could not read the object (exit {done.returncode}): "
                       f"{text[-500:]}")
    return done.stdout or ""


def _equivalent(adapter, compiled: Path, clones: Set[str]) -> Union[FrozenSet[str], _Failed]:
    """The clones in ``compiled`` whose code equals their original copy's."""
    if not clones:
        return frozenset()
    symbols = _binutils(adapter, ["readelf", "-W", "-s", str(compiled)], compiled.parent)
    if isinstance(symbols, _Failed):
        return symbols
    decoded = _binutils(adapter, ["objdump", "-d", "-r", "--no-show-raw-insn", str(compiled)],
                        compiled.parent)
    if isinstance(decoded, _Failed):
        return decoded
    return equivalent_clones(decoded, _sizes(symbols), clones)


def _sizes(symbols: str) -> Dict[str, Tuple[int, int]]:
    """Each function's address and size from ``readelf -W -s``."""
    found = {}
    for line in symbols.splitlines():
        fields = line.split(None, 7)
        if len(fields) == 8 and fields[3] == "FUNC":
            found[fields[7]] = (int(fields[1], 16), int(fields[2], 0)
                                if fields[2].startswith("0x") else int(fields[2]))
    return found


def _functions(decoded: str) -> Dict[str, List[Tuple[int, str, str]]]:
    """Each function of ``objdump -d -r`` text with its instructions and
    relocations, each as its address, its kind and its text."""
    functions: Dict[str, List[Tuple[int, str, str]]] = {}
    current: Optional[List[Tuple[int, str, str]]] = None
    for line in decoded.splitlines():
        header = _HEADER.match(line)
        if header:
            current = functions.setdefault(header.group(2), [])
            continue
        relocation = _RELOCATION.match(line)
        found = relocation or _INSTRUCTION.match(line)
        if current is not None and found:
            current.append((int(found.group(1), 16), "relocation" if relocation else "code",
                            " ".join(found.group(2, 3)) if relocation else found.group(2)))
    return functions


def equivalent_clones(decoded: str, sizes: Mapping[str, Tuple[int, int]],
                      clones: Collection[str]) -> FrozenSet[str]:
    """The ``clones`` whose code, within their symbol sizes, equals the
    original copy of the function whose trampoline names them, in
    ``objdump -d -r`` text with each function's address and size."""
    functions = _functions(decoded)

    def code(name):
        return _code(name, functions[name], sizes[name]) \
            if name in functions and name in sizes else None

    equivalent = set()
    for name, entries in functions.items():
        text = "".join(entry[2] for entry in entries)
        original = code(f"mull_{name}_original")
        if original is not None:
            equivalent |= {clone for clone in clones
                           if f"<{clone}>" in text and code(clone) == original}
    return frozenset(equivalent)


def _code(name: str, entries, place: Tuple[int, int]) -> Tuple[Tuple[int, str, str], ...]:
    """The function ``name``'s instructions and relocations within its size,
    each at its offset from the start, its own name read as SELF and every
    target by symbol."""
    start, size = place

    def symbol(found) -> str:
        base, plus, offset = found.group(1).partition("+")
        return f"<SELF{plus}{offset}>" if base == name else f"<{found.group(1)}>"

    code = []
    for address, kind, text in entries:
        if not start <= address < start + size:
            continue
        text = " ".join(text.split())
        if kind == "code" and "#" in text:
            text = _RIP.sub("(%rip)", text)
        code.append((address - start, kind, _TARGET.sub(symbol, text) if kind == "code"
                     else re.sub(rf"^(\S+) {re.escape(name)}\b", r"\1 SELF", text)))
    return tuple(code)


def _excluded_mutants(mutants, data: bytes, target: str, regions: List[_Region],
                      equivalent: FrozenSet[str]) -> List[ExcludedMutant]:
    """Each mutant a rule excludes, with the first rule that matches it."""
    found = []
    for mutant in mutants:
        point = (mutant.line - 1, mutant.column - 1)
        rules = {"on_unreachable_line" if region.rule in _PROVEN_REGIONS else region.rule
                 for region in regions if region.holds(point)}
        if mutant.switch in equivalent:
            rules.add("compiler_equivalent")
        if rules:
            rule = min(rules, key=_ORDER.__getitem__)
            found.append(ExcludedMutant(mutant.key(data, target), mutant.engine_id, rule,
                                        _CERTAINTY[rule]))
    return found
