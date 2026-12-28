"""Coupling and review regressions on local TypeScript dependency graphs."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
JENY = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class Components(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)

    def write(self, name, code):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")

    def run_jeny(self, *args):
        return subprocess.run([JENY, *args], cwd=self.root, text=True, check=True,
                              capture_output=True, timeout=15).stdout

    def report(self, *args):
        return json.loads(self.run_jeny(*args, "--json"))

    def test_all_internal_sites_and_real_shortest_cycle(self):
        self.write("a.ts", "import { b } from './b';\nimport './outside';")
        self.write("b.ts", "export { c } from './c';\nexport const b = 1")
        self.write("c.ts", "import './a';\nimport type { D } from './d';\n"
                           "async function load() { return import('./d') }")
        self.write("d.ts", "export type D = number;\nexport const c = 0;\nimport './c';")
        self.write("outside.ts", "export const x = true;")
        report = self.report("coupling")
        self.assertEqual(len(report["findings"]), 1)
        cycle = report["findings"][0]
        self.assertEqual(cycle["members"], ["a.ts", "b.ts", "c.ts", "d.ts"])
        self.assertEqual(cycle["cycle"], ["c.ts", "d.ts", "c.ts"])
        self.assertTrue(cycle["runtime_cycle"])
        self.assertFalse(cycle["type_only"])
        self.assertEqual([(e["from"], e["to"], e["line"]) for e in cycle["edges"]], [
            ("a.ts", "b.ts", 1), ("b.ts", "c.ts", 1), ("c.ts", "a.ts", 1),
            ("c.ts", "d.ts", 2), ("c.ts", "d.ts", 3), ("d.ts", "c.ts", 3),
        ])
        self.assertTrue(cycle["edges"][4]["dynamic"])
        self.assertEqual(cycle["edges"][3]["kind"], "type-only")
        self.assertEqual(cycle["edges"][4]["kind"], "value")
        # Two different import declarations to d.ts, but just one neighbor.
        modules = {m["path"]: m for m in report["modules"]}
        self.assertEqual(modules["c.ts"]["fan_out"], 2)
        self.assertEqual(modules["d.ts"]["fan_in"], 1)
        self.assertEqual(len(modules["c.ts"]["imports"]), 3)
        self.assertEqual(report["cycle_summary"]["shortest"], [cycle["cycle"]])
        rendered = self.run_jeny("coupling")
        for sample in ("a.ts:1", "c.ts:2", "c.ts:3", "d.ts:3", "type-only", "value", "dynamic"):
            self.assertIn(sample, rendered)

    def test_shorter_path_at_a_later_branch(self):
        self.write("a.ts", "import './b'; import './c';")
        self.write("b.ts", "import './d';")
        self.write("c.ts", "import './d';")
        self.write("d.ts", "import './e'; import './f';")
        self.write("e.ts", "import './a';")
        self.write("f.ts", "import './g';")
        self.write("g.ts", "import './d';")
        report = self.report("coupling")
        self.assertEqual(report["cycle_summary"]["shortest"], [["d.ts", "f.ts", "g.ts", "d.ts"]])
        self.assertEqual(len(report["findings"][0]["edges"]), 9)

    def test_type_only_star_mixed_and_default_type_identifier(self):
        self.write("a.ts", "import type { Widget as W } from './b';\n"
                           "export { type Part, type Item as Thing } from './b';\n"
                           "export type * from './b';\n"
                           "import type * as Types from './b';")
        self.write("b.ts", "export type { A as Another } from './a';")
        self.write("c.ts", "import { type T, run as go } from './d';\n"
                           "import type from './d';\n"
                           "import { type as label } from './d';\n"
                           "import Named, { type Flag } from './d';")
        self.write("d.ts", "import { type C } from './c';")
        report = self.report("coupling")
        cycles = {c["members"][0]: c for c in report["findings"]}
        self.assertTrue(cycles["a.ts"]["type_only"])
        self.assertFalse(cycles["a.ts"]["runtime_cycle"])
        self.assertFalse(cycles["c.ts"]["type_only"])
        self.assertFalse(cycles["c.ts"]["runtime_cycle"])
        self.assertEqual(report["cycle_summary"]["cycles"], 2)
        self.assertEqual(report["cycle_summary"]["type_only"], 1)
        modules = {m["path"]: m["imports"] for m in report["modules"]}
        self.assertEqual([e["names"] for e in modules["a.ts"]],
                         [["Widget"], ["Part", "Item"], ["*"], ["* as Types"]])
        self.assertEqual([e["names"] for e in modules["c.ts"]],
                         [["T", "run"], ["type"], ["type"], ["Named", "Flag"]])
        for link in modules["a.ts"] + modules["b.ts"] + modules["d.ts"]:
            self.assertEqual(link["kind"], "type-only")
        for link in modules["c.ts"]:
            self.assertEqual(link["kind"], "value")
        text = self.run_jeny("coupling", "--explain")
        self.assertIn("Widget", text)
        self.assertIn("Part, Item", text)
        self.assertIn("2 cycles", text)
        self.assertIn("1 type-only", text)

    def test_dynamic_literals_and_destructured_commonjs(self):
        self.write("src/a.ts", "const { join: alias, sum } = require('./b');\n"
                               "const load = () => import('@/b', { with: { type: 'json' } });\n"
                               "const external = (id) => import('./' + id);\n"
                               "const lazy = () => import(`./b`);")
        self.write("src/b.ts", "export * from './a';")
        report = self.report("coupling")
        edges = report["findings"][0]["edges"]
        self.assertEqual([e["line"] for e in edges], [1, 2, 4, 1])
        self.assertEqual(edges[0]["names"], ["join", "sum"])
        self.assertTrue(edges[1]["dynamic"] and edges[2]["dynamic"])
        self.assertTrue(all(link["kind"] == "value" for link in edges))

    def test_explicit_type_queries_and_value_require_properties(self):
        self.write("a.ts", "import type Mod = require('./b');\n"
                           "type Item = import('./b').Item;\n"
                           "type Entire = typeof import('./b');")
        self.write("b.ts", "export type { A } from './a';")
        self.write("consumer.js", "const save = require('./b').record;")
        report = self.report("coupling")
        modules = {m["path"]: m["imports"] for m in report["modules"]}
        self.assertEqual([item["kind"] for item in modules["a.ts"]], ["type-only"] * 3)
        self.assertEqual(modules["a.ts"][1]["names"], ["Item"])
        self.assertEqual(modules["consumer.js"][0]["names"], ["record"])
        self.assertEqual(report["cycle_summary"]["type_only"], 1)

    def test_native_names_on_edges(self):
        self.write("src/left.rs", "use crate::right::{send as emit, read};")
        self.write("src/right.rs", "use crate::left::run;")
        self.write("loop.blood", "namespace app\npub fn step() { repeat() }")
        self.write("retry.blood", "namespace app\npriv fn repeat() { step() }")
        report = self.report("coupling")
        self.assertEqual(report["cycle_summary"]["cycles"], 2)
        names = {e["from"]: e["names"] for f in report["findings"] for e in f["edges"]}
        self.assertEqual(names, {"src/left.rs": ["send", "read"], "src/right.rs": ["run"],
                                 "loop.blood": ["repeat"], "retry.blood": ["step"]})

    def test_one_representative_per_component_in_shortest_five(self):
        for name in ("a", "b", "c", "d", "e", "f"):
            self.write(name + ".ts", f"import './{name}'")
        self.write("g.ts", "import './h'")
        self.write("h.ts", "import './g'")
        summary = self.report("coupling")["cycle_summary"]
        self.assertEqual(summary["cycles"], 7)
        self.assertEqual(summary["type_only"], 0)
        self.assertEqual(summary["shortest"], [[c + ".ts"] * 2 for c in "abcde"])
        self.assertEqual(self.report("coupling", "g.ts")["cycle_summary"],
                         {"cycles": 0, "type_only": 0, "shortest": []})

    def test_review_ignores_changed_closing_edge_for_existing_component(self):
        self.write("before/a.ts", "import './b'; import './c';")
        self.write("after/a.ts", "import './c'; import './b';")
        for side in ("before", "after"):
            self.write(side + "/b.ts", "import './a'")
            self.write(side + "/c.ts", "import './a'")
        result = self.report("review", "before", "after")
        self.assertNotIn("new-dependency-cycle", [f["rule"] for f in result["findings"]])

    def test_review_does_not_flag_a_surviving_subcycle_after_removal(self):
        self.write("before/a.ts", "import './b'; import './c';")
        self.write("after/a.ts", "import './b';")
        for side in ("before", "after"):
            self.write(side + "/b.ts", "import './a'")
            self.write(side + "/c.ts", "import './a'")
        result = self.report("review", "before", "after")
        self.assertNotIn("new-dependency-cycle", [f["rule"] for f in result["findings"]])

    def test_review_points_at_the_new_edge(self):
        self.write("before/a.ts", "export const x = 1;")
        self.write("after/a.ts", "export const x = 1;\nimport './b';")
        for side in ("before", "after"):
            self.write(side + "/b.ts", "import './a'")
        result = self.report("review", "before", "after")
        new = [f for f in result["findings"] if f["rule"] == "new-dependency-cycle"]
        self.assertEqual(len(new), 1)
        self.assertEqual((new[0]["location"]["path"], new[0]["location"]["line"]), ("a.ts", 2))


if __name__ == "__main__":
    unittest.main()
