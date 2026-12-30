# Using Jeny 0.18.0

The Blood executable reads local files, builds indexes in memory and prints
a report. Jeny leaves the checkout untouched. Only an explicit `--test`
runs a test command. Pathless `review`, pathless `verify` and `hotspots`
use local Git. Other static checks work with just the executable.
The [optional AI mode](#local-ai) sends selected excerpts to a local Inkling
model for additional notes.

Use `./bin/jeny explain demo` to see the measurements and their contributing
decisions. This is shorthand for `./bin/jeny scan demo --explain`. Add `--ai`
to either command to request model advice.

## Agent workflow

`jeny next [PATH] --json` reports the full in-scope queue in
`summary.available_tasks` and the number returned in `summary.selected_tasks`.
For example, a queue of 24 tasks with the default limit shows 24 available
and 1 selected. The top-level `available` also counts the full queue.
`findings` mirrors the selected tasks in rank order, keyed by the same
`id`. `summary.findings` counts the selected rows. `summary.suppressed`
counts source findings hidden by exceptions in the selected paths, before
task rule filters, provider selection and the limit. Use `tasks` for the full
constraints and edit instructions. Paths in `next src` include `src/` so
they can be opened from the calling directory. Absolute inputs yield
absolute paths. `root` identifies the scan directory. Do not prepend it
again. Task IDs, fix previews and verification still use scan-relative
identities.

The default limit is 1. Use `--limit N` for a larger queue. An empty array
on exit 0 means the selection has no ranked tasks. Exit 2 means the scan was
incomplete. Manual tasks sort after eligible edits and carry `manual_reason`.
Review uncertain deletions, silent errors, tests and unnamed functions by hand.

An unscoped `jeny next` can rank a hotspot outside your planned cleanup
first. Pass `--path 'src/**'` when other directories are out of scope.
Use `jeny next --path 'src/**' --rule simplify-function --limit 5` for
just the first five simplifications there. Filters apply to the task's primary
path and rule before the limit and provider selection. `available` counts
matching tasks and `filtered_out` counts tasks outside the requested scope.
An unfiltered queue with tasks includes a `scope_hint` in JSON. Task IDs
and evidence stay the same when you narrow the queue.

For a provider-specific queue, run `jeny next --agent inkling --json`
(or choose `codex`, `claude` or `antigravity`). This still works offline. It selects the
same eligible tasks as `fix --agent inkling --preview` with the same
options. It skips manual tasks and selects at most one per file. `available`
counts all ranked tasks in scope and `skipped` counts ranges passed over because of
input limits. Requests are limited to 10,000 serialized bytes for Inkling
and 32,768 for the CLI adapters. A pinned ID that exceeds the limit returns
an incomplete result and never selects a substitute.

Each task has a baseline ID, rule, symbol, path and inclusive line range,
goal, constraints, target rules and evidence. Where applicable it includes
the function measurements and a suggested delegation. The ID depends
on the target and source digests, including related files cited as
evidence. Absolute checkout paths and Git line-ending conversion do not
change the ID. IDs identify work and are not credentials.

### Try the included task without a provider

```sh
./bin/jeny next demo --json
./bin/jeny fix JNY-5c70720e91d9dc7b demo --agent codex --preview --json
./bin/jeny verify JNY-5c70720e91d9dc7b demo demo-ai --json
```

The last command deliberately exits 1. An eight-line reduction still
drops a discount. To check a valid, single-file edit, make a disposable
candidate with the corrected wrapper. The other files in `demo-after`
contain unrelated edits and would fail the scope check.

```sh
candidate=$(mktemp -d)
cp -R demo/. "$candidate/"
cp demo-after/cart.ts "$candidate/cart.ts"
./bin/jeny verify JNY-5c70720e91d9dc7b demo "$candidate" --json
```

That returns `static-pass`. If you have Bun, the following sample additionally
checks three cart totals on independent copies of the original and candidate.

```sh
./bin/jeny verify JNY-5c70720e91d9dc7b demo "$candidate" \
  --test bun --test-arg=-e \
  --test-arg 'import {cartTotal} from "./cart.ts"; for(const [n,total] of [[5,25],[50,0],[-3,30]]) if(cartTotal([10,20],n)!==total) process.exit(1)' \
  --json
```

### Request a patch from an installed agent

```sh
jeny next --limit 3 --json
jeny fix --agent codex --preview
jeny fix --agent codex --patch > cleanup.patch
git apply --check cleanup.patch
```

Choose one provider per run. The three external adapters use the installed
CLI on PATH with its own login, quota, data handling and network settings.
Jeny has no model credentials and never silently switches providers.

| Flag | Mechanism |
| --- | --- |
| `--agent codex` | `codex exec` in a temporary directory with a read-only sandbox, ephemeral mode, shell tools disabled and a JSON schema |
| `--agent claude` | `claude -p` in a temporary directory with tools disabled, no saved session and a JSON schema |
| `--agent antigravity` or `--agent agy` | [Google Antigravity CLI](#google-antigravity-cli) in a temporary directory with strict permissions and structured input and output |
| `--agent inkling` | The local launcher described under [local AI](#local-ai), or a trusted local server selected by `--ai-port` |

Use a current CLI with support for the requested flags. A missing or
incompatible provider returns an incomplete result. Only intentionally
invoking a provider can submit the selected code. `--preview` shows the
structured request locally, including file paths, task evidence and the
selected source range. Check for secrets first. `--intent` can add a goal.
A provider CLI may add its own context and system instructions.

Each agent supplies just one `replacement` string. Jeny constructs the edit
in memory, rescans, checks for new review findings and requires measurable
improvement on the task. A proposed delegation has to pass the original
arguments in order. For ordinary imports, Jeny checks that the module
and other names are preserved. Partial imports and complex forms may need
manual review. A constrained patch can still contain faulty code. Inspect the
diff and test it in a trusted environment before applying it.

Use `fix ID [PATH]` or `--id ID` for a specific task. Without an ID, `--limit`
selects up to 25 independent proposals, one per file. Each is evaluated
against the same baseline. Run your full suite on the combined result.
`--json` contains a result per attempt and a patch for each accepted
proposal. `--patch` writes a unified diff only for a fully successful,
nonempty batch. Use the scan root as the directory for `git apply`.
The working tree, Git index and history stay unchanged.

### Google Antigravity CLI

Check the proposed input from your project directory. Both commands run
offline, even before you install Antigravity.

```sh
jeny next --agent antigravity --json
jeny fix --agent agy --preview
```

To request an edit, [install Antigravity CLI](https://antigravity.google/docs/getting-started/),
make sure `agy` is on PATH and run `agy` once to [sign in](https://antigravity.google/docs/install/). Jeny was tested
with `agy` 1.6.3. The short and long names both report `"agent":"antigravity"`
in JSON. Pin a specific task by putting its ID after `fix`.

```sh
jeny fix --agent agy --patch > cleanup.patch && git apply --check cleanup.patch
```

This prints the proposed diff to a file and checks that Git can apply it.
Review the diff before applying it. Run `jeny verify ID --json` after applying
it to a clean Git baseline. Supply `--test` if you also want to run a trusted
test. To diagnose a failed request, repeat the command without `--patch`,
using `--json` to read the result and reason. A new request can use quota.

Jeny sends the selected task, source range and optional intent over
[structured stdin](https://antigravity.google/docs/cli/headless/) from a
private temporary directory. It requests a separate CLI process, strict
permissions and a terminal sandbox. The session
[denies](https://antigravity.google/docs/permissions/) file reads and
writes, commands, URL operations and MCP calls. Jeny accepts only the
structured replacement in the successful final result. Tool activity,
a missing result or an unavailable CLI gives `incomplete` and exit 2.
Jeny does not switch providers or apply edits. Antigravity uses your own
login and settings and may retain history and transmit code to its provider.

### Verify an external edit

Start with a clean Git root. Get the ID with `jeny next --json`. After
your agent edits the selected range, run `jeny verify ID --json`. The
default baseline is HEAD. Use the same selectors as Git review for
`--staged`, `--last` or `--since REV`. For a dirty starting tree, keep
a separate copy and pass `verify ID BEFORE AFTER`. Use the same scan root,
limits and exclusions. Only the selected lines of one scanned file may
change. Ignored or unsupported files are outside the comparison.

| Status | Exit | Meaning |
| --- | --- | --- |
| `preview` | 0 | Jeny printed the selected input without invoking a provider. |
| `empty` | 0 | No automatic task selected. An empty `--patch` request exits 1. |
| `static-pass` | 0 | The target improved and static review found no regression. Runtime behavior remains unverified. |
| `verified` | 0 | Static checks and the requested tests passed on both versions. |
| `rejected` | 1 | No improvement, out-of-scope edits, a regression or failing candidate tests. |
| `incomplete` | 2 | Missing or stale baseline, read error, unavailable agent, invalid output, timeout or failing baseline tests. |

`--test PROGRAM` runs one trusted executable with literal, repeatable
`--test-arg VALUE` arguments in separate temporary directories. Jeny does
not construct a shell command. Those directories hold only supported scanned
source files. The test environment has PATH, a private HOME and TMPDIR, LANG
and CI. Manifests, installed dependencies, credentials and Git metadata
are not copied. This is **not an OS sandbox**. A test can execute generated
code with your permissions. Use a separate sandbox for untrusted changes.
For projects needing full dependencies or fixtures, run the full suite
in your own disposable checkout. The timeout per request or test is
`--timeout N`, 1 to 900 seconds, default 240.

## Summaries and health

```sh
jeny scan --top 10
jeny metrics src --changed-since main
jeny improve --rule simplify-function --path 'src/**' --path 'packages/*/ui/**'
jeny check --changed-since origin/main --rule unused-import --rule dead-code
jeny coupling --path src/domain
```

The default text for `scan`, `check`, `metrics` and `improve` includes
counts by rule and up to five rows. `--top N` accepts 1 through 1000.
Scan ranks silent failures first, then violations by their ratio to the
limit. Metrics ranks functions by CC plus cognitive complexity, including
functions within limits. With `--rule` it ranks matching findings.
Improve uses its usual recommendation order.

For `scan`, `check`, `metrics` and the `explain` shortcut, `--explain`
defaults to 20 function profiles and 20 findings. Larger sections use the
same rankings as the summary. The limit also applies to warnings, changed
paths, decisions per metric and renames per copy. Use `--top N` to change
it or `--functions --explain` without `--top` for all details. JSON retains
all selected results. The display limit never changes exit status.

Use `--rule` and `--path` with these commands or `review`, `prune`,
`next` and `coupling`. Repeated rules match any listed rule. Repeated paths match
any listed path. When using both, a result must satisfy each condition.
Use the rule names emitted by the command, such as `new-dead-code` in
review. A path can be a file, a directory prefix or a glob. Subdirectory
scans accept paths relative to the scan root or the repository root.
For example, `jeny improve src --path 'src/parsers/**'` and
`jeny improve src --path 'parsers/**'` both select files in `src/parsers`.
In text and JSON, `scan src`, `check src` and `metrics src` include the
`src/` prefix on files, warnings and both sides of copies. Open those paths
from the working directory without adding `root` again. When exceptions
apply, the scan summary shows the suppressed count next to visible findings.
In scan JSON, `suppressed_findings` lists those rows with the same rule and
location fields as `findings`. Each row adds `suppression.source` (`allowlist`,
`inherited-allowlist` or `jeny-ignore-next-line`), `suppression.reason` (empty
when omitted) and `suppression.location` for the matching side of a copy.
The list follows path and rule filters. Suppressed rows stay outside the
active count, score penalties and exit status.
Directory scans such as `jeny scan src` and `jeny next src` combine local
exceptions with the allowlists in the checkout's root `jeny.json` and
`.jeny.json`. A root entry for `src/lib/**` matches `lib/**` inside that
scan. The selected directory still controls exclusions and boundaries.
Quote globs to prevent shell expansion. A bare `*.ts` matches basenames.
Multi-file evidence can include other paths, including a copy's counterpart
or all members of a cycle. These filters retain cross-file context.
`--exclude` removes the file from the analysis.

Directory scans use Jeny's exclusions by default. For example,
`jeny scan . --respect-gitignore` and `jeny next src --respect-gitignore`
also skip untracked paths ignored by Git, including `.git/info/exclude`,
applicable `.gitignore` files and global excludes. Tracked files remain
eligible. This option requires Git and a working tree. A direct file
argument still bypasses directory exclusions.

`--changed-since REV` selects added or modified sources for `scan`,
`check`, `metrics` and `improve`. It uses the same local merge base as
`review --since`. A path argument restricts the changed set. Paths are
relative to the Git root. Jeny reads baseline bytes for comparison and
analyzes the current tree once, including unchanged sources for references,
copies and health. The `scope` object reports `scanned_files` and `in_scope`.
Deletions appear in `git.changes`. An empty scope is a successful scan.

### How to read the score

Start at 100 and subtract the four penalties below. Each penalty is
`weight × rate / (rate + midpoint)`, rounded to hundredths of a point.
A zero count costs zero points.

| Component | Rate | Weight | Midpoint |
| --- | --- | ---: | ---: |
| `metrics` | Function limit violations per 1,000 code lines | 30 | 10 |
| `duplicates` | Retained exact and renamed copies per 1,000 code lines | 25 | 5 |
| `other` | Other scan findings per 1,000 code lines | 30 | 10 |
| `cycles` | Cyclic dependency components, including type-only groups | 15 | 3 |

On a complete scan, `score` is numeric. `health` records `code_lines` and each component's
`count`, `penalty` and `max_penalty`. The `saturation_percent` is the
percentage of the maximum penalty already charged. At 90% or more,
`near_saturation` is true and text reports mark the component as near
its cap. At that point a small reduction in findings has little effect
on the score. Compare the counts as well as the penalties.
Review adds `before_score` and `before_health`.
These describe complete snapshots before report filters or changed-file
selection. Exclusions, disabled checks, thresholds and rule exceptions
can affect comparisons. Suppressed scan findings and suppression notices
are omitted from the numerator. Cycles are counted directly from the
dependency graph. `health.cycles.runtime` counts the groups that still
contain a cycle after removing type-only imports, as in the unfiltered
`coupling` report. The penalty uses `health.cycles.count` for all groups.
Use consistent settings to track a project over time.
Findings determine quality checks.

An incomplete `scan` or `check` exits with status 2. In JSON, `score` and
`health` are both `null`. The `score_unavailable_reason` field explains the
first warning. Check `warnings` for all affected paths. A file that
disappeared during the scan has a different warning from one that exceeded
the 4 MiB size limit.

## Metrics and silent failures

```sh
./bin/jeny metrics showcase/src/orders.ts --explain
./bin/jeny check showcase --max-live 8 --max-effects 2 --json
```

Use `metrics --functions` to display every profile. Function JSON includes
the following measurements.

- `lines` measures a function’s own code lines for `function-lines`.
  Recognized nested functions and callbacks are measured separately.
  Direct callbacks with literal test titles include the title and kind in
  their names, such as `describe("orders") [suite registration]` and
  `it("adds an item") [test body]`. Both use the same line limit.
  Shared lines count once per function. The source range and file-wide
  code line count still cover the entire function. Add `--line-ranges`
  to `scan`, `check` or `metrics` to see the counted lines. With `--json`,
  each function and each `function-lines` finding then has a `line_ranges`
  array of one-based inclusive spans such as `{"line":3,"end_line":5}`.
- `breakdown` partitions cyclomatic increments into branches, early guards,
  loops, logical operators, nullish defaults and error paths. Sum those six
  counts and add one for entry. `nested` overlaps those categories.
- `variables` estimates simple lexical lifetimes from declaration to last
  observed read. It records the peak overlap and line, the longest span
  and the count of distinct reassigned locals. This is a reading aid,
  independent of compiler liveness and heap use.
- `effects` counts likely network calls, database writes, file operations,
  state changes and UI updates from names and syntax. Arithmetic is reported
  separately. A setter such as `setTotal` can do something else at runtime.
  In the example, `saveOrder` crosses four effect categories.
- `silent-failure` marks empty handlers and direct fallback values, including
  simple `.catch` callbacks and ignored native `Err(_)` arms. Parentheses
  around a fallback and a local assigned the fallback in a catch and then
  immediately returned count the same as a direct return. A web handler
  that calls a local function or constant arrow returning only a sentinel
  counts once at each catch site. Review follows up to four such calls.
  Calls that log, retry or perform other recovery need manual inspection.

When a catch sets a boolean flag and the function immediately returns it,
Jeny can cite a same-file `if` or ternary that checks the call directly or
tests the first use of a local initialized from it. Jeny follows up to
two wrappers that return the flag in a plain object. A local dispatcher
with one caller can return the call unchanged, either unconditionally
or with a constant on the other path. A caller can check `result.failed`,
destructure the property into a local constant or pass
the object to one local decision function that checks the property. For
a flag set to `true` on failure, `if (result.failed || blocked)` also
selects the branch on failure. An earlier exit can keep the citation when
it returns the same literal as the failure branch. For example, both a
blocked request and a failed one might return `"review"`.
The warning stays visible. JSON marks the finding with
`"confidence":"low"` when every known use checks the flag.
A discarded result, a write before the check or an unresolved consumer
keeps ordinary confidence. Look for `caller branch` in `evidence`.

Inside a recognized test callback, an assertion on rejection, cancellation
or timeout diagnostics immediately after an empty or undefined fallback
can add `test assertion` evidence. The warning remains visible. Check that
the assertion covers the error caught by this handler.

Since the 0.11 release, an **empty-object fallback** such as `catch { return {} }` or
`.catch(() => ({}))` counts as a silent failure. Upgrading from an older
version can raise the count on an unchanged tree.

A caller may reasonably treat `false` or `null` as denial of access, or
accept a failed best-effort cleanup. Jeny cannot infer that contract.
Check the caller and put a scoped explanation immediately above the
reported line when the recovery is intentional.

```ts
try {
  return await checkAccess()
  // jeny-ignore-next-line silent-failure -- a failed check denies access
} catch {
  return false
}
```

A rule-specific `allowlist` entry in `jeny.json` can also record the
reason for an exception.

## Coupling, drift and hotspots

```sh
./bin/jeny coupling showcase --explain
./bin/jeny drift showcase --json
jeny hotspots --days 90 --limit 5 --json
```

`coupling` summarizes cycles and shows up to five components or boundary
violations. Use `--top N` to change the limit and add N rows of the module
table in path order. `--explain` shows up to 20 findings and 20 modules
by default. The same limit applies to members, nested cycles and edges
per component, imports per module, names per import and scanner warnings.
Jeny reports omitted counts and abbreviates long paths through the graph.
Default graph details stop at a complete line within 64 KiB.
Use `--explain --top N` to choose the row limit and lift that size cap.
JSON retains the full
selection, including every import site and the full shortest paths.

Fan-in counts importing files
and fan-out counts imported files. Depth is the longest outgoing chain
after collapsing cycles. Each `dependency-cycle` reports a strongly
connected component, all its `members` and internal `edges`, and a shortest
closed path in `cycle`. Each edge records the source, target, line, names,
kind (`type-only` or `value`) and whether the import is dynamic. A literal
`import('./feature')` can resolve. In a TypeScript interface, a field
such as `item: import('./feature').Item` adds a type-only edge. Calling
`await import('./feature')` adds a dynamic value edge. A computed target
can remain unknown.
`type_only` means every edge is a type import. `runtime_cycle` means a
cycle survives if all type imports are removed. Both can be false in a
mixed group. `cycle_summary` counts all selected groups (`cycles`), groups
with only type imports (`type_only`) and groups with a surviving value
cycle (`runtime`). It includes up to five shortest representative cycles.

For value components of at least three files, `coupling --explain` can
suggest up to three alternative cuts. Each `cut_candidates` entry in JSON
lists the import sites to change together, `before_members` and
`largest_remaining`. Jeny removes those sites in memory and recomputes
the largest strongly connected component using only value imports.
A remaining size of one means no multi-file value cycle survives in the
group. Type imports may still connect the files in the full graph.

Jeny tests up to 512 individual import sites per component, sampling
fewer on large graphs. If no single cut works, it tries small sets of
incoming or outgoing imports at one file. It only suggests a cut when the
measured size decreases. Other cuts may exist. Review the named imports
and preserve their behavior when changing dependencies.

One component can contain several loops. A one-way import between two
components keeps them separate. Removing an import can split a single
component into several smaller cyclic groups. The reported count and its
health penalty can then rise even as the number of imports falls.
`coupling` labels each group as a value cycle, a mixed group with no
value cycle, or a type-only group. Use `review` to compare the two graphs.
When members of an earlier component survive in two or more cyclic groups,
`effectiveness.cycle_splits` gives the representative path, size and
value-cycle status before and after. Each successor lists `retained_members`
and `added_members` relative to that earlier component. Recognized file
renames count as retained. A split alone does not add a review finding.
Newly introduced dependencies still get checked.

Version 0.9 displayed a loop through the
first vertex visited. Since 0.10, the representative is a shortest loop,
which can involve different files on the same graph. Version 0.10 also
began resolving dynamic imports with a plain template literal or a
second argument for import attributes. A newly resolved return path can
join two groups. The `nested_cycles` field and `--explain`
show additional self-imports, mutual pairs and examples of loops up to
eight edges found during depth-first traversal. These examples do not
increase the component count or the health penalty. The full edge list
includes connections beyond the examples.

The [showcase config](showcase/jeny.json) also forbids a domain-to-UI
import. See [configuration](README.md#ignore-folders-and-set-boundaries)
for matching rules. Resolution covers simple relative and unambiguous
`@/` web imports, common Rust module paths and unique same-namespace Blood
calls. External packages, custom resolvers and dynamic dispatch limit coverage.

`drift` compares normalized function bodies and top-level calculations.
It reports one changed operator, numeric value, boolean or recognized math
method, with evidence from both copies. The sample formulas agree on 11 of 12
tokens. At 104 × 0.16, `round` gives 17 and `floor` gives 16. This example
isolates a subexpression. It cannot determine which policy is correct.
Paired names such as `previousPage` and `nextPage` with opposite unit
steps get the `likely-inverse` label and keep both locations. So do
adjacent handlers in JSX or object properties that update the same
destination, including steps clamped with `Math.max` or `Math.min`.
A block callback can also store the step in a `const` and immediately
pass that value to a setter such as `setPage(next)`.
They still appear in findings. A different offset, including
`- 1` paired with `+ 2`, stays an `inconsistent-duplicate`. When a function
and its nested callback show the same two differing tokens, one finding
includes evidence from both contexts.
The defaults are 8 tokens and 1 line, with a hard range of 5–4096 tokens.
Very common patterns are sampled, with a notice in `uncertain`.

`hotspots` traces current function lines back through local first-parent
Git diffs. The default is 20 results over 90 days. The ranking is
`changes × (complexity − defaults + cognitive)`. A commit counts once
per function. Working edits set `dirty` and do not add a commit. A function
with no matching committed history is omitted. Renames, moved lines, shallow
clones and substantial rewrites can truncate or distort this estimate.

## Improve · Find one change that addresses several issues

Like `next`, `improve src` keeps `src/` in text and JSON locations, including
supporting evidence and `source_findings`. Absolute inputs yield absolute
paths. With `--changed-since`, paths remain relative to the Git root.

```sh
./bin/jeny improve demo --explain
./bin/jeny improve demo --json
```

The first suggestion is for [cartTotal](demo/cart.ts#L3). A normal scan
reports the unused `oldTotal` binding separately from the 67-token match
with [receiptTotal](demo/receipt.js#L1). The import on line 1 connects those
findings. Keep the public wrapper and consider replacing its body with

```ts
return oldTotal(prices, discount);
```

The [second snapshot](demo-after/cart.ts#L3) shows that edit. Nine executable
body lines become one. Applying only this edit to a scratch copy takes the
scan from 55 to 47 code lines and from five to three findings. The second
snapshot also adds a Blood test and changes a Rust condition.

### How the recommendation is checked

1. Match duplicate regions using the same minimum token and line counts as
   `scan`. Operators, method names and literals must agree.
2. For JavaScript and TypeScript, follow a direct, named relative import to
   one scanned file and one directly exported function. An alias is allowed.
   An extensionless path must have exactly one matching file.
3. Check that the match covers both executable bodies at the same offset.
   Link parameters by position and locals by declaration. Exclude uncertain
   captures, default arguments, async functions and unsupported calls.
   The recognized operations include a small set of `Math` functions.
4. Link the copy to an unused import only when these checks pass. Changing
   `Math.round` to `Math.floor` still leaves 57 matching tokens in the demo.
   In that case Jeny shows `review-duplicate` without proposing delegation.

Check that both implementations should evolve together. Jeny has no type
checker or knowledge of your bundler. Package resolution, re-exports, path
aliases, dynamic imports and index-file lookup are outside this rule.

Across all four languages, Jeny also groups excessive complexity, nesting,
line count and parameter count for the same function. Direct reuse comes
first. Other ties favor more underlying findings, then more estimated lines
saved, then source order by path and line. Import-only and dead-code cleanup
belong in `prune`. The raw scan findings remain available in JSON.

## Git review

Run Jeny inside the repository using `jeny` on PATH or an absolute path to
the executable. It finds the working tree root even from a subdirectory.
All four modes work locally. Choose one comparison per invocation.

| Command | Before | After |
| --- | --- | --- |
| `jeny review` | HEAD | Current working tree |
| `jeny review --staged` | HEAD | Staged index |
| `jeny review --since <revision>` | Merge base of HEAD and the local revision | Current working tree |
| `jeny review --since <revision> --exact-ref` | The specified commit | Current working tree |
| `jeny review --last` | First parent of HEAD | HEAD |

### Review what you’re about to commit

Suppose you staged the [broken cart](demo-ai/cart.ts#L4), then fixed it in
your editor. The working file passes `discount`, but the staged file still
passes zero. Compare the two previews.

```sh
jeny review --staged --ai-preview --intent "Preserve cart discounts"
jeny review --ai-preview --intent "Preserve cart discounts"
```

The first preview shows the staged change and selects the helper from the
index. The second shows the local fix. To ask Inkling about the proposed
commit, run `jeny review --staged --ai --intent "Preserve cart discounts"`.
Jeny never stages the fix, updates a ref, changes branches or makes a commit.

### Scope and history

- The working tree includes staged and unstaged edits as they look on disk,
  plus non-ignored untracked files. If you stage an edit and then restore
  the original text on disk, plain `review` sees the original. Use `--staged`
  to see the edit. A `git add -N` placeholder has no staged content.
- `--since` accepts a local branch, tag, commit ID or revision such as
  `HEAD~3`. Jeny resolves the merge base with `HEAD` before comparing local
  edits. `git.reference_commit` identifies the requested revision and
  `git.base_commit` the comparison base. `git.comparison` reports the mode.
  If a named local branch is strictly behind its remote-tracking upstream,
  Jeny uses the merge base with that upstream. Without a configured upstream,
  Jeny checks `origin/<branch>`. Diverged branches keep the named revision.
  `git.base_warning` explains the choice. Jeny never fetches. Use `--exact-ref`
  for a direct comparison with the named revision, even when it is behind.
- `--last` compares a merge commit with its first parent. Before the first
  commit, ordinary and staged review use an empty starting tree. Reviewing
  the first commit with `--last` also starts empty. A missing commit, shallow
  boundary with unavailable parent, or conflicted index in an index-dependent
  mode produces a warning and exit 2. Jeny does not fetch missing history.
- Jeny reads eligible source on both sides so it can compare references,
  tests and duplicates across files. It reads Git blobs in memory, without
  creating a second checkout or persisting a snapshot. Files outside the
  supported languages and generated files follow the usual exclusions.
  Ignore patterns in either snapshot’s root `jeny.json`, `.jeny.json` or
  `.jenyignore` apply to both sides. `--exclude` applies to both as well.
  Each health score uses the allowlist from its own snapshot.
  Symlinks and submodule trees are skipped.
- Changes are based on source contents. LF and CRLF compare equally in Git
  review. File mode changes alone do not count. Custom clean and smudge
  filters are not run, so locally transformed source can differ from its
  recorded blob. The change list records a rename as a deletion and an
  addition. Review can still pair the old and new code.
- Use `jeny review BEFORE AFTER` for existing directories or files without
  Git. You cannot mix those paths with a Git selector. A clean Git comparison
  or one with no supported sources is a valid empty result.

### Reports

By default, review reports regressions on changed files and checks edited
lines for indirect reachability and clone findings. A semantic change such
as removing the last use of an import can point back to its declaration.
`--all-files` includes indirect changes in the rest of the tree. The
`changed_file` boolean on each review finding and unmatched row describes
whether its primary path changed, even with `--all-files`. `--rule` and
`--path` can further restrict results.

Use `--explain` to list added, modified and deleted source paths. The final
file count covers the entire analyzed newer snapshot. `--functions` includes
its measurements. A completed review exits 0 by default, even with findings.
Add `--fail-on-findings` to exit 1 if any static findings remain after scope
and filters, or 0 if none remain. An unmatched function alone does not fail
this check. Command errors and incomplete comparisons return 2 either way.

Use `--fail-on-unmatched` to exit 1 when a selected `unmatched` row has
`changed_file: true`. This includes new helpers with no earlier counterpart.
The flag respects `--path` and `--rule`. Even with `--all-files`, unmatched
rows in unchanged files do not trigger it. Combine the two flags to fail
on either condition. Both leave the report and finding counts unchanged.

Review lists new entries from `jeny.json` and `.jeny.json` separately in
`new_exceptions`, including the rule, path, symbol and reason. Editing only
the reason or reordering entries adds no exception. The list is informational
even with `--fail-on-findings`. Use `--fail-on-new-exceptions` to exit 1
for additions. Select them by the configured rule or `--rule new-suppression`.
`--path` matches the configured path or a scanned file within its scope.
New inline suppressions remain findings.

```sh
jeny review --since main --explain
jeny review --last --fail-on-findings --json
jeny review --since main --fail-on-findings --fail-on-unmatched --json
jeny review --staged --json --ai-preview
```

A successful Git comparison adds a `git` object in JSON. `mode` is `worktree`,
`staged`, `since` or `last`. `repository` is the working tree root. `base` and
`target` label the two versions. Available full revision IDs appear in
`base_commit` and `target_commit`. The `changes` array contains `path` and
`status` for each changed source. Status is `added`, `modified` or `deleted`.
The existing `findings`, `unmatched`, `warnings` and optional `ai` fields keep
their meanings. Explicit comparisons omit `git`.

## Review · Compare two snapshots

```sh
./bin/jeny review demo demo-after --explain
./bin/jeny review demo/delivery.rs demo-after/delivery.rs --json
./bin/jeny review demo demo-after --fail-on-findings
```

The final example intentionally exits with 1. Both versions of `delivery_fee`
have the same complexity. The [old comparison](demo/delivery.rs#L6) and
[new comparison](demo-after/delivery.rs#L6) disagree on one boundary.

| Weight | `weight > 25` | `weight >= 25` |
| --- | --- | --- |
| 24 | false | false |
| 25 | false | true |
| 26 | true | true |

For a useful regression test, pass a package weighing 25 and enable express
delivery. Jeny evaluated the comparison in isolation. The surrounding
branches determine whether the comparison runs and what the final fee is.

### What did the refactor improve?

`effectiveness` reports totals for changed files, before and after.
Compare code lines, function counts, decisions excluding entry points,
peak cyclomatic and cognitive complexity, nesting, overlapping locals
and internal dependencies. `redistributed` flags a lower peak with
the same or more decisions spread across more functions. Review also
reports new cycles and boundary violations. `lost-parameter` identifies a
formerly read input that was removed, no longer read or replaced by a
literal in a recognized result. The analysis skips ambiguous functions
and complex destructuring. It cannot prove behavior is unchanged.

### Compare a function and its helpers

```sh
./bin/jeny review demo demo-after --function delivery.rs:delivery_fee
jeny review --since main --function src/cart.ts:Cart.total --json
```

Choose a baseline path and name. Qualify ambiguous methods with the class
name. Missing or ambiguous selections return exit 2. `function_metrics`
contains `before`, `after` and `helpers`. Each reports the location,
complexity, cognitive complexity, code lines, nesting, parameters, peak
live variables, effect groups and limit violations. `after` is null when
no unique match survives. New directly called helpers are candidates for
extraction. `helper_over_limit` warns when at least one exceeds a limit,
even if the wrapper improved. The text report names each helper still
over a limit and gives the line target for long helpers. Dynamic calls or
ambiguous names can hide a helper. An existing violation moving to a
helper alone need not fail CI.

### What counts as a change

- Directory scans pair functions by relative path, language or Blood
  namespace, recognized enclosing scope and name. Two explicit files can
  have different filenames. Line movement and comments do not determine
  identity. Repeated anonymous callbacks and repeated callback properties
  in one scope match when their token sequences and occurrence counts
  agree within each name. Review also checks unique
  file contents, function bodies, structural matches, names and shared token
  sequences for moves and renames. It checks newly called helpers for
  forwarded arguments, including
  simple property paths, flat object arguments and destructured parameters.
  A guard on `rows.length` can move to `input.items.length` when the caller
  passes `{items: rows}`. Spreads, computed keys and inconsistent values
  at repeated calls can prevent a match. Review can follow a guard through up to four more
  new wrappers that directly delegate and
  forward the checked input. For silent web handlers, review first pairs
  matching attempts and fallbacks in the same enclosing function, even
  if it moved. It then checks the remaining occurrences across functions,
  including normalized calls and direct local wrappers. A trailing comma in
  a multiline call or after a promise catch callback can change without
  creating a new finding. Review uses the last outer call in a `try`
  block, so a setup call can move out of the block. After an unchanged
  awaited request, several updates can move into a single helper that
  receives the update functions. The catch must stay in the same handler
  with the same fallback.
  If a parse failure previously led to `continue`, a local helper can
  return `null` and let the caller immediately skip the same iteration.
  Review checks the parser, input and loop. Moving `out.push(event)`
  inside the `try` can swallow an accumulation error. Review warns about
  this wider scope even when the handler still uses `continue`. If a
  callback moves outside the catch, `catch-scope-narrowed` reports that
  its errors can propagate.
  When a list or callback previously received the direct result of
  `JSON.parse`, `valid-null-skipped` points out that the new skip drops
  a valid JSON `null` along with malformed inputs. Plain `JSON.parse`
  without a reviver cannot return `undefined`. A helper can return that
  value on failure and the caller can use `=== undefined` to keep valid
  `null` values. Loose equality would discard them.
  Scan still reports the fallback and cites the caller's branch.
  Each occurrence can match only once. Ambiguous changes can remain unmatched.
- For simple comparisons, Jeny pairs an identifier or dotted name with a
  decimal integer literal on either side. In JavaScript and TypeScript,
  the integer can also come from an unambiguous file-level `const`
  or a named import of such a constant from another scanned file.
  A change to the exported value can appear at its declaration with
  the comparison included as evidence.
  Review follows simple destructured names back to their input fields.
  It also compares `typeof` checks across extraction. Changing `"string"`
  to `"number"` selects a different branch, even if the helper renamed
  the parameter. Changing only the quote style keeps the check equivalent.
  For a renamed local in an extracted helper, review can match a unique
  constant initializer and its inputs. An `indexOf(label) < 0` test can
  become `!text.includes(label)` on the same text and label. Review cites
  the call when an extracted helper drops or reverses the label check.
  A change from `!value` to `value === undefined` can change the result
  for the empty string. A guard that returns `undefined` before `[label]`
  or `label?.split(",") ?? []` still matters. Removing or inverting it can
  let a missing label reach the list expression.
  An early `return undefined` can also move to a helper that supplies
  `[]` to a final `for...of` loop. Review checks that zero iterations
  still lead to `undefined`. A nonempty fallback can trigger a warning,
  including in a conditional expression or after an optional call.
  A list of empty strings can preserve a search that only returns the
  first nonempty item. A later qualifying item or another operation in the
  loop keeps the warning. For a loop over `labels ?? []`, review also
  checks whether zero iterations give the same `undefined` or zero as the
  former exit. A zero-initialized counter can supply that result.
  Digit separators and common Rust and Blood integer suffixes are
  supported. Jeny checks the boundary and adjacent values. It can also
  show a changed threshold or a missing early exit. In a range check,
  unchanged comparisons are matched first so that a remaining minimum
  cannot hide a changed or removed maximum. A short-circuit render
  such as `items.length > 1 && <Panel />`
  can become `if (items.length <= 1) return null` followed by the same JSX
  tag. Review compares the condition under which the tag is shown. An
  inverted guard returning `false` can also preserve a short-circuited call.
  In JavaScript and TypeScript, a positive `if` can become an early
  `return` or `continue` followed by the same statements. Review compares
  when that work runs, including after a shared `Number.isFinite` check,
  inside a loop or in an extracted helper. A nested branch at the end
  of an iteration can become another `continue`. A changed inner threshold
  is reported separately from the outer comparison. Review follows a direct
  return into a unique helper and checks renamed inputs and shared
  trailing results when an update moves behind an early exit. It can
  follow a list through a TypeScript assertion such as `rows as string[]`
  and up to two unmodified local `const` aliases.
  For a negated validator such as `if (!valid(items))`, review follows
  comparisons returned directly or in a boolean expression. It applies
  the caller's negation and cites that call when a boundary changes.
  When a renderer is extracted, one or two positive length checks can
  become an early `return []` when a length is zero. For these list
  branches Jeny also recognizes bare `rows.length` and `!rows.length`.
  The two checks can be combined or nested. Review follows renamed
  arguments and checks the sequence of elements pushed or returned.
  A nonempty list in the empty case can produce a `boundary-change`
  even when the guard itself is unchanged. Spreading an
  empty list into `lines.push(...render(rows, fields))` adds no lines.
  The same holds for `lines.push(...(await render(rows, fields)))` and
  for an awaited renderer that fetches the rows itself. The checks can
  also move into an existing same-file renderer when the spread still
  calls it with the same arguments.
  Review also follows a local spread in the next statement and compares
  trailing elements when a fresh list is returned directly.
  Passing the list as a single argument adds one element.
  Repeated ambiguous conditions, calls, arithmetic expressions,
  floats and magnitudes above 9,007,199,254,740,990 are skipped.
- An explicitly public or exported function can produce a signature change,
  including changed Blood effects. This is a comparison of declaration
  tokens. It does not resolve types or infer API compatibility.
  Grouping formerly read arguments into a JavaScript or TypeScript parameter
  object counts as a `signature-move` when the same inputs are still read
  and the rest of the exported declaration is unchanged. Review recognizes
  named field reads and simple flat destructuring. The move remains a finding
  for `--fail-on-findings` because positional callers must change. A missing
  read can still produce `lost-parameter`, and other public declaration
  changes retain `public-signature`.
- Jeny pairs uniquely named tests in the same language even across files.
  It checks for skips, missing titles, fewer recognizable assertions and
  a small set of JS and TypeScript matcher changes such as `toEqual` to
  `toBeDefined`. For JavaScript and TypeScript, review follows direct
  calls to named local functions and constant arrows, including direct
  TypeScript calls with type arguments and named test callbacks. It
  resolves named and default imports of those functions from local files
  with recognizable assertions. Each call site counts, including calls
  to a callback returned by a local helper. This includes a local callback
  returned in a plain object and destructured by the caller, as in
  `const { verify } = await prepare()`. When a lower assertion count
  involves an ambiguous returned callback, review lists the unresolved
  calls in `uncertain`. Recursive paths stop at the repeated call.
  Expansion is limited to 16 levels and 4,096 calls per test. Dynamic
  dispatch, unrecognized imports and renamed tests can still need manual
  review.
- Jeny compares new violations and increases above a configured limit.
  Clone comparisons reserve unchanged copies first. After a split, review
  can match at least two thirds of a block to unused token sequences from
  earlier copies. Web comparisons tolerate changed statement terminators
  and shared imports before the function. When both callers move code into
  the same new helper, review discounts the call and a simple guard that
  returns its result, up to half the block. A new contiguous stretch as
  long as the token minimum still counts.
  Two short wrappers can also delegate to the same new
  helper when its normalized body matches both former implementations.
  See [duplicate blocks](README.md#duplicate-blocks)
  for grouping and counting. Cycle identity uses component membership
  across recognized file renames. A different closing line alone has no
  effect. New suppression comments, including `// jeny-ignore-next-line`,
  `// @ts-ignore` and `// eslint-disable-next-line`, are reported separately.
  A rule-scoped Jeny exception with a reason is labeled as documented.
  It still produces `new-suppression`. Editing only the explanation does
  not add another suppression.

Use two complete trees with comparable ignore rules. A file excluded from
one snapshot may look absent. Move detection is heuristic.
A report with zero findings
cannot establish that two programs behave identically.

## Prune · Trace the callers before removing anything

```sh
./bin/jeny prune demo --explain
./bin/jeny prune demo-after --explain
./bin/jeny prune src --rule unreferenced --top 10
```

Use `--top N` to limit each section of a prune text report, including
uncertain callers and kept helpers. Counts, JSON and exit status still
cover every matching result.

In the original snapshot, `retired_rate` has no observed caller. In the
second snapshot a [historical test](demo-after/rates_test.blood#L3) calls
it. The production path is unchanged.

```text
test "historical fee" -> retired_rate
handling_fee          -> current_rate
```

| Classification | What the evidence supports |
| --- | --- |
| `unreferenced` | No observed entry point reaches this private helper. A closed cycle alone does not make it reachable. Check callers outside the scan. |
| `test-only` | Tests still need this helper. Jeny keeps it and shows the test path with `--explain`. |
| `keep` | A production reference reaches the helper. Use `--explain` to see the path, including callbacks. |
| `unknown` | A possible string lookup, dynamic access or ambiguous definition makes removal advice unreliable. |
| `unused-import` | The binding appears unused. Verify module side effects before removing an import. |
| `unreachable` | A direct exit precedes the statement in the same block. |

Public functions and protected entry points are excluded from private
removal candidates. The graph tracks production, test and uncertain
references separately. It stores one shortest path per origin, showing at
most the last 32 references in a long chain. Private definitions in recognized
test files are excluded from the shortlist. Both `keep` and `test-only`
count toward `summary.kept`. Neither triggers `--fail-on-findings`.

Jeny recognizes Blood test blocks, Rust test attributes and `cfg(test)`
regions, common `test` and `it` calls and test filename conventions. Ordinary
references outside candidate functions serve as entry points. Web modules
are isolated. Plain scripts share a name index, Blood uses namespaces and
Rust uses conservative name matching. Generated calls, frameworks, reflection,
unrecognized test runners and files outside the selected tree can hide or
misclassify callers. Scan the project root when possible.

## Local AI

Use `--ai` for one advisory pass after the static analysis. It accepts
`--ai local` and `--ai=local` as aliases. No configuration file can turn on AI.
You can always inspect the same inputs first.

```sh
./bin/jeny review demo demo-ai --ai-preview --intent "Preserve discounts"
./bin/jeny review demo demo-ai --ai --intent "Preserve discounts" --json
./bin/jeny improve demo --ai
./bin/jeny prune demo-after --ai
./bin/jeny explain examples/routing.rs --ai
```

### What the model can add

In [demo-ai/cart.ts](demo-ai/cart.ts#L4), `cartTotal` still accepts a discount.
It passes `0` into `oldTotal`, an alias for
[receiptTotal](demo-ai/receipt.js#L1). The earlier code applies the discount.
The wrapper is smaller. Static review flags `lost-parameter` at line 4. A local
Inkling run cited line 4 and recommended forwarding `discount` and adding a
positive-discount test. Try `cartTotal([10, 20], 5)`. The original returns
`25` and the broken wrapper returns `30`. Compare the
[corrected wrapper](demo-after/cart.ts#L4).

| Command | How Jeny selects context |
| --- | --- |
| `review` | Starts with locations of static changes, then samples changed files, including changes without new findings. Keeps both versions together and uses spare room for a distant edit in the same file. For a direct named JS or TS import it can include an unchanged exported helper already inside the scan. |
| `improve` | Starts with the highest-ranked refactorings and their supporting copies, imports or definitions. |
| `prune` | Includes removal candidates, caller evidence and uncertain references. A missing caller in a sample never proves that deletion is safe. |
| `scan`, `check`, `explain` | Samples findings and matching copies. If no findings were selected, these commands and `improve` can sample a function from the first file with code. |

For a busy review, Jeny selects static findings first. It then gives
priority to changed files or functions named in `--intent`, using
case-insensitive matches on identifier words of at least three bytes.
It favors edits that change the code tokens over edits to comments or
spacing. This ranking affects only AI evidence. The static report still
covers the full comparison.

### Running Inkling

**On demand** is the default for `--ai`. Jeny executes the trusted launcher
`~/bin/inkling-server` using a private Unix socket in a temporary directory
with mode `0700`. It waits for `GET /health`, sends one non-streaming request to
`POST /v1/chat/completions`, then stops its child and removes the socket.
A nonblocking lock on that launcher prevents simultaneous Jeny jobs from
loading the same installation twice. Interrupting the request with Ctrl-C
cancels AI and leaves the static report available.

The tested installation uses Inkling 2 Mini IQ4_NL with llama.cpp
`llama-server` build b12600. The executable, weights and launcher are
separate from Jeny. Jeny downloads nothing. To use a different trusted
launcher, set `JENY_INKLING_SERVER` to its absolute path. Jeny starts it
from `/` with a small environment including `HOME`, a system `PATH`,
`INKLING_HOST` (the Unix socket filename) and `INKLING_CTX=12288`.
The launcher should `exec` the server in the foreground, use the model's
chat template and pass on the flags supplied by Jeny. These include offline
mode, disabled web UI and a short reasoning budget.

For the tested file layout, a minimal launcher can look like this. Adapt
the binary, local model path and GPU settings to your installation. Keep an
existing working launcher in place.

```sh
#!/bin/sh
set -eu
exec "$HOME/.local/bin/llama-server" \
  -m "$HOME/.local/share/llama/models/Inkling-2-Mini-IQ4_NL.gguf" \
  --host "$INKLING_HOST" --alias inkling-2-mini --jinja \
  -c "$INKLING_CTX" -np 1 -ngl 99 --fit off -ub 512 "$@"
```

**Reuse a server** with `--ai --ai-port 8080`. Set the port to your trusted
Inkling instance. Jeny connects only to `127.0.0.1`, ignores HTTP proxy settings
and never follows redirects. This mode does not start or stop a process.
Use a server that handles the Inkling alias, JSON Schema output and
non-streaming responses. Jeny accepts a content length or connection-close
framing. It does not accept chunked transfer encoding.

### What leaves the scanner

- `--ai-preview` prints the selected evidence without starting a model or
  opening a model connection. Git comparisons still read Git objects. Preview takes precedence even when `--ai` is present.
  With `--json`, `ai.preview` contains the user data passed to the model.
  `--intent` adds your goal, up to 1,000 UTF-8 bytes.
- A request contains the command, intent, relative paths, brief finding
  descriptions and at most six numbered excerpts. Each excerpt has up to
  22 lines and 1,080 bytes of numbered code. Individual lines can be clipped
  at 260 bytes. Jeny bounds the serialized user data at 7,300 bytes. It
  rechecks selected files against the scan and skips changed content.
  The [system prompt and schema](src/ai_chat.blood) are fixed by Jeny.
- Code, comments, paths and goals can contain confidential text. Jeny
  does not redact secrets. Check preview and use `--exclude`, `jeny.json` or `.jenyignore`
  for directory scans. The local launcher or server must be trusted with
  the request. Jeny has no cloud fallback, tools for the model, or chat
  history. A separately managed server can have its own logging policy.
- AI sees only a sample. A validated citation means the numbered line was in
  the input. The interpretation can still be wrong. Check the suggestion and
  run the relevant tests before applying it.

### AI output and limits

Ordinary JSON has no `ai` field. Opting in adds `ai.status`, `model`, `sources`
(the excerpt count), `limited`, `notes` and sometimes a `message`. Each note
has a `location`, `side`, quoted `evidence`, `observation` and `next_step`.
Jeny derives locations and quotes from the selected source. It keeps at most
two notes, drops duplicate citations and omits the reasoning field.

| `ai.status` | Meaning |
| --- | --- |
| `preview` | Input shown. The model did not run. |
| `ok` | A complete answer was parsed. The notes list can be empty. |
| `skipped` | Incomplete scan or no eligible evidence, including identical review snapshots. |
| `unavailable` | The local launcher or server could not complete the request. |
| `timeout` | The request exceeded the startup and inference budget. Use `--ai-timeout N` for 1 to 900 seconds. The default is 240. |
| `cancelled` | The user interrupted the local request. |
| `invalid` | The response was malformed, truncated or lacked usable citations. |

All AI statuses preserve static findings, summary counts and exit codes.
Use `ai.status` to distinguish an empty model answer from a failed request.
`--fail-on-findings` counts only static findings.

## Reports and CI

`--explain` includes evidence in the terminal. `--functions` adds measurements
for the analyzed tree, or for the newer tree in `review`. Use `--json` for
machine-readable output. File locations are one-based and inclusive.

- `command`, `root`, `summary`, `findings` and `warnings` describe the run.
  `review` also includes `before_root`. A location with `side: "before"`
  belongs to the earlier snapshot.
- Every result has a `rule`, `location` and `reason`. Optional fields include
  `symbol`, `before`, `after`, `examples` and `evidence`. Suggested test
  inputs are strings. Each evidence entry has a role, location and detail.
- For `improve`, `addresses` contains zero-based indexes into `source_findings`.
  In the demo, `[0, 4]` identifies the import and duplicate. A reuse suggestion
  also includes `estimated_lines_saved`. The array order is the ranking.
- `unmatched`, `new_exceptions`, `uncertain` and `kept` are separate from
  actionable findings. Empty optional lists are omitted.
  `prune --explain` includes the retained paths in `kept`. These categories
  do not trigger `--fail-on-findings`.
  Review offers `--fail-on-unmatched` for changed files and
  `--fail-on-new-exceptions` for allowlist additions.

`improve`, `review` and `prune` exit with 0 for a complete report by default. Add
`--fail-on-findings` to return 1 for any actionable finding. Warnings take
precedence and return 2. Incomplete scans withhold review comparisons and
prune candidates. Improve can show partial metrics and copies while withholding
delegation advice. Invalid arguments also return 2.

## Follow the implementation

The [scanner](src/scan.blood) shares a single analysis pass per snapshot.
The [Git reader](src/git_analysis.blood) feeds those same checks, with
[Git tests](tests/git_review.py) using temporary local repositories.
[Reuse](src/improve.blood), [comparison](src/review.blood) and
[reachability](src/prune.blood) consume different in-memory facts.
The [command tests](src/commands_test.blood), [CLI suite](tests/cli.sh)
and [Linux isolation test](tests/isolation.sh) cover the packaged behavior.
The [AI integration suite](tests/local_ai.py) uses simulated servers to test
launch, cleanup, interruptions, request boundaries and output validation.

