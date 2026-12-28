"""Reference and re-export regressions using disposable web projects."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


APP = Path(os.environ.get("JENY_BIN", Path(__file__).resolve().parents[1] / "bin/jeny")).resolve()


class References(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def report(self, command):
        raw = subprocess.check_output(
            [APP, command, ".", "--json", "--explain"], cwd=self.root, timeout=10,
        )
        data = json.loads(raw)
        self.assertEqual(data["warnings"], [])
        return data

    def assert_dead(self, *expected):
        for command, rule in (("scan", "dead-code"), ("prune", "unreferenced")):
            rows = self.report(command)["findings"]
            got = sorted(f["symbol"] for f in rows if f["rule"] == rule)
            self.assertEqual(got, sorted(expected), command)

    def assert_unused(self, *expected):
        for command in ("scan", "prune"):
            result = self.report(command)
            unused = [f["symbol"] for f in result["findings"] if f["rule"] == "unused-import"]
            self.assertEqual(sorted(unused), sorted(expected), command)
            if command == "scan":
                self.assertEqual(result["summary"]["unused_imports"], len(expected))

    def test_arrow_expression_ends_before_next_statement(self):
        self.write("qa/view.ts", """
const button = (id: string) => getElement(id)!
button('ok').click()
const countClick = () => clicks++
countClick()
const widget = () => createWidget<Element>
widget()
const isVisible = () => ready()
!isVisible() && fail()
const unused = () => true
""")
        self.assert_dead("unused")
        functions = self.report("scan")["files"][0]["functions"]
        for f in functions:
            self.assertEqual(f["end_line"], f["line"], f["name"])

    def test_continued_expressions_are_not_calls_from_an_entry_point(self):
        self.write("qa/poll.ts", """
function gone() { return false }
const alsoGone = () => !
    gone()
function hidden() { return 0 }
const threshold = () => count >
    hidden()
const later = () => true &&
    !gone()
""")
        self.assert_dead("gone", "alsoGone", "hidden", "threshold", "later")

    def test_next_line_test_and_production_calls(self):
        self.write("first.ts", """
function invoke() { return 1 }
invoke()
const button = (key: string) => query(key)
test("active", () => button("go"))
const abandoned = () => 0
""")
        self.write("qa.ts", """
function qa() { return true }
qa()
""")
        self.assert_dead("abandoned")
        self.assertEqual(
            [f["symbol"] for f in self.report("prune")["kept"] if f["rule"] == "test-only"],
            ["button"],
        )

    def test_fixture_call_chain_is_retained_but_unused_helpers_are_reported(self):
        self.write("fixtures/setup.ts", """
function makeValue() { return 4 }
const build = () => makeValue()
function neverUsed() { return false }
test("build fixture", () => expect(build()).toBe(4))
""")
        self.write("verify.js", """
function validate() { return true }
it("accepts", () => validate())
""")
        result = self.report("prune")
        self.assertEqual([r["symbol"] for r in result["findings"]], ["neverUsed"])
        self.assertEqual(result["summary"]["kept"], 3)
        kept = {r["symbol"]: r for r in result["kept"]}
        self.assertEqual(set(kept), {"makeValue", "build", "validate"})
        for row in kept.values():
            self.assertEqual(row["rule"], "test-only")
            self.assertIn("Keep", row["reason"])
            self.assertEqual(row["evidence"][0]["role"], "test")
        self.assertEqual(kept["makeValue"]["evidence"][1]["detail"], "build -> makeValue")
        for flags in ((), ("--explain",)):
            raw = subprocess.check_output(
                [APP, "prune", ".", "--rule=test-only", "--path=fixtures",
                 "--fail-on-findings", "--json", *flags], cwd=self.root, timeout=10)
            scoped = json.loads(raw)
            self.assertEqual(scoped["summary"]["kept"], 2)
            self.assertEqual(scoped["findings"], [])

    def test_test_helper_after_a_semicolon_free_arrow(self):
        self.write("ui.test.ts", """
const page = () => getPage()!
test("ui", async () => { await page().open() })
""")
        self.assert_dead()

    def test_dynamic_lookups_are_not_dead_and_keep_callees(self):
        self.write("qa/browser.ts", """
