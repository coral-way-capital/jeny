# Jeny

**Your favorite code janitor**

Jeny 0.18.0 is a code scanner written in Blood. It checks TypeScript,
JavaScript, Rust and Blood, even in a mixed repository. The Linux x86-64
release is one statically linked executable. Static checks need no language
tools, plugins, configuration, model or network access. Git comparisons
and history rankings use the local `git` executable. Comparing two explicit paths still works
with Jeny alone.

Add `--ai` to ask a local **Inkling 2 Mini** model for a second opinion.
Jeny can launch it for a single request and shut it down afterward. The model
is optional and installed separately. AI notes never change a CI verdict.

## Install on Linux x86-64

Download the executable and checksum list from the [v0.18.0 release](https://github.com/coral-way-capital/jeny/releases/tag/v0.18.0)
into an empty directory. The archive on that page also includes the
examples, source and tests.

```sh
base=https://github.com/coral-way-capital/jeny/releases/download/v0.18.0
name=jeny-0.18.0-linux-x86_64
curl -fLO "$base/$name"
curl -fLO "$base/SHA256SUMS"
sha256sum --ignore-missing --check SHA256SUMS &&
  install -Dm755 "$name" "$HOME/.local/bin/jeny"
"$HOME/.local/bin/jeny" --version
```

The examples below assume `$HOME/.local/bin` is on `PATH`.

## Pick a cleanup and check it

Run from a clean repository root to use HEAD as your baseline. Jeny selects
one task by default. Your existing coding agent can consume the JSON, make
a change and ask Jeny to check the result. Jeny saves no task database.
An unscoped queue may rank a hotspot outside your cleanup first. Use
`jeny next --path 'src/**' --json` to narrow the queue before selecting
the top result. `summary.available_tasks` counts the tasks in scope and
`summary.selected_tasks` counts the tasks returned.

```sh
jeny next --json
jeny next --agent inkling --json
jeny fix --agent codex --preview
jeny fix --agent agy --preview
jeny verify JNY-... --json
```

Replace `JNY-...` with the ID from `next`. To have Jeny request the edit,
choose `jeny fix --agent inkling --patch` for a local model or explicitly
select `--agent codex`, `--agent claude` or `--agent antigravity` to use an
installed CLI. Antigravity also accepts `--agent agy`. See the
[Antigravity setup and examples](COMMANDS.md#google-antigravity-cli).
Jeny prints patches for review and leaves your working files alone.
Cloud CLIs can send the selected input to their providers and use your
account. Review `--preview` before sharing any code. No model is needed
to get a task, inspect a preview or verify your own edit.

A `static-pass` means the target improved and the static checks passed.
Only a successful test command on both versions earns `verified`. The
optional `--test PROGRAM` executes code in temporary source-only copies.
Use trusted code and tools. See [agent workflow](COMMANDS.md#agent-workflow)
for a complete demo and the limits of these checks.

## Review your Git changes

Run `jeny review` anywhere inside a Git working tree. These examples assume
`jeny` is on your PATH. You can also invoke the binary by its absolute path.

| Command | Compares |
| --- | --- |
| `jeny review` | HEAD with local files, including staged and unstaged edits and non-ignored untracked files |
| `jeny review --staged` | HEAD with the index, ignoring later edits on disk |
| `jeny review --since main` | Local files against the merge base of `HEAD` and `main`, using its upstream when `main` is behind |
| `jeny review --last` | The first parent of HEAD with HEAD, ignoring local edits |

```sh
jeny review --explain
jeny review --since main --function src/cart.ts:total
jeny scan --changed-since main --path 'src/**' --top 3
jeny review --staged --ai-preview --intent "Preserve cart discounts"
jeny review --staged --ai --intent "Preserve cart discounts"
jeny review --last --fail-on-findings --json
```

Jeny reads local Git objects and uses the repository root for paths. You
need no second checkout, stash or saved Jeny snapshot. The report names
the two versions, counts changed source files and lists them with `--explain`.
Use `--exact-ref` to compare directly with the specified revision. Review
focuses on changed code by default. Use `--all-files` to see indirect
findings elsewhere. Each review finding includes `changed_file` in JSON.
Read [Git review](COMMANDS.md#git-review) for scope, exclusions and CI behavior.

## Read a report

`scan`, `check`, `improve` and `metrics` show rule counts and five ranked
items by default. `--top N` changes the text limit. For `scan`, `check` and
`metrics`, `--explain` shows up to 20 entries per section by default. Add
`--functions` for the complete listing. Add `--line-ranges` to see the
source lines counted for each reported function in text or JSON. JSON and
exit codes cover all matching results, including those beyond the text limit.

A complete scan shows a 0–100 health score and the points lost to
function limits, duplication, other findings and dependency cycles.
Penalty saturation shows how close each component is to its cap.
For an incomplete scan, JSON keeps `score` and `health` as `null` and
explains why in `score_unavailable_reason`.
Review shows both snapshots and uses each revision's own allowlist
for its health score. Use the same settings when comparing scores.
The [score formula and filters](COMMANDS.md#summaries-and-health)
explain the numbers and how to narrow the report.

## Try Jeny in a minute

For a source checkout, [build Jeny](#build-and-verify) first. You can also
run these examples from the extracted Linux release. Only `bin/jeny` is
needed to analyze your own project.

```sh
./bin/jeny improve demo --explain
./bin/jeny review demo demo-after --explain
./bin/jeny prune demo-after --explain
./bin/jeny metrics showcase/src/orders.ts --explain
./bin/jeny drift showcase --explain
./bin/jeny coupling showcase --explain
```

| Question | Command | Result in the included examples |
| --- | --- | --- |
| Which cleanup is worth doing first? | `improve [PATH]` | The unused import in `cart.ts` points to a complete copy of the same calculation. Keeping the wrapper can save eight code lines. |
| What changed? | `review BEFORE AFTER` | In `delivery.rs:6`, the comparison now accepts 25. Try 24, 25 and 26. |
| Which code might be unused? | `prune [PATH]` | Only a historical test reaches `retired_rate`. Production code reaches `current_rate`. |
| What contributes to complexity? | `explain [PATH]` | See which branches and nesting levels contributed to a function’s complexity. |
| What issues are present? | `scan [PATH]` | The original four-file demo has five findings. |
| What makes a function harder to follow? | `metrics [PATH]` | Counts decisions by kind, overlapping local variables and visible operations. |
| Which files depend on each other? | `coupling [PATH]` | Summarizes cycles and boundary violations. Use `--explain` for bounded details, `--top N` to change the limit and `--json` for the selected graph. |
| Where have two copies diverged? | `drift [PATH]` | Finds similar calculations with one different operator, method or value. |
| Which complex functions change often? | `hotspots [PATH]` | Ranks functions by first-parent Git history, defaulting to 90 days. |
| Should CI pass? | `check [PATH]` | Returns 1 if a complete scan finds any issue. |

A single path defaults to `.` and can be a source file or a directory.
For a comparison without Git, supply two local directories or two source
files in the same language, with the older version first. The demo
directories are separate fixtures. Scanning only reads them.

Read the [command guide](COMMANDS.md) for the evidence behind each result,
the matching rules, examples of uncertainty and the JSON fields.

## Try the local AI review

A smaller function can still introduce a bug. The [broken refactor](demo-ai/cart.ts#L4)
passes zero to the shared calculation for every cart. Static review identifies the lost parameter at line 4. Inkling can help
explain the impact and suggest tests.

```sh
./bin/jeny review demo demo-ai --ai-preview --intent "Preserve discounts"
./bin/jeny review demo demo-ai --ai --intent "Deduplicate the cart code. Preserve discounts."
```

The first command shows the selected lines and works with just the binary.
The second uses `~/bin/inkling-server` on demand. If you already have a
trusted local Inkling server running, add `--ai-port 8080` to the second
command. Use only the port of a server you trust with those excerpts.

In a local run, Inkling cited `cart.ts:4` and recommended forwarding
`discount`. Check that `cartTotal([10, 20], 5)` returns `25`. Results can vary.
See the [Inkling setup and data flow](COMMANDS.md#local-ai) for runtime
requirements, scope limits and JSON output.

## Inspect the original findings

```sh
./bin/jeny scan demo --explain
```

The demo has five intentional findings.

| Where | What Jeny found | What to review |
| --- | --- | --- |
| `cart.ts:1` | Unused import `oldTotal` | Keep `formatReceipt`, which is still used. |
| `delivery.rs:1–17` | Cognitive complexity 17, cyclomatic complexity 7 | The `if` on line 6 contributes four points because it sits inside three other controls. |
| `receipt.js:15` | Unreachable statement | Logging happens after the return on line 14. |
| `handling.blood:3–5` | Unreferenced private function `retired_rate` | Verify whether callers outside the scan still need it. |
| `receipt.js:1–11` and `cart.ts:3–13` | 67 shared tokens with six renamed variables | Compare `subtotal` with `sum` and `discount` with `coupon` before deciding whether to share the calculation. |

```sh
./bin/jeny scan examples --explain
./bin/jeny scan ./src --functions
./bin/jeny scan ./src/metrics.blood --no-dead-code
./bin/jeny check . --json > report.json
./bin/jeny --help
```

The original `examples` directory has a 72-token exact copy, a Rust function
with cyclomatic complexity 13, and a Blood function with seven parameters.
Scan the whole project for the best coverage of references.

## Defaults

| Check | Default | Option |
| --- | --- | --- |
| Exact and renamed duplicates | At least 50 tokens and 5 code lines in each copy | `--min-tokens`, `--min-lines` |
| Renamed variables | Enabled for simple bindings | `--exact-only` |
| Cyclomatic complexity | Maximum 10 per function | `--max-complexity` |
| Cognitive complexity | Maximum 15 per function | `--max-cognitive` |
| Function size | Maximum 60 code lines | `--max-lines` |
| Control nesting | Maximum 4 levels of braced control flow | `--max-depth` |
| Parameters | Maximum 6 declared parameters | `--max-params` |
| Simultaneously live locals | Maximum 10 | `--max-live` |
| Kinds of side effect | Maximum 3 | `--max-effects` |
| Possible swallowed exceptions | Empty handlers and sentinel fallbacks, including `{}` | `silent-failure` finding |
| Unreferenced private functions and unreachable statements | Enabled | `--no-dead-code` |
| Unused imports | Enabled for JavaScript, TypeScript and Rust | `--no-unused-imports` |

A metric equal to its maximum passes. Minimums must be positive. Numeric
flags accept whole numbers through 1,000,000. Use `--no-duplicates` to skip
both duplicate checks and reduce memory use.

```sh
./bin/jeny check . --max-complexity 12 --max-cognitive 18
./bin/jeny scan . --min-tokens 30 --min-lines 4
./bin/jeny scan . --exclude fixtures --exclude '*.gen.ts'
```

## How the checks work

Jeny tokenizes source and tracks balanced groups, function boundaries,
local bindings and references. Static analysis reads files without compiling
or running them. Treat findings as review candidates. The scanner has no type
checker, build configuration, macro expansion, or runtime knowledge.

| Language | Extensions | Measured functions |
| --- | --- | --- |
| TypeScript | `.ts`, `.tsx`, `.mts`, `.cts` | Functions, methods, typed and generic arrows, JSX expressions |
| JavaScript | `.js`, `.jsx`, `.mjs`, `.cjs` | Functions, methods, arrows, JSX expressions |
| Rust | `.rs` | Named functions and methods, including generics and lifetimes |
| Blood | `.blood` | Named functions, dotted methods and signatures with effects |

Recognized nested functions have independent scores. The `function-lines`
limit excludes lines belonging only to a nested function or callback.
A line with parent code around a callback counts once in the parent.
Rust and Blood closures contribute to their parent. Ranges are one-based
and inclusive, including the full nested source. Code lines include
signatures and braces and exclude blank and comment-only lines outside literals. A destructured parameter counts once. A Rust receiver
also counts once.

### Complexity

`--functions` shows each function's line, cyclomatic complexity (CC),
cognitive complexity (Cog), size, nesting and parameter count.
`--explain` adds the source line and points for each increment. Two
successive guard clauses score CC 3 and Cog 2. Nest the second `if`
inside the first and CC stays at 3 while Cog rises to 3.

**Cyclomatic complexity** starts at 1. Each `if`, `while`, `for`, `&&`,
`||` and `??` adds one.

- JavaScript and TypeScript add one for each non-default `case`, `catch`,
  conditional `?`, or short-circuit assignment. Optional chaining is excluded.
- Rust and Blood add one for `loop` and propagation `?`. A `match` with
  N arms adds N minus one, with guards counted separately. Blood also
  counts alternatives in `catch` blocks.

**Cognitive complexity** starts at 0. Jeny uses an approximation inspired
by [Sonar's Cognitive Complexity guide](https://www.sonarsource.com/docs/CognitiveComplexity.pdf).
An `if`, loop, `catch`, conditional expression, `switch` or `match` contributes
one plus its enclosing control depth. A switch or match counts once for
the whole construct. Each `else` or `else if` costs one. Jeny adds one for
each run of identical `&&` or `||` operators, a detected labeled jump,
and the first recognized direct recursive call. Operator changes start
a new run. Scoring can differ from other analyzers, especially for
unbraced flow, complex expressions and indirect recursion.

### Duplicate blocks

Jeny compares tokens within and across files. JavaScript and TypeScript
share one comparison group. Rust and Blood each have their own. Whitespace
between tokens and comments are ignored. Jeny finds candidates using rolling
fingerprints and verifies the sequences before reporting them.
Matches stop at recognized test case boundaries. Each fragment must
meet both `--min-tokens` and `--min-lines` on its own.

`duplicate` preserves every token spelling. `renamed-duplicate` allows
consistent renaming of simple parameters and local bindings, including
variables declared before the copied block. For example, `x + x` may
match `a + a` but cannot match `a + b`. Literal values, ordinary member
names and unbound calls stay significant. Destructuring, complex patterns,
unusual scopes and shorthand fields can limit precision.

In scan JSON, `duplicate_id` groups copies with the same normalized tokens
across changes in line numbers, local names and counterpart selection.
`location_id` and `original_id` distinguish individual occurrences using
the group, scan-relative path and starting token offset. If a copy is
paired with another occurrence, its own ID stays the same. Changes to
the matched token range can change the group ID.

The earlier location follows sorted file order. It makes no claim about
authorship. The later copy is reported once per covered region. The index
keeps up to 16 earlier locations per fingerprint. Highly repetitive source
and overlapping groups can have additional copies outside the report.
The counter measures retained copy regions. Tools such as jscpd can count
different clone pairs or overlapping windows, use different thresholds
and normalize other tokens. For a consistent trend, compare Jeny runs
with the same options. Review matches clone content across line shifts.

### Private functions and unreachable statements

Jeny follows references from outside the candidate functions, including
function values used as callbacks and JSX component tags. It can flag a
recursive helper or a cycle that has no other callers.

- Web modules are checked separately. Ordinary scripts share a name
  index. Candidates include top-level unexported function declarations
  and simple assignments of functions or arrows to local variables.
  Calls after semicolon-free arrow declarations, named imports in tests
  and QA scripts, and free calls to shared script helpers count as evidence.
  Unresolved dynamic uses can leave a helper uncertain in `prune`.
- Rust candidates are private top-level functions. Jeny protects `main`,
  public, attributed, external and underscore-prefixed functions, and
  skips methods. Rust references are matched conservatively across files.
- Blood candidates are explicit `priv fn` helpers. Jeny groups references
  by namespace and protects dotted methods, derived functions and foreign
  callbacks. See the [Blood visibility rules](https://github.com/anomalyco/blood/blob/v0.0.24/skills/blood/references/language.md#visibility).

A partial scan, dynamic dispatch, framework entry points, generated callers
or same-named symbols can change these results. Shared reference checks
are withheld when scan warnings make cross-file coverage uncertain.
For unreachable code Jeny marks the first statement after a direct
`return`, `throw`, `break`, `continue` or Blood `fail` in the same block.
It does not try to prove the outcome of every branch.

### Unused imports

Jeny checks individual local names, including ES module aliases,
TypeScript type imports, simple CommonJS `require` bindings and grouped
[Rust `use` declarations](https://doc.rust-lang.org/reference/items/use-declarations.html).
Side-effect imports, globs, re-exports and dynamic imports create no
candidates. Type references, JSX component tags and local exports count
as uses. A re-export from the same module also counts when it exports
the imported name, including through an alias. A Rust trait can enable a method without its name appearing at
the call site. Jeny checks methods of scanned traits and skips common
implicit extension traits. External traits and generated uses remain
uncertain. Blood uses [qualified names](https://github.com/anomalyco/blood/blob/v0.0.24/skills/blood/references/language.md)
and has no import check.

## CI and JSON

| Exit | Meaning |
| --- | --- |
| `0` | Report completed, or a check completed with no findings |
| `1` | Findings in `check` or with `--fail-on-findings`, unmatched functions in changed files with `--fail-on-unmatched`, new allowlist entries with `--fail-on-new-exceptions`, rejected check or no patch available with `--patch` |
| `2` | Invalid usage, missing inputs, empty explicit scans, stale task, provider failure or incomplete coverage |

For CI, use `jeny review --since <base-commit> --fail-on-findings --json`
with a local base commit, or `jeny review before after --fail-on-findings --json`.
Review exits 0 by default on a complete comparison. With `--fail-on-findings`,
it exits 1 for selected findings and 0 when clean. Command errors such as
a missing revision return 2. Existing issues that stay unchanged do not fail
this comparison. A changed condition can still require review even when
every metric stays the same.

Use `jeny review --fail-on-unmatched` to exit 1 when a selected function or
group in a changed file has no unambiguous match. Combine both flags to
check findings and unmatched functions together. Use `--explain` to see
which functions Jeny could not compare.

The terminal shows scan coverage separately from the quality verdict.
`Analysis complete` means Jeny reported no scanner warnings for the selected
scope. Read the findings to see the code issues. For example, `jeny check
demo` completes with zero scanner warnings and fails with five findings.
Warnings take priority over findings. A scan can return partial results
with exit 2. For `scan` and `check`, `--json` emits one object with the
version, root, limits, enabled checks, summary, files and functions,
findings, and warnings. Use `--json --explain` for decision-level evidence.

For `scan src`, file and finding paths include `src/` so you can open them
from the directory where you ran Jeny. An absolute scan path produces
absolute paths. The `root` field identifies the scan directory.
Metric findings carry `value` and
`threshold`. Copies include `location`, `original` and, when applicable,
`renames`. The `renamed_blocks` count is included in `duplicated_blocks`.
Reference and unreachable findings carry `symbol` and `reason` and use
zero for both numeric fields.

## Ignore folders and set boundaries

Create `jeny.json` at the root you scan. Run `jeny scan .` or
`jeny coupling .` from that folder.

```json
{
  "ignore": ["fixtures/", "packages/*/generated/**"],
  "allowlist": [
    { "rule": "dead-code", "path": "**/*.stories.tsx" },
    { "rule": "silent-failure", "path": "src/**", "symbol": "readCache", "reason": "A miss is expected" }
  ],
  "boundaries": [
    { "from": "src/domain", "to": "src/ui/**" }
  ]
}
```

- A name such as `fixtures/` skips that name at any depth. Paths with a
  slash are relative to the scan root. A trailing slash is optional.
  `*` stays within one component and a whole `**` matches zero or more.
- `.jeny.json` is also recognized. Both JSON files, the line-based
  `.jenyignore` and repeatable `--exclude` patterns are combined. Use
  `#` for comments in `.jenyignore`. The JSON files accept only the three
  optional fields above. Use regular UTF-8 files up to 64 KiB each.
  Jeny rejects invalid JSON configuration before scanning.
- `allowlist` entries specify a rule and a path or symbol. When both are
  present, both must match. The reason is optional. For a single site,
  put `// jeny-ignore-next-line silent-failure -- a failed check denies access`
  immediately above the flagged line. The file still contributes to other checks.
  Scan and check show the suppressed count beside the finding total when
  exceptions apply. JSON keeps the count in `summary.suppressed`, including
  in `next` when no tasks remain.
  Review flags new suppression comments and lists new allowlist entries
  separately. Use `--fail-on-new-exceptions` to fail review on those entries.
  See [silent failures](COMMANDS.md#metrics-and-silent-failures) for how
  to interpret fail-closed values and empty-object fallbacks.
- `boundaries` lists forbidden internal dependencies. Here code under
  `src/domain` may not import files under `src/ui`. Paths in boundary
  pairs are rooted at the scan directory. See `jeny coupling --explain`.
- Directory scans read configuration in the selected directory and also
  inherit the nearest Git checkout's root `allowlist`. Outside Git, running
  `jeny scan src` also uses the working directory's allowlist. Each
  allowlist matches paths relative to its own configuration file. Ignores
  and boundaries still come from the selected directory. A direct file
  bypasses directory configuration. Git comparisons use the repository root, combine
  exclusions across both snapshots and respect Git ignores when discovering
  untracked files. Ordinary directory scans use Jeny’s own patterns.
  Add `--respect-gitignore` to a directory scan or `next` to skip untracked
  files ignored by Git, including local rules in `.git/info/exclude`.
- The walker skips symlinks, dependency and output folders including
  `node_modules`, `vendor`, `target`, `dist`, `coverage`, `build`,
  `storybook-static` and `.git`, declaration files, `.min.js`, `.min.mjs`
  and `.generated.` names. Leading comments in the first eight lines can
  mark a file with `@generated` or both “generated” and “do not edit”.
  Inaccessible files, files over 4 MiB, invalid UTF-8, binary input and
  detected incomplete delimiters generate warnings.

This repository excludes `demo`, `demo-after`, `demo-ai`, `showcase` and `examples`
from its root check. Select those folders directly to run the examples.

## Build and verify

For development, use [Blood 0.0.24](https://github.com/anomalyco/blood/releases/tag/v0.0.24)
and Clang. Blood is pre-alpha, so `package.blood` pins the tested toolchain.
There are no third-party Blood packages.

```sh
mkdir -p bin
blood check
blood test
blood lint
blood build -o bin/jeny
tests/cli.sh
```

A default native build may use the host C library. For the standalone
Linux x86-64 release, use the [Blood musl target](https://github.com/anomalyco/blood/blob/v0.0.24/docs/targets.md)
with a musl development sysroot, Clang and `readelf`. If needed, set
`BLOOD_MUSL_SYSROOT` to a directory containing
`usr/lib/x86_64-linux-musl/crt1.o` and `libc.a`.

```sh
scripts/package-linux.sh
(cd dist && sha256sum --check SHA256SUMS)
tests/isolation.sh
python3 -m unittest discover -s tests -p '*.py'
```

From a clean Git checkout, the package script runs `scripts/build-linux.sh`,
then writes the executable, an archive of tracked release files and the
checksum list to `dist/`. Use the build script alone to test an uncommitted
change or work from the extracted archive. The optional
Linux isolation test uses Bubblewrap on the host and runs Jeny with
read-only inputs, an isolated network and no host tools. The optional Python
tests simulate Inkling, Codex, Claude and Antigravity and exercise Git
in disposable repositories.
They require the standard library and Git for the repository tests. No model
or remote service is needed for these tests.

For an optional integration test with the real Antigravity CLI on Linux,
install `agy`, Bubblewrap, Git and Node.js 24 or newer for the TypeScript
checks, then run `python3 tests/antigravity.py`. It
uses the demo, an isolated home and a fake Gemini endpoint on a private
loopback interface. No account, internet access or model is required.

Runtime notices are in `notices/`.
