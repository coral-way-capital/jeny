#!/bin/sh
# Optional Linux distribution test. Requires bubblewrap on the host only.
set -eu
cd "$(dirname "$0")/.."
isolated_jeny() {
    bwrap --unshare-all --clearenv --die-with-parent \
        --ro-bind "${JENY_BIN:-$PWD/bin/jeny}" /jeny \
        --ro-bind "$PWD/examples" /examples \
        --ro-bind "$PWD/demo" /demo \
        --ro-bind "$PWD/demo-after" /demo-after \
        --ro-bind "$PWD/demo-ai" /demo-ai \
        --ro-bind "$PWD/src" /src \
        /jeny "$@"
}
isolated_jeny check /src
code=0
missing=$(isolated_jeny review --staged --json --ai-preview) || code=$?
test "$code" -eq 2
printf '%s\n' "$missing" | grep -Fq 'Git is required'
printf '%s\n' "$missing" | grep -Fq '"status":"skipped"'
result=$(isolated_jeny scan /examples --json --explain)
printf '%s\n' "$result" | grep -Fq '"duplicated_blocks":1'
printf '%s\n' "$result" | grep -Fq '"token":"match","points":10'
demo=$(isolated_jeny scan /demo --json --explain)
for rule in unused-import cognitive-complexity unreachable dead-code renamed-duplicate; do
    printf '%s\n' "$demo" | grep -Fq "\"rule\":\"$rule\""
done
improvements=$(isolated_jeny improve /demo --json)
printf '%s\n' "$improvements" | grep -Fq '"estimated_lines_saved":8'
printf '%s\n' "$improvements" | grep -Fq 'return oldTotal(prices, discount);'
changes=$(isolated_jeny review /demo /demo-after --json)
printf '%s\n' "$changes" | grep -Fq '"rule":"boundary-change"'
printf '%s\n' "$changes" | grep -Fq '"examples":["24","25","26"]'
cleanup=$(isolated_jeny prune /demo-after --json --explain)
printf '%s\n' "$cleanup" | grep -Fq '"rule":"test-only"'
printf '%s\n' "$cleanup" | grep -Fq 'handling_fee -> current_rate'
preview=$(isolated_jeny review /demo /demo-ai --ai-preview --json)
printf '%s\n' "$preview" | grep -Fq '"status":"preview"'
printf '%s\n' "$preview" | grep -Fq '"side":"context"'
explain=$(isolated_jeny explain /demo --ai --json)
printf '%s\n' "$explain" | grep -Fq '"status":"unavailable"'
metrics=$(isolated_jeny metrics /demo --json)
for item in breakdown peak_live database_writes; do
    printf '%s\n' "$metrics" | grep -Fq "\"$item\":"
done
plan=$(isolated_jeny next /demo --json)
printf '%s\n' "$plan" | grep -Fq '"id":"JNY-5c70720e91d9dc7b"'
isolated_jeny next /demo --agent inkling --json | grep -Fq '"agent":"inkling"'
isolated_jeny next /demo --agent antigravity --json | grep -Fq '"agent":"antigravity"'
isolated_jeny fix /demo --agent agy --preview --json | grep -Fq '"status":"preview"'
isolated_jeny fix /demo --agent codex --preview --json | grep -Fq '"status":"preview"'
isolated_jeny coupling /demo --json | grep -Fq '"fan_out":1'
isolated_jeny drift /demo --json | grep -Fq '"command":"drift"'
code=0
bad=$(isolated_jeny verify JNY-5c70720e91d9dc7b /demo /demo-ai --json) || code=$?
test "$code" -eq 1
printf '%s\n' "$bad" | grep -Fq '"rule":"lost-parameter"'
code=0
history=$(isolated_jeny hotspots /demo --json) || code=$?
test "$code" -eq 2
printf '%s\n' "$history" | grep -Fq 'Git is required'
printf '%s\n' "Standalone commands, agent previews, verification and missing-Git diagnostics passed in isolation."
