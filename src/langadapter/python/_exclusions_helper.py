"""Find the regions of a Python target that LangAdapter's rules exclude.

Run by the project's own interpreter with the run's flags and environment,
so that the grammar and the platform values are the run's:

- ``<python> -I -c <this file's text> regions <target>`` prints JSON: for
  each region its rule, its span of positions (line, and column in
  characters), the lines that lie wholly in it, and for a condition the arcs
  from the condition's line it excludes, those ``into`` a span of lines or
  those ``outside`` one. A target that does not parse prints its error and
  exits 2.
- ``... empty <data file>`` writes an empty coverage data file that records
  branches, which coverage.py's report of a run that never imported the
  target reads.
- ``... mutants <spec file>`` reads the mutants a Cosmic Ray session holds
  after init and the operator filter, those without a result, applies each
  with Cosmic Ray's ``mutate_code`` and prints the excluded ones: module,
  operator, occurrence, position, the diff as Cosmic Ray writes it and the
  rule. The spec names the session, the regions, the order of the rules and
  the run's optimization level. A mutant whose module does not compile is
  not excluded.
"""
import ast
import json
import os
import platform
import sys
import tokenize
import types
import warnings

JUMPS = (ast.Return, ast.Raise, ast.Break, ast.Continue)
LOOPS = (ast.For, ast.AsyncFor, ast.While)
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
PLATFORM = {"sys.platform": sys.platform, "os.name": os.name,
            "platform.system()": platform.system()}


class Source:
    """The target's lines, to turn the parser's byte columns into
    characters and to tell whether a statement starts its line."""

    def __init__(self, text):
        self.lines = text.split("\n")

    def column(self, line, offset):
        return len(self.lines[line - 1].encode("utf-8")[:offset].decode("utf-8", "replace"))

    def start(self, node):
        return [node.lineno, self.column(node.lineno, node.col_offset)]

    def end(self, node):
        return [node.end_lineno, self.column(node.end_lineno, node.end_col_offset)]

    def opens_line(self, node):
        """Whether only blanks, or an ``else:``, stand before ``node`` on its
        line."""
        before = self.lines[node.lineno - 1].encode("utf-8")[:node.col_offset]
        return before.decode("utf-8", "replace").strip() in ("", "else:")


def span(rule, source, first, last, arcs=None, after=None):
    """A region from statement ``first`` (or from the end of ``after``) to
    the end of statement ``last``, with the lines that lie wholly in it."""
    if after is not None:
        start, low = source.end(after), after.end_lineno + 1
    else:
        start = source.start(first)
        low = first.lineno if source.opens_line(first) else first.lineno + 1
    return {"rule": rule, "start": start, "end": source.end(last),
            "lines": [low, last.end_lineno] if low <= last.end_lineno else None,
            "arcs": arcs}


def lines_of(block):
    return [block[0].lineno, block[-1].end_lineno]


def constant(test):
    """The truth of a test that is a literal or ``not`` of one, else None."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = constant(test.operand)
        return None if inner is None else not inner
    if isinstance(test, ast.Constant):
        return bool(test.value)
    return None


def own_break(loop):
    """Whether a ``break`` of ``loop`` itself lies in its body."""
    pending = list(loop.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Break):
            return True
        if not isinstance(node, LOOPS + SCOPES):
            pending.extend(ast.iter_child_nodes(node))
    return False


def ends_block(statement):
    """The rule of a statement after which the rest of its block never runs."""
    if isinstance(statement, JUMPS):
        return "after_jump"
    if (isinstance(statement, ast.While) and constant(statement.test) is True
            and not own_break(statement)):
        return "constant_branch"
    return None


def block_regions(block, source):
    for statement in block[:-1]:
        rule = ends_block(statement)
        if rule is not None:
            return [span(rule, source, None, block[-1], after=statement)]
    return []


def side_regions(rule, node, source, live):
    """The side of ``node`` (an ``if`` or ``while``) that never runs when its
    test is always ``live``: for a live test the ``else`` side and every arc
    from the test's line that leaves the body, else the body and every arc
    into it. Nothing when the body starts on the test's line."""
    if node.body[0].lineno <= node.test.end_lineno:
        return []
    kind = "outside" if live else "into"
    arcs = {"from": node.lineno, kind: lines_of(node.body)}
    dead = node.orelse if live else node.body
    if not dead:
        return [{"rule": rule, "start": None, "end": None, "lines": None, "arcs": arcs}]
    return [span(rule, source, dead[0], dead[-1], arcs)]


