# Changelog

Each release's changes, newest first.

## 0.2.1

Bug-fix release. It changes:

- LangAdapter is under the Apache License 2.0. Versions up to 0.2.0 are under
  the MIT License. Whoever passes LangAdapter on also passes on the
  attribution in its `NOTICE` file and marks the files they changed.
- A coverage run, per-test evidence and a mutation run of a Python suite
  leave out pytest-cov's tracer and pytest-xdist's workers where the
  project's pytest loads them
  ([pytest options](guide/settings.md#pytest-options)). With `--cov` or
  `-n` in the project's options a run completed with a line coverage of 0,
  and `--cov-fail-under` ended a coverage run and refused a mutation run.
- `PytestOptions.leave_out_timing_plugins` passes no flag of a plugin that
  the project's options keep from loading (`-p no:xdist`), which pytest
  refused.

## 0.2.0

Breaking release: code that uses any of the names below must change.
Derived mutation results are removed, and every suite is measured. It
removes:

- Derivation, from `langadapter.mutation`: `MutationRun.derive_for_tests`,
  `MutationRun.derivation`, `restrict_kill_matrix`, `derivation_rule`,
  `killed_under`, `DerivedVerdict`, `Derivation`, `DERIVATION_ASSUMPTION`
  and the constants `RULE_NOT_KILLED`, `RULE_NON_VIABLE`,
  `RULE_WITHOUT_NAMED_TEST`, `RULE_KEPT_KILLER`, `RULE_COVERED_LINE`,
  `RULE_TIMEOUT_WITHOUT_LINE` and `RULE_NO_KEPT_KILLER`. Measure a subset
  of a suite as a suite of its own with `session.run` instead.
- Pooled staging: the operation `adapter.sources.stage_pool`, the methods
  `PythonAdapter.stage_pool`, `JavaAdapter.stage_pool` and
  `CAdapter.stage_pool`, and from `langadapter.sources` `PoolMember`,
  `StagedPool`, `StagedFile`, `check_members`, `check_setup` and
  `unique_paths`. Measure each of several suites with `session.per_suite`
  instead ([Per-suite verdicts](guide/mutation-sessions.md#per-suite-verdicts)).
- The resolution record: `MutationResolution`, `resolution_of`,
  `MutationRun.resolution`, `MutationOperations.resolution_methods` and
  `OperationCapability.resolution_methods`, with the setup report's key
  `resolution_methods`, since every result is measured.
- Kill-matrix keys: a run writes no `derived` or `resolution` key on the
  matrix and no `derived` or `killers_incomplete` key on a row.
- The Python adapter's recognition of the determinism instrument that
  earlier generated suites carried in their setup file. Such a setup file
  runs as the project's own: no run names an instrument, a run as
  delivered with a session seed accepts it, and a run loads the adapter's
  journal and leak plugins beside it. `ObservationIdentity.instrument`,
  `SideEffects.instrument` and `SideEffects.instrument_source` stay, and
  no adapter of this library sets them.
- `WarmedSuiteBenchmark.comparison`, which was always `not_assessed`.

A run of the kept tests as a suite of their own measures what
`derive_for_tests` derived:

```python
import langadapter
from langadapter.mutation import MutationRequest

kept = langadapter.Suite(suite.root, ("test_first.py",))
with adapter.mutations.open_session("cosmic_ray") as session:
    run = session.run(MutationRequest("calc.py", kept))
```

A kill matrix stored by an earlier version keeps its `derived`,
`resolution` and `killers_incomplete` keys, and no reader reads them.

It adds:

- The test operation `adapter.tests.excluded_items`, which takes an
  `ExcludedItemsRequest` and returns `ExcludedItems`: a target's excluded
  lines, branches and mutants, each an `ExcludedLine`, `ExcludedBranch` or
  `ExcludedMutant` with the rule that excludes it and its certainty,
  without a test run. An adapter provides it through the hook
  `excluded_items`, and without the hook the operation is unsupported.
- `CoverageObservation.excluding`, which applies excluded lines and
  branches to a coverage observation and returns `RemainingCoverage`: the
  observation over the remaining items and the excluded items it reached.
- `CoverageObservation.from_coverage_matrix`, which reads a coverage matrix
  of schema 1 back into an observation.
- The Python adapter lists its excluded items with the project's
  interpreter, coverage.py and Cosmic Ray, by the rules `after_jump`,
  `constant_branch`, `on_unreachable_line`, `compiler_equivalent`,
  `main_guard`, `other_platform` and `not_implemented`
  ([Excluded items](guide/excluded-items.md)).
- The Java adapter lists its excluded items by the rule `enum_default`,
  with the mutants from a PIT session over a suite that holds no test.
- The C adapter lists its excluded items by the rules `after_jump`,
  `constant_branch`, `on_unreachable_line`, `compiler_equivalent`,
  `enum_default` and `abort_guard`, with the mutants read from the object
  of a mutation run's compile. On macOS it reports `unsupported`.
- C projects on macOS. The C adapter runs on Linux and macOS, and on
  macOS it takes Homebrew's GCC: the refusal of Apple's clang names
  `gcc-N`, and a utest.h program is line-buffered without `stdbuf`. On
  macOS a run whose tests would get a `DYLD_` variable and a nonempty
  `c_address_space_limit` are missing setup, and a benchmark with a
  processor set is unsupported.
- Python and Java projects on a Mac. A mutant's run asks for the
  open-file limit macOS allows and keeps the normal run's `DYLD_`
  variables, Apple's `java` launcher runs the JDK it names, and the setup
  questions skip Apple's `python3` stub.
- `langadapter toolchains` names a Mac `macos-<major>` and has a part per
  language for macOS 26 and 27 on Apple silicon.

This release has not run on a Mac ([Tested environments](reference/tested-environments.md#macos)).

It changes:

- A Java project on JUnit Platform before 1.10 (JUnit Jupiter 5.9 or
  older) runs its tests through its platform's console launcher, which has
  no `execute` subcommand.
- `langadapter check` takes `LANGADAPTER_MAVEN`, `LANGADAPTER_GRADLE` and
  `LANGADAPTER_BUILD_JAVA_HOME` from its own process, and a launcher it
  cannot find says why.
- A Java context that names no JDK raises no `AttributeError`: a run, the
  capability probe and a mutation session read missing setup and say what
  to select, and the toolchain identity refuses with that reason.
- Without a C compiler, a run, the capability probe and the operations
  that run commands give the setup check's reason.
- A cancel of a supervised Linux command is written once a lease renewal
  that holds the control writer ends, also when the renewal fails.
- On macOS a process group that answers `EPERM` because its members have
  ended counts as ended, not as a failed cleanup.
- After a failed close of a Linux command whose helper had ended, the
  helper's pipes are closed.
- A C suite run, benchmark or per-test evidence whose target does not
  compile with its build's flags ends as `collection_failed`, as a Python
  target that does not import, not as `infrastructure_failure`, and a
  suite run carries the diagnostic `compile_error`. Its reason and error
  lines stay the same.
- A mutation session refuses a run or a per-suite run whose target lies
  outside the project with `InvalidRequest`, before the engine sees it, for
  every engine.
- A mutant's key names its file with forward slashes on Windows too, as
  the mutant's id does. A key that an earlier version stored on Windows
  with backslashes differs from the key of the same mutant now.
- `ProjectSetting` refuses a kind other than `path`, `executable`, `choice`
  and `text` with `InvalidRequest`, so an adapter declaring one does not
  load. `langadapter check` with such an extension exits with status 2 and
  says `langadapter check: item: FILE: InvalidRequest: kind: the kind
  'KIND' of NAME is not path, executable, choice or text`. The conformance
  checks name a coverage run whose coverage of the example's target holds
  no statements.
- A Python operation that reaches its timeout while the stopped command
  may still run raises that timeout, which names the command, in place of
  a `timed_out` result or a timeout status, as Java's benchmark does: the
  collection, a suite run, a per-test evidence run, a benchmark
  repetition, `validate_source`, `prune_collection_breakers`, the
  excluded-items listing, the tool check's collection and
  `provision_runtime`, which then keeps the environment's directory. A
  stopped command that ended still gives `timed_out`.
- A C operation whose command reaches its timeout, or fails, while the
  stopped command may still run raises that error, as the Python
  operations do: a build step, a compile or link, a test program's listing
  and run, a test's run, ctest's listing, a benchmark's processor read and
  repetitions, the excluded-items listing and the search for refused
  counts. A raised timeout names the command. A mutation run first waits,
  up to the end of its wall clock, until such a command of its test runs
  is disposed of, so that the mutant counts as timed out. When the command
  is not disposed of by then, the run raises the timeout. A stopped command
  that ended still gives `timed_out`.
- `WarmedBenchmarkIdentity.jvm_args` is named `runtime_args`: the arguments
  of each fork's runtime, for Java the project's test JVM arguments, then
  the context's interpreter flags. Code that passes or reads `jvm_args`
  uses `runtime_args`.

## 0.1.1

Bug-fix release. It changes:

- On systems other than Linux, the C adapter's runs, operations and
  capability probe report first that the C adapter runs on Linux only in
  this version, on Windows in WSL.
- The C adapter has a setup check: `inspect_project` and `verify_project`
  report the compiler with its gcov, the extra's modules, `stdbuf`, `prlimit`
  and Mull with its clang, each with its next step. The tool check starts
  each tool once.
- `langadapter check` names first why a language does not run on this
  system (`Report.system_issue`), reads no consumer as ready there and ends
  with status 1.
- When Java's tool check could not resolve the build, its report says
  which steps it left to the first run, and its next step names a tool
  check that may download or a run with network access.
- A Java tool check that may download (`allow_acquisition`) also downloads
  and starts JaCoCo and PIT once, so a new machine completes the check
  without a run.
- `langadapter --version` prints the installed version.
- A toolchain part's refusal names `langadapter toolchains LANGUAGE`, and
  the C part's install line updates the package lists first.
- The toolchains guide says what each part's closing check runs: the
  example's tests, their coverage and a mutation session.
- Messages and some texts in results read as plain sentences with the
  same meaning, among them a derived kill matrix's assumption, Java's
  setAccessible review flag, the note on a zero elapsed time and the time
  scopes of C benchmarks.

## 0.1.0

First public release. It provides:

- the distribution and import package `langadapter` with the base class
  `LangAdapter`
- Python and Java adapters with suite runs, coverage, per-test evidence,
  collection, delivered-suite checks, benchmarks and mutation sessions
- Java projects built with Maven or Gradle and tested with JUnit 4, 5 or 6,
  with JaCoCo for coverage and PIT for mutation, and Java tests run with
  assertions on unless the build turns them off
- C projects on Linux (`langadapter.c`, with the extra `langadapter[c]`),
  tested with utest.h, pytest for a C file built into a Python extension, the
  project's own test programs or ctest, with gcov for coverage and Mull for
  mutation
- warmed JVM timing for Java suites, locally and in Linux containers
  (not tested in containers)
- prepared project copies (`prepare_project`), locally and in Linux
  containers you run yourself, while an adapter created on the original
  context runs in place
- an environment inside the project, such as its own `.venv`, admitted in a
  prepared copy's values on the host when nothing in its site directories leads
  into the project outside it, and left out of the copy
- a quick check and a tool check, with a next step for every item they could
  not confirm, where the tool check also tries a run's steps in a copy of the
  project without running a test: for Java resolving the build (offline unless
  the request allows acquisition, and only with acquisition where the build's
  launcher is a wrapper, which may first download its build tool), compiling
  and discovering the tests and starting JaCoCo and PIT where an operation
  needs them, and for Python collecting the tests and checking where they
  import the project from
- source operations and structural source metrics for Python, Java and C, which
  report a source their parser cannot read as unreadable (`PARSE_ERROR`)
- merging two test files of a language with `sources.merge_sources`, which
  checks the merged file with the project's own tools and refuses a pair it
  cannot merge
- removal of what keeps a test file from loading, by each language's own
  unit, which the adapter declares: for Java, the declarations javac rejects
  and a static initialization that throws
- per-test evidence that names the tests a measuring run's failure is
  pinned on (`PerTestEvidence.stopping_tests`), and removal of named
  tests from a test file in Python, Java and C (`sources.prune_tests`),
  so that a program can remove the tests a measurement names
- extensions named by a file or an installed module (`load_extension`,
  `resolve_extension`), each adding a language or a metric provider, which
  it names as `langadapter_language` or `langadapter_metric_provider`, with
  no installation or registration step, its file found without running it
  and recorded with its SHA-256 (`Extension`, `Registration.extension`), a
  module that only its package's code makes findable told apart from a
  missing one (`ExtensionFoundOnlyByImport`), and a consumer's requirement
  profile as the file `langadapter_profile.json` in its module's
  directory, found without importing it
  (`consumers.Installed.profile_files`)
- a check of a language from the command line (`langadapter check
  LANGUAGE`), with `--extension ITEM` to load the extension that adds it,
  `--for` to check it against a consumer's levels, named by its module or by
  its requirement profile file, with forward slashes or the system's
  separator, and
  `--example DIR` to run the language's suite on an example directory's test
  files, which exits with status 1 when a hook reads failing. Each fact and
  hook reads present, default used (such as `kill_tokens`, whose default
  gives each killing test its mutant's token), missing, failing or not
  checked with the reason, and the check ends with the counts of each
- registration of adapters in code (`register`), with a conformance check
- `langadapter toolchains LANGUAGE...`, which installs the named languages'
  tools on Ubuntu 24.04 on x86_64, also in WSL and in a container, and proves
  each with `langadapter check` on an example
  ([Install the toolchains](guide/toolchains.md))
- metrics requested by name in any language (`STANDARD_METRICS`,
  `sources.metric_definitions`), a language package's own metric providers,
  the project's source files, call statistics estimated by name, and suite
  profiles for Python with cProfile
- a Python run that leaves out the plugins changing its time
  (`PytestOptions.leave_out_timing_plugins`): pytest-cov's tracer,
  pytest-xdist's workers and pytest-benchmark's measurement, where the
  project's pytest loads them, with the project's own options for them
  kept valid
- a Python run and mutation session that remove the empty `.benchmarks`
  directory pytest-benchmark makes in the project root when they made
  it, so neither writes into the project, while a storage that was there
  before or holds saved results stays
- the project's own test files as its runner configures them
  (`project_test_files`), for Python bounded by the configuration's
  `testpaths`
- mutation results for several test suites of one source file, each the
  result a run of that suite alone gives, with a conformance check that a
  faster way of computing them gives the same results
- `CancelScope`: stopping any operation from another thread, with
  `OperationCancelled` in place of a result
- `recovery_owners(error)`: the owners whose cleanup an exception leaves
  unconfirmed, such as a mutation session, a prepared copy or a command still
  unresolved, each once
- commands on macOS and other POSIX systems, expected to work but not
  tested, in a process group without confirmed cleanup (a warning,
  observations record it)

### How results are measured

- When the per-mutant time limit ends a mutant's run in the middle of a
  test, that test is recorded. A test that failed before the limit counts
  as the mutant's killer.
- A Python test's coverage includes its fixtures' setup and teardown. A
  fixture shared by several tests counts for the first of them, and its
  teardown for the last.
- Every saved mutant row carries the mutant's `key`, which names the same
  mutant in every run of one target and catalogue, as
  [Mutation sessions](guide/mutation-sessions.md) describes.
- A Python run that imported the module under test from another file is
  refused, since its coverage would be wrong. In a prepared copy, a run that
  names no module under test is refused too when its tests executed one of
  the copy's modules from a file outside the copy, such as the original
  project's. A mutation run whose suite fails without a mutant is refused as
  well, since every mutant would count as killed.
- A Python run without a bytecode store, such as a run in the project directory
  itself, compiles into a cache directory of its own, so a source rewritten
  within the same second at the same size runs as it is written.
- A run with a collection error or without tests reports its coverage as
  absent (`coverage` is `None`).
- A Python environment provisioned for a requested version is kept per set
  of its inputs, the requirements file's location among them: a
  provisioning with other inputs makes another environment beside it and
  removes none in use. A relative entry in the requirements file resolves
  against the file's directory.
- A Cosmic Ray result without a test outcome counts as untested, and so
  does an incompetent one (status `untested`, subcategory `INCOMPETENT`),
  where running the tests or applying the mutation raised. Cosmic Ray's
  cr-rate counts it as killed. A failed request to an HTTP worker or an
  incompetent result marks the run incomplete, a job waits for its
  worker without a limit of its own, and a run whose session has a stopped
  worker stops before its first mutant.
- In a container, a stopped Cosmic Ray launcher writes the target the local
  distributor mutates back before it exits, and the session restores it
  from the original's copy beside the session when the launcher ended
  first.
- When `cosmic_ray_local_session_dir` (`CosmicRaySettings.local_session_dir`)
  names a node-local directory, a Cosmic Ray session without `session_dir`
  keeps its live database below it, and a directory that cannot hold it
  refuses the run rather than moving the session.
- In a mutation score, an untested mutant counts as not killed. A mutation
  run that measured nothing, because a step failed or the suite does not
  pass, is not complete (`run.complete` is `False`). A kill matrix marked
  incomplete has no score, and
  `langadapter.mutation.matrix_lower_bound_percent` gives its lower bound.
- A kill matrix of schema version 3 names each mutant's status with one
  word and constant: killed, timeout, non_viable, survived, untested or
  skipped (`KILLED_STATUS` and the others). The detected mutants, those of
  `DETECTED_STATUSES`, are the class `MutationClass.DETECTED`, a non-viable
  one with the subcategory `NON_VIABLE`, and the summary counts them under
  `detected`. A suite without a result for a mutant has the per-suite
  verdict `untested`. `upgrade_kill_matrix` reads a matrix of an earlier
  schema version in these words, and every reader of the module reads
  through it. A C mutant under which the Python extension did not load,
  killed in such a matrix, reads as non_viable, as the C engine records it.
- The rules for valid generated tests are each language's own.
- A Python run can record the tests that add, rebind or remove a name of
  the module under test, or that change numpy's error or print settings or
  xarray's options when those are loaded (`record_leaks`), also a run as
  delivered. The record comes from a read-only observer loaded on the
  command line, which compares each test's start and end and restores
  nothing, so a test that undoes an earlier test's change is listed too.
  A run as delivered takes the module under test, the timeout journal, the
  caller's traceback and its first-failure stop.

### Requirements

- Python 3.10 or newer for the library, tested with 3.10 to 3.14, on
  Windows or Linux. macOS is expected to work, but this release has not run
  on a Mac.
- For a Python project: pytest in the project's environment, with coverage
  and Cosmic Ray for coverage and mutation. Tested with pytest 8.1.1,
  coverage 7.6.8 and Cosmic Ray 8.4.1, on Python 3.14 and 3.15 with
  pytest 8.4.2 and coverage 7.16.2, and project Python 3.10 to 3.15.
  Python 3.9 is expected to work. The library itself is not tested on
  Python 3.15, as [Tested environments](reference/tested-environments.md#not-tested)
  describes.
- For a Java project: JDK 11 or newer, tested with 11, 17, 21, 25, 26 and
  27, and the project's Maven or Gradle build. The library downloads the
  JUnit launcher, JaCoCo and PIT on first use, unless
  `LANGADAPTER_JAVA_TOOLS_OFFLINE` is set to 1.
- For a C project: Linux, the extra `langadapter[c]`, GCC 7 or newer with its
  gcov, and for mutation Mull with clang of the same LLVM release, as
  [Tested environments](reference/tested-environments.md#c-projects) states.

[Tested environments](reference/tested-environments.md) lists the tested
combinations in detail.

### Known limitations

- Some Python source operations read the project's code with the Python
  that runs the library, so code written for a newer Python than that one
  can be refused.
- Adding a language takes an adapter with several capability groups, as
  [Add a language](extending/add-a-language.md) describes.
- A Java project with both Maven and Gradle build files is refused.
- C runs have the limits that [C projects](guide/c.md#known-limits)
  lists, such as how a crash is blamed on a test.
- Conda, uv, Poetry and Pipenv environments were not tested beyond their
  interpreter.
- On macOS and other POSIX systems, the library cannot confirm that every
  process a command started has ended.

### Documentation

The guides and the API reference are on the
[documentation site](https://k-kammler.github.io/langadapter/), starting with
[Getting started](https://k-kammler.github.io/langadapter/getting-started/).
They are also in the repository's
[docs directory](https://github.com/k-kammler/langadapter/tree/main/docs)
and installed with the package under `share/doc/langadapter/docs`.
