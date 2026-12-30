#!/bin/sh
# Black-box tests. Empty PATH and no HOME keep optional AI tests model-free.
set -eu
cd "$(dirname "$0")/.."
app="${JENY_BIN:-$PWD/bin/jeny}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
count=0

expect_status() {
    want=$1
    shift
    code=0
    env -i PATH= "$app" "$@" > "$tmp/out" 2> "$tmp/err" || code=$?
    if [ "$code" -ne "$want" ]; then
        echo "Expected exit $want, got $code for $*" >&2
        cat "$tmp/out" "$tmp/err" >&2
        exit 1
    fi
    count=$((count + 1))
}
contains() {
    if ! grep -F -q -- "$1" "$tmp/out"; then
        echo "Missing text $1" >&2
        cat "$tmp/out" >&2
        exit 1
    fi
}

expect_status 0 --version
printf '%s\n' 'jeny 0.15.0' | cmp - "$tmp/out"
expect_status 0 --help
contains 'Jeny 0.15.0'
contains 'Your favorite code janitor'
contains '--fail-on-unmatched'
contains '--fail-on-new-exceptions'
contains '--respect-gitignore'
contains '--line-ranges'
contains 'antigravity (agy)'
expect_status 0 next demo --agent agy --json
contains '"agent":"antigravity"'
expect_status 0 fix demo --agent antigravity --preview --json
contains 'built-in finish'
expect_status 2 fix demo --agent agy --json
contains 'Cannot find agy on PATH'
expect_status 0 scan examples --functions
contains 'Jeny 0.15.0'
contains 'dispatch'
contains '4 files'
contains '3 findings'
contains 'Analysis complete   0 scanner warnings'
expect_status 1 check examples
contains 'Analysis complete   0 scanner warnings'
contains 'Quality check failed   3 findings'
contains 'also at examples/checkout.ts'
expect_status 0 scan examples --explain
contains '1 entry  +10 match (L2)  +1 if (L4)  +1 && (L4)'
expect_status 0 scan examples --json --explain
contains '"version":"0.15.0"'
contains '"line":2,"token":"match","points":10'
expect_status 1 check examples --json
contains '"duplicated_blocks":1'
contains '"max_complexity":13'
contains '"function":"total"'
contains '"value":72'
cp "$tmp/out" "$tmp/first"
expect_status 0 scan examples --format=json
cmp "$tmp/out" "$tmp/first"
expect_status 0 check examples --max-complexity 13 --max-params=7 --min-tokens 73
contains 'Quality check passed   0 findings'
expect_status 0 check examples --max-complexity 13 --max-params=7 --no-duplicates
expect_status 1 check examples/routing.rs --max-lines 14 --max-complexity 20
contains 'function-lines'
expect_status 1 check examples/legacy.js --max-depth 0
contains 'nesting'
expect_status 0 scan demo --explain
contains 'max CC 7   max Cog 17'
contains 'delivery_fee  17 > 15'
contains '+4 if (L6)'
contains 'Statement follows an unconditional return on line 14.'
contains 'receipt.js:1-11  (67 tokens)'
contains 'also at demo/cart.ts:3-13'
contains 'subtotal -> sum'
contains '5 findings'
expect_status 1 check demo --json --explain
contains '"unused_imports":1,"dead_functions":1,"unreachable_statements":1'
contains '"renamed_blocks":1,"duplicated_blocks":1,"findings":5'
contains '"rule":"unused-import"'
contains '"symbol":"oldTotal"'
contains '"function":"retired_rate"'
contains '"rule":"renamed-duplicate"'
contains '"original":"prices","replacement":"items"'
contains '"cognitive_decisions"'
cp "$tmp/out" "$tmp/demo"
expect_status 0 scan demo --json --explain
cmp "$tmp/out" "$tmp/demo"
expect_status 1 check demo --json --exact-only
contains '"renamed_blocks":0,"duplicated_blocks":0,"findings":4'
expect_status 1 check demo --no-dead-code --json
contains '"dead_functions":0,"unreachable_statements":0'
contains '"findings":3'
expect_status 1 check demo --no-unused-imports --json
contains '"unused_imports":0'
contains '"findings":4'
expect_status 0 check demo --no-dead-code --no-unused-imports --max-cognitive=17 --exact-only
expect_status 0 check demo --no-duplicates --no-dead-code --no-unused-imports --max-cognitive 17 --json
contains '"duplicates_enabled":false'
contains '"renamed":false'
expect_status 0 check demo/delivery.rs --max-cognitive 17
expect_status 1 check demo/delivery.rs --max-cognitive 16
contains 'cognitive-complexity'
expect_status 2 scan demo --max-cognitive -1
expect_status 2 scan demo --max-cognitive=1000001

