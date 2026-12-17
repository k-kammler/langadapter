# Excluded items

`adapter.tests.excluded_items` lists the items of a target that no
execution reaches, or that a run reaches without effect: its lines, its
branches and, with a mutation engine, the mutants of each catalogue. Each
item names the rule that excludes it and the rule's certainty: `proven` for
a rule that is never wrong for the language and the run's settings, and
`likely` for an estimate. The listing runs no test and measures no mutant.
A measurement still measures an excluded mutant when it includes it, and
records its verdict as for any mutant.

## List the excluded items

```python
import langadapter as la
from langadapter.mutation import Catalogue

found = adapter.tests.excluded_items(la.ExcludedItemsRequest(
    "calc.py", "cosmic_ray", (Catalogue(), Catalogue(name="wong_mathur_selective"))))
if found.outcome is la.Outcome.COMPLETED:
    for item in found.lines:
        print(item.line, item.rule, item.certainty)
    for catalogue, mutants in found.mutants.items():
        print(catalogue, len(mutants))
```

Without an engine the request lists lines and branches only. A listing
that cannot run, or whose tool fails, gives that outcome and its reason,
and its items are unknown: `lines`, `branches` and `mutants` are None. It
never gives a partial result. An adapter that does not list excluded items
reports `unsupported`.

The items use the identifiers of the measurements:

- An `ExcludedLine` is a line as coverage observations list it.
- An `ExcludedBranch` is one `BranchItem` as observations list it, or, where
  the language cannot name a line's branches before a run, a `count` of the
  line's branches with the lines those branches enter (`enters`).
- An `ExcludedMutant` carries the `MutantKey` and the kill-matrix
  `mutant_id` a measurement of its catalogue gives the mutant. Match it to a
  kill matrix's rows by `mutant_id` or by key: a row's `id` can change with
  each session.

A branch that leaves an excluded line is excluded with that line and is not
listed again.

## Coverage over the remaining items

`CoverageObservation.excluding` applies the excluded lines and branches to
an observation of the same target and returns `RemainingCoverage`:

- `remaining`: the observation without the excluded items it did not
  reach. Its `line_percent`, `branch_percent`, `missing()` and
  `missing_branches()` are the values and missing items over the remaining
  items.
- `reached`: the excluded lines and branches the observation covered or
  took. They stay in `remaining`, since the observation shows them
  reachable, and a caller that keeps excluding items across measurements
  can drop them from its list.

```python
result = run.coverage.excluding(found)
print(run.coverage.line_percent, result.remaining.line_percent)
```

The given observation keeps the values over all items. An excluded item the
observation does not list is ignored: a line that the interpreter compiles
away is no statement of the run.

A count works on its line's branches that remain after the untaken exact
items. Its number drops by those exact items, at least to 0 and at most to
the line's branches. It is reached when the observation covered a line it
enters, or took more of the line's branches than the count leaves, and then
it removes nothing. Otherwise it removes that many untaken branches of its
line.

The application reads only the target, the outcome, the lines and the
branches, and never a rule or a certainty. A program may build its own
`ExcludedItems`, such as a user's marks under a rule name of its own, and
apply it in the same way.

`CoverageObservation.from_coverage_matrix(matrix, target)` reads a coverage
matrix that `to_coverage_matrix` wrote back into an observation, for a
program that keeps only the matrix. The caller names the target's
`FileIdentity`. The reader refuses another schema version, and a matrix
without its `lines` and `branches` lists.

## Rules

| Rule | Certainty | Excludes | Languages |
| --- | --- | --- | --- |
| `after_jump` | proven | the code of a block after a jump: `return`, `raise`, `break` or `continue` in Python, `return`, `goto`, `break` or `continue` in C | Python, C |
| `constant_branch` | proven | the side of an `if` or `while` whose test is a literal, or `not` of one, that never runs, and its arcs. In C the condition of an `if`, `while` or `for` is `0`, `1` or `!` of one | Python, C |
| `on_unreachable_line` | proven | the mutants inside the code these two rules exclude | Python, C |
| `compiler_equivalent` | proven | a mutant whose compiled code equals the original's: Python's module apart from positions, C's function in Mull's build | Python, C |
| `main_guard` | likely | the body of `if __name__ == "__main__":` and the arc into it | Python |
| `other_platform` | likely | the side of a test of `sys.platform`, `os.name` or `platform.system()` that the run's platform does not select | Python |
| `not_implemented` | likely | a function body that only raises `NotImplementedError` | Python |
| `enum_default` | likely | the lone `default` of a switch whose case labels name every constant of one enumeration, and a count of 1 branch on the switch's line that enters it | Java, C |
| `abort_guard` | likely | a block whose only statement calls `abort()`, `assert(0)` or `__builtin_unreachable()`, and a count of 1 branch on its condition's line that enters it | C |