def platform_value(node):
    """The run's value of ``sys.platform``, ``os.name`` or
    ``platform.system()``, which ``node`` names, else None."""
    if isinstance(node, ast.Call):
        name = ast.unparse(node.func) + "()" if not (node.args or node.keywords) else ""
    else:
        name = ast.unparse(node)
    return PLATFORM.get(name)


def prefix_test(test):
    """The run's truth of ``sys.platform.startswith(<string>)``, else None."""
    if not (isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute)
            and test.func.attr == "startswith" and len(test.args) == 1 and not test.keywords):
        return None
    prefix, value = test.args[0], platform_value(test.func.value)
    if value is None or not (isinstance(prefix, ast.Constant) and isinstance(prefix.value, str)):
        return None
    return value.startswith(prefix.value)


def platform_test(test):
    """The run's truth of a test that compares a platform value with a
    string, else None."""
    if isinstance(test, ast.Call):
        return prefix_test(test)
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1
            and isinstance(test.ops[0], (ast.Eq, ast.NotEq))):
        return None
    left, right = test.left, test.comparators[0]
    if isinstance(left, ast.Constant):
        left, right = right, left
    value = platform_value(left)
    if value is None or not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
        return None
    return (value == right.value) == isinstance(test.ops[0], ast.Eq)


def main_guard(node):
    test = node.test
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq)):
        return False
    return {ast.unparse(side) for side in (test.left, *test.comparators)} == {
        "__name__", "'__main__'"}


def not_implemented(node, source):
    body = node.body
    if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Raise):
        return []
    raised = body[0].exc
    raised = raised.func if isinstance(raised, ast.Call) else raised
    if not (isinstance(raised, ast.Name) and raised.id == "NotImplementedError"):
        return []
    if not source.opens_line(body[0]):
        return []
    return [span("not_implemented", source, body[0], body[0])]


def node_regions(node, source, module):
    """The regions the rules find at ``node``."""
    found = []
    for field in ("body", "orelse", "finalbody"):
        block = getattr(node, field, None)
        if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
            found += block_regions(block, source)
    if isinstance(node, (ast.If, ast.While)):
        truth = constant(node.test)
        if truth is not None:
            found += side_regions("constant_branch", node, source, truth)
    if isinstance(node, ast.If):
        selected = platform_test(node.test)
        if selected is not None:
            found += side_regions("other_platform", node, source, selected)
        if node in module.body and main_guard(node):
            found += side_regions("main_guard", node, source, False)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        found += not_implemented(node, source)
    return found


def regions(path):
    with tokenize.open(path) as handle:
        text = handle.read()
    module = ast.parse(text, path)
    source = Source(text)
    return [region for node in ast.walk(module) for region in node_regions(node, source, module)]


def code_shape(code):
    """What a compile fixes beside the instructions, by nested code: names,
    local, cell and free names, flags and argument counts."""
    return (code.co_name, code.co_flags, code.co_argcount, code.co_posonlyargcount,
            code.co_kwonlyargcount, code.co_names, code.co_varnames, code.co_cellvars,
            code.co_freevars,
            tuple(code_shape(const) for const in code.co_consts if isinstance(const, types.CodeType)))


def positionless(code):
    """``code`` with its first line 1 and an empty line table, recursively."""
    consts = tuple(positionless(const) if isinstance(const, types.CodeType) else const
                   for const in code.co_consts)
    table = {"co_linetable": b""} if hasattr(code, "co_linetable") else {"co_lnotab": b""}
    return code.replace(co_firstlineno=1, co_consts=consts, **table)