# Run the self-check before creating source fixtures in an in-tree TMPDIR.
expect_status 0 check .
expect_status 0 check src --json
contains '"findings":[]'

# Cross-file reachability and Rust method resolution must not depend on file order.
mkdir "$tmp/mixed"
printf 'namespace inventory\npriv fn count() -> u64 { 1 }\n' > "$tmp/mixed/a.blood"
printf 'namespace inventory\npub fn stock() -> u64 { count() }\n' > "$tmp/mixed/z.blood"
printf 'use crate::{Paint, Brush}; pub fn f(b: Brush) { b.paint(); }\n' > "$tmp/mixed/a.rs"
printf 'pub trait Paint { fn paint(&self); }\n' > "$tmp/mixed/z.rs"
printf 'import React, {Panel} from "ui"\nexport const page = () => <Panel />\n' > "$tmp/mixed/page.tsx"
expect_status 0 check "$tmp/mixed" --json
contains '"files":5'
expect_status 1 check "$tmp/mixed" --exclude z.blood
contains 'count'
printf 'use crate::OldThing;\nfn orphan() {}\n' > "$tmp/mixed/new.rs"
expect_status 1 check "$tmp/mixed" --json
contains '"unused_imports":1,"dead_functions":1'
contains '"symbol":"OldThing"'
printf 'import { drop } from "dep";\nexport function run() {\n' > "$tmp/broken.js"
expect_status 2 check "$tmp/broken.js"
contains 'Analysis incomplete   1 scanner warning'
contains 'Quality check inconclusive'
expect_status 2 scan "$tmp/broken.js" --json
contains '"unused_imports":0'
contains '"dead_functions":0'
expect_status 2 scan "$tmp/missing" --json
contains 'Cannot access scan path'
expect_status 2 scan "$tmp/first"
expect_status 2 check --min-tokens 0
expect_status 2 check --unrecognized
expect_status 2 scan examples --max-lines 123bad
expect_status 2 scan --max-depth 2 --max-params
mkdir "$tmp/source" "$tmp/source/target" "$tmp/source/vendor" "$tmp/source/node_modules"
cp examples/legacy.js "$tmp/source/plain name.js"
cp examples/routing.rs "$tmp/source/target/code.rs"
cp examples/routing.rs "$tmp/source/vendor/code.rs"
cp examples/legacy.js "$tmp/source/node_modules/dep.js"
cp examples/legacy.js "$tmp/source/name.min.js"
cp examples/legacy.js "$tmp/source/skip.gen.js"
cp examples/checkout.ts "$tmp/source/declarations.d.ts"
ln -s . "$tmp/source/loop"
ln -s "$PWD/examples/receipt.blood" "$tmp/source/link.blood"
printf '*.gen.js\n' > "$tmp/source/.jenyignore"
expect_status 0 check "$tmp/source" --json
contains '"files":1'
contains 'plain name.js'
expect_status 2 scan "$tmp/source" --exclude 'plain name.js'
expect_status 2 scan "$tmp/source/link.blood"
printf 'function unfinished() { if (x) {\n' > "$tmp/source/unclosed.js"
expect_status 2 scan "$tmp/source" --json
contains 'Unbalanced delimiters'
printf '\377\376' > "$tmp/invalid.ts"
expect_status 2 check "$tmp/invalid.ts" --json
contains 'UTF-8'
excludes_text() {
    if grep -F -q -- "$1" "$tmp/out"; then
        echo "Unexpected text $1" >&2
        cat "$tmp/out" >&2
        exit 1
    fi
}