An item that several rules match names the first in the table's order. No
rule excludes an `if TYPE_CHECKING:` block, a branch on a value a test can
set (apart from `other_platform`, which is likely only), or an item that
no suite reached.

## Python

The listing reads the target with the project's interpreter, its flags and
its environment, so that the grammar, the platform values and the
optimization level are the run's. Lines and arcs are named as coverage.py
lists them for a run that covers nothing. Cosmic Ray's mutants come from
the measurement's own configuration, `cosmic-ray init` and its operator
filter, and each mutant is applied as Cosmic Ray applies it.

- `after_jump` and `constant_branch` exclude code by its position. A line
  that also holds the jump, or a test and its body on one line, is not
  excluded. `assert False` and a call such as `sys.exit` are not jumps.
- `on_unreachable_line` takes a mutant inside such code only when its
  module compiles without an error or a warning, with the same names,
  scopes and flags as the original's.
- `compiler_equivalent` compares the compiled modules apart from line and
  column information. Equivalence means equal behavior: a test that reads
  a traceback's line, a frame's line or the module's source text lies
  outside it. Under `-O` a mutant of an `assert` statement is equivalent.

## Java

javac refuses a statement after a jump and emits no code for the dead side
of a constant condition, so Java has no proven rule. `enum_default` takes a
switch whose case labels name exactly the constants of one enumeration the
project's sources declare, when its `default` label stands alone and the
group before it ends in `break`, `return`, `continue`, `throw` or `yield`.
JaCoCo numbers a line's branches only from a run, so the branch to the
`default` is a count of 1 on the switch's line. A test can still reach the
`default`, through a mock of the enumeration or a class compiled against
another version of it, so the rule is likely.

The excluded mutants come from the measurement's own PIT session over a
suite that holds no test, run only when a switch qualifies. PIT then
reports every mutant of the catalogue without running it, keyed as a
measurement keys it.

## C

The listing reads the target with tree-sitter-c. With Mull it compiles the
target as a mutation run does, with the run's flags and the catalogue's
operators, one build per catalogue, and reads the mutants from the object's
`.mull_mutants` sections with binutils' `readelf`. It links nothing and
runs no test, and each mutant carries the key and the id a mutation run of
the same catalogue gives it. On macOS the operation reports `unsupported`.

- `after_jump` excludes the code of a block after the jump, up to a
  statement that holds a label of any kind at any depth, or a preprocessor
  directive. A jump inside a preprocessor conditional region gives
  nothing, since its `#else` group can be the live path.
- `constant_branch` takes the conditions `0`, `1` and `!` of one only,
  written as such. A macro, another literal and a construct with a label
  inside give nothing.
- tree-sitter-c reads the source before preprocessing, so a macro may
  expand to a label it does not see. The listing reads the macros of the
  target and of the project headers it includes, by a quoted or an
  angle-bracket name. `after_jump` ends before a statement that invokes
  one, and `constant_branch` gives nothing for a construct that invokes
  one.
- Only the lines whose code lies wholly inside the excluded code are
  excluded. GCC emits no code after a jump or for a constant condition at
  the coverage build, so gcov lists none of those lines, and the two rules
  lower no coverage value. clang does emit the bodies of `while (0)` and of
  a `for` loop whose condition is 0, and Mull mutates them, so their
  mutants carry `on_unreachable_line`.
- `compiler_equivalent` compares a mutant's function with the original
  copy Mull keeps beside it in the same object, decoded with `objdump`,
  call and jump targets by symbol. The same instructions run while the
  mutant is switched on. A build without optimization (`-O0`) gives none,
  so the rule finds mutants only when the project's flags optimize.
- `enum_default` reads the enumerations of the target and of the project
  headers it includes. A test can pass another value by a cast, so the
  rule is likely.
- `abort_guard` counts its branch only when the condition holds no `&&`,
  `||` or `?:`. A death test, or a test program with an `abort` of its
  own, reaches the block, so the rule is likely.

GCC does not document which ordinal a switch's or a condition's branch
gets, so both likely rules give a count of 1, not a named branch.