def names(code):
    """The names a code object's ``==`` leaves out from Python 3.11 on."""
    return (getattr(code, "co_qualname", None), code.co_varnames, code.co_cellvars, code.co_freevars,
            tuple(names(const) for const in code.co_consts if isinstance(const, types.CodeType)))


def compiled(text, filename, optimize):
    """The module ``text`` compiles to with ``optimize``, or None when it
    raises an error or a warning."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        try:
            return compile(text, filename, "exec", dont_inherit=True, optimize=optimize)
        except Exception:
            return None


def inside(region, position):
    return region["start"] is not None and region["start"] <= position < region["end"]


def mutant_rule(position, spec, original, mutated):
    """The first rule that excludes a mutant at ``position`` whose module
    compiles to ``mutated``, else None."""
    regions, order = spec["regions"], spec["order"]
    dead = any(region["rule"] in ("after_jump", "constant_branch") and inside(region, position)
               for region in regions)
    if dead and code_shape(mutated) == code_shape(original):
        return "on_unreachable_line"
    if positionless(mutated) == positionless(original) and names(mutated) == names(original):
        return "compiler_equivalent"
    likely = [region["rule"] for region in regions
              if region["rule"] in ("main_guard", "other_platform", "not_implemented")
              and inside(region, position)]
    return min(likely, key=order.index) if likely else None


def operator_arguments(raw):
    """The operator's arguments as the session stores them, JSON within JSON."""
    value = json.loads(raw) if raw else {}
    return json.loads(value) if isinstance(value, str) else value


def diff_of(original, mutated, module_path):
    """The diff Cosmic Ray records for a mutant of one module."""
    import difflib

    return "\n".join(["--- mutation diff ---", *difflib.unified_diff(
        original.split("\n"), mutated.split("\n"), fromfile="a" + str(module_path),
        tofile="b" + str(module_path), lineterm="")])


def mutants(spec_path):
    import sqlite3
    from pathlib import Path

    from cosmic_ray.mutating import mutate_code
    from cosmic_ray.plugins import get_operator
    from cosmic_ray.util import read_python_source

    with open(spec_path, encoding="utf-8") as handle:
        spec = json.load(handle)
    with sqlite3.connect(spec["session"]) as connection:
        rows = connection.execute(
            "SELECT ms.module_path, ms.operator_name, ms.operator_args, ms.occurrence, "
            "ms.start_pos_row, ms.start_pos_col FROM mutation_specs ms "
            "LEFT JOIN work_results wr ON wr.job_id = ms.job_id WHERE wr.job_id IS NULL").fetchall()
    found, sources = [], {}
    for module_path, operator, arguments, occurrence, line, column in rows:
        if module_path not in sources:
            text = read_python_source(Path(module_path))
            sources[module_path] = (text, compiled(text, str(Path(module_path)), spec["optimize"]))
        text, original = sources[module_path]
        mutated = mutate_code(text, get_operator(operator)(**operator_arguments(arguments)), occurrence)
        code = None if mutated is None else compiled(mutated, str(Path(module_path)), spec["optimize"])
        rule = None if code is None or original is None else mutant_rule([line, column], spec, original, code)
        if rule is not None:
            found.append({"module_path": module_path, "operator": operator, "occurrence": occurrence,
                          "line": line, "column": column, "rule": rule,
                          "diff": diff_of(text, mutated, Path(module_path))})
    return {"mutants": found}


def empty(path):
    from coverage import CoverageData

    CoverageData(basename=path).add_arcs({})
    return {"empty": path}


if __name__ == "__main__":
    try:
        found = {"regions": regions, "empty": empty, "mutants": mutants}[sys.argv[1]](sys.argv[2])
    except (SyntaxError, ValueError, OSError) as error:
        print(json.dumps({"error": f"{type(error).__name__}: {error}"}))
        sys.exit(2)
    print(json.dumps(found if isinstance(found, dict) else {"regions": found}))