# New commands run with an empty environment and have no write mode.
expect_status 0 improve demo --explain
contains 'return oldTotal(prices, discount);'
contains '8 code lines'
contains 'receipt.js:1-11'
contains 'delivery.rs:6'
expect_status 0 improve demo --json
contains '"command":"improve"'
contains '"source_findings":[{"rule":"unused-import"'
contains '"addresses":[0,4]'
contains '"estimated_lines_saved":8'
contains '"rule":"simplify-function"'
contains '"rule":"renamed-duplicate"'
cp "$tmp/out" "$tmp/ranked"
expect_status 1 improve demo --fail-on-findings --format=json
cmp "$tmp/ranked" "$tmp/out"
expect_status 0 improve demo --exact-only --json
excludes_text 'reuse-import'
expect_status 0 improve demo --no-unused-imports --json
excludes_text 'reuse-import'
contains 'review-duplicate'
expect_status 0 improve demo --no-duplicates --max-cognitive 17 --fail-on-findings --json
contains '"findings":[]'
mkdir "$tmp/partial"
cp demo/cart.ts "$tmp/partial/"
sed 's/Math.round/Math.floor/' demo/receipt.js > "$tmp/partial/receipt.js"
expect_status 0 improve "$tmp/partial" --json
contains '"rule":"review-duplicate"'
contains '"value":57'
excludes_text 'reuse-import'
cp demo/receipt.js "$tmp/partial/"
printf '%s\n' 'fn malformed(' > "$tmp/partial/invalid.rs"
expect_status 2 improve "$tmp/partial" --json --fail-on-findings
excludes_text 'reuse-import'
contains '"warnings":1'

expect_status 0 review demo demo-after --explain
contains 'boundary-change'
contains 'weight > 25  ->  weight >= 25'
contains 'false to true'
contains '24, 25, 26'
contains '1 finding'
expect_status 0 review demo/delivery.rs --json demo-after/delivery.rs
contains '"command":"review"'
contains '"before_root":"demo/delivery.rs"'
contains '"examples":["24","25","26"]'
contains '"line":6'
expect_status 1 review --fail-on-findings demo demo-after
expect_status 0 review demo demo --json --fail-on-findings
contains '"findings":[]'
expect_status 0 review demo-after demo-after --functions --json
contains '"files":[{"path":"cart.ts"'
expect_status 0 review demo demo-after --exclude delivery.rs --fail-on-findings
expect_status 2 review demo
expect_status 2 review demo demo-after demo
expect_status 2 review demo demo-after/delivery.rs --json
contains 'two files or two directories'
expect_status 2 review demo/cart.ts demo/receipt.js
contains 'same language'
expect_status 2 review "$tmp/missing" demo --json
contains '"findings":[]'
expect_status 2 review demo "$tmp/partial" --json
contains '"findings":[]'
printf '%s\n' 'export function f(x) { return x > 25; }' > "$tmp/old.js"
printf '%s\n' '// explanation' 'export function f(x){return x /* boundary */ > 25;}' > "$tmp/new.js"
expect_status 0 review "$tmp/old.js" "$tmp/new.js" --json --fail-on-findings
contains '"findings":[]'
printf '%s\n' 'export function f(x){return x >= 25;}' > "$tmp/new.js"
expect_status 1 review "$tmp/old.js" "$tmp/new.js" --json --fail-on-findings
contains '"rule":"boundary-change"'
expect_status 0 review "$tmp/old.js" "$tmp/new.js" --fail-on-unmatched
printf '%s\n' 'export function extra() { return 1; }' >> "$tmp/new.js"
expect_status 1 review "$tmp/old.js" "$tmp/new.js" --rule unmatched --fail-on-unmatched --explain
contains '1 unmatched functions or groups'
contains 'extra'
expect_status 2 scan demo --fail-on-unmatched
expect_status 1 review demo-after demo --json --fail-on-findings
contains '"rule":"new-renamed-duplicate"'
contains '"rule":"new-unused-import"'
contains '"rule":"missing-test"'
expect_status 0 review demo-after demo --json --no-unused-imports --no-duplicates
excludes_text '"rule":"new-renamed-duplicate"'
excludes_text '"rule":"new-unused-import"'