function button() { return locate() }
function locate() { return 1 }
function leftover() {}
export const run = registry['button']
""")
        self.assert_dead("leftover")
        unsure = self.report("prune")["uncertain"]
        self.assertEqual({f["symbol"] for f in unsure}, {"button", "locate"})

    def test_dynamic_dispatch_scope_and_global_member_lookup(self):
        self.write("ui.ts", "function action() {}\nwindow.action()\n")
        self.write("tasks.ts", "function dispatch() {}\nexport const open = name => registry[name]")
        self.write("other.ts", "function notCalled() {}\nexport const id = 3")
        self.assert_dead("notCalled")
        self.assertEqual(
            {f["symbol"] for f in self.report("prune")["uncertain"]},
            {"action", "dispatch"},
        )

    def test_tests_and_qa_cross_file_references(self):
        self.write("ui.ts", "function open() { inspectPage() }\nfunction inspectPage() {}\nexport const flag = 1")
        self.write("tests/check.spec.ts", "import {open as launch} from '../ui.js'\nit('works', launch)")
        self.write("globals.js", "function button() {}")
        self.write("qa/check.mjs", "import 'setup'; button()")
        self.write("other.ts", "function open() {}\nexport const id = 3")
        self.assert_dead("open")
        rows = self.report("prune")["uncertain"]
        self.assertEqual({f["symbol"] for f in rows}, {"open", "inspectPage", "button"})
        self.assertFalse(any(f["location"]["path"] == "other.ts" for f in rows))

    def test_plain_scripts_and_closed_reference_cycles(self):
        self.write("app.js", "function kept() {}\nfunction a(){ b() }\nfunction b(){ a() }")
        self.write("qa/run.js", "kept()")
        self.assert_dead("a", "b")

    def test_named_commonjs_and_source_alias_callers(self):
        self.write("src/ui.ts", "function show() {}\nexport const active = true")
        self.write("src/table.js", "function sort() {}\nmodule.exports.ready = true")
        self.write("tests/app.ts", "import {show as display} from '@/ui'; display()")
        self.write("qa/run.cjs", "const {sort: run} = require('../src/table'); run()")
        self.assert_dead()
        uncertain = self.report("prune")["uncertain"]
        self.assertEqual(
            {f["symbol"]: f["evidence"][0]["location"]["path"] for f in uncertain},
            {"show": "tests/app.ts", "sort": "qa/run.cjs"},
        )

    def test_test_titles_and_shadowed_parameters_are_not_uses(self):
        self.write("app.ts", """
function button() {}
function helper() {}
test("button", () => expect(true))
export function run(helper) { return helper() }
""")
        self.assert_dead("button", "helper")

    def test_local_and_remote_reexports_preserve_only_matching_bindings(self):
        self.write("index.ts", """
import {one, two, three as local, unrelated, unused} from './shared'
export {one, local as visible}
export {two as second} from "./shared"
export {unrelated} from './other'
export {visible as unused} from './shared'
""")
        self.assert_unused("unrelated", "unused")

    def test_reexports_match_original_names_even_when_order_and_aliases_differ(self):
        self.write("barrel.ts", """
export { load as publicLoad, type Result as R } from './loader'
import {load as localLoad, type Result as LocalResult, stale} from './loader'
import type {Widget as W} from './types'
export type {Widget} from './types'
export {bare} from './standalone'
""")
        self.assert_unused("stale")

    def test_default_and_star_reexports(self):
        self.write("index.ts", """
import Main, {helper} from './app'
export {default as Application} from './app'
import * as tools from './tools'
export * as api from './tools'
import OldDefault, {Entry} from './catalog'
export * from './catalog'
""")
        self.assert_unused("helper", "OldDefault")

    def test_reexport_labels_do_not_keep_unrelated_helpers(self):
        self.write("barrel.js", """
function stale() {}
export {stale} from './lib'
function used() {}
export {used as renamed}
""")
        self.assert_dead("stale")


if __name__ == "__main__":
    unittest.main()