expect_status 0 prune demo --json --explain
contains '"command":"prune"'
contains '"rule":"unreferenced"'
contains '"rule":"keep"'
contains 'handling_fee -> current_rate'
excludes_text 'complexity 17'
expect_status 0 prune demo-after --explain
contains 'test-only'
contains 'test "historical fee" -> retired_rate'
contains 'rates_test.blood:3'
contains 'handling_fee -> current_rate'
expect_status 1 prune demo-after --json --fail-on-findings
contains '"kept":2'
contains '"rule":"unreachable"'
excludes_text '"rule":"keep"'
excludes_text '"rule":"test-only"'
expect_status 0 prune demo-after --rule test-only --json --fail-on-findings
contains '"kept":1'
contains '"findings":[]'
expect_status 0 prune demo --no-dead-code --no-unused-imports --json --fail-on-findings
contains '"findings":[]'
expect_status 0 prune demo --no-unused-imports --json
excludes_text '"rule":"unused-import"'
expect_status 2 prune "$tmp/partial" --json --fail-on-findings
contains '"findings":[]'
expect_status 2 prune demo --delete
expect_status 2 improve demo --apply
expect_status 1 scan demo --fail-on-findings
expect_status 0 improve src --fail-on-findings
expect_status 0 review src src --fail-on-findings
# Everyday commands must not depend on a launcher or alter the report shape.
expect_status 0 explain demo --json
excludes_text '"ai":'
cp "$tmp/out" "$tmp/explain"
expect_status 0 scan demo --explain --json
cmp "$tmp/explain" "$tmp/out"
expect_status 1 review demo demo-ai --fail-on-findings --json
contains '"rule":"lost-parameter"'
excludes_text '"ai":'
expect_status 0 review demo demo-ai --ai-preview --intent "Preserve discounts" --json
contains '"status":"preview"'
contains '"sources":3'
contains '"intent":"Preserve discounts"'
contains '"side":"before"'
contains '"side":"after"'
contains '"side":"context"'
contains 'return oldTotal(prices, 0);'
contains 'imported as oldTotal'
excludes_text '"path":"delivery.rs"'
expect_status 0 review demo demo-ai --ai-preview --exclude receipt.js --json
contains '"sources":2'
excludes_text '"side":"context"'
expect_status 0 review demo/cart.ts demo-ai/cart.ts --ai-preview --json
contains '"sources":2'
excludes_text '"side":"context"'
expect_status 0 improve demo --ai local --ai-preview --json
contains '"status":"preview"'
contains '"focus":"reuse-import'
expect_status 1 check demo --ai-preview --json
contains '"command":"check"'
expect_status 0 prune demo-after --ai-preview --json
contains '"focus":"unreachable'
excludes_text '"path":"rates_test.blood"'
expect_status 0 explain demo --ai-preview --json
contains '"command":"explain"'
expect_status 0 scan examples --ai-preview --json
contains '"command":"scan"'
expect_status 0 review demo demo --ai --json
contains '"status":"skipped"'
expect_status 0 prune demo --no-dead-code --no-unused-imports --ai --json
contains '"status":"skipped"'
expect_status 2 scan "$tmp/partial" --ai --json
contains '"status":"skipped"'
expect_status 2 review "$tmp/partial" demo --ai-preview --json
contains '"status":"skipped"'
excludes_text '"evidence":'
expect_status 0 improve demo --ai=local --json
contains '"status":"unavailable"'
contains 'inkling-server'
expect_status 1 check demo --ai --json
contains '"status":"unavailable"'
contains '"findings":5'
expect_status 2 explain demo --ai=cloud
expect_status 2 scan demo --intent "Keep discounts"
expect_status 2 scan demo --ai --intent " "
expect_status 2 scan demo --ai --ai-port=0
expect_status 2 scan demo --ai --ai-port=65536
expect_status 2 scan demo --ai --ai-port=example.com
expect_status 2 scan demo --ai-timeout=10
expect_status 2 scan demo --ai --ai-timeout=901
expect_status 2 scan demo --ai --ai-url=http://example.com
# Git is optional and only used by pathless review.
expect_status 0 --help
contains 'Compare Git HEAD'
contains '--staged'
contains '--since REV'
contains '--last'
expect_status 2 review --json
contains 'Git is required'
contains '"warnings":1'
expect_status 2 review --staged --json --ai
contains '"status":"skipped"'
expect_status 2 review --last --json
contains 'Git is required'
expect_status 2 review --since main --json
contains 'Git is required'
expect_status 2 scan --staged
expect_status 2 improve --since main
expect_status 2 review --staged --last
expect_status 2 review --last --since HEAD
expect_status 2 review --staged --since=main
expect_status 2 review --staged demo demo-after
expect_status 2 review --since
expect_status 2 review --since=--output
expect_status 0 review demo demo-ai --json
excludes_text '"git":'
echo "$count CLI cases passed."
