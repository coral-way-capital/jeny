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
        rendered = self.run_jeny("coupling", "--explain")
        for sample in ("a.ts:1", "c.ts:2", "c.ts:3", "d.ts:3", "type-only", "value", "dynamic"):
            self.assertIn(sample, rendered)

    def test_separate_components_and_nested_cycles_on_the_same_graph(self):
        # A one-way link between two cyclic groups cannot join their members.
        graph = {"a": "c", "b": "dc", "c": "ab", "d": "be",
                 "e": "f", "f": "ge", "g": "h", "h": "f"}
        for name, imports in graph.items():
            self.write(name + ".ts", "".join(f"import './{i}';\n" for i in imports))
        report = self.report("coupling")
        groups = {tuple(c["members"]): c for c in report["findings"]}
        left, right = ("a.ts", "b.ts", "c.ts", "d.ts"), ("e.ts", "f.ts", "g.ts", "h.ts")
        self.assertEqual(set(groups), {left, right})
        self.assertEqual(report["cycle_summary"]["cycles"], 2)
        self.assertEqual(self.report("scan")["health"]["cycles"]["count"], 2)
        self.assertEqual(groups[left]["cycle"], ["b.ts", "d.ts", "b.ts"])
        self.assertEqual(groups[left]["nested_cycles"],
                         [["a.ts", "c.ts", "a.ts"], ["b.ts", "c.ts", "b.ts"]])
        self.assertIn(["f.ts", "g.ts", "h.ts", "f.ts"], groups[right]["nested_cycles"])
        self.assertIn("a.ts -> c.ts -> a.ts", self.run_jeny("coupling", "--explain"))
        # Removing the return edge splits the left group into two components.
        self.write("c.ts", "import './a';")
        split = self.report("coupling")
        self.assertEqual({tuple(c["members"]) for c in split["findings"]},
                         {("a.ts", "c.ts"), ("b.ts", "d.ts"), right})

    def test_compact_output_and_explicit_module_limits(self):
        for i in range(120):
            self.write(f"unit{i:03d}.ts", f"import './unit{(i + 1) % 120:03d}';\n")
        brief = self.run_jeny("coupling")
        self.assertLess(len(brief.splitlines()), 20)
        self.assertIn("1 cycle", brief)
        self.assertIn("120 members", brief)
        self.assertIn("--explain", brief)
        self.assertNotIn("Unresolved", brief)
        self.assertNotIn("unit119.ts", brief)
        for extra in ([], ["--explain"]):
            args = ["coupling", "--top", "2", *extra]
            text = self.run_jeny(*args)
            self.assertIn("Unresolved", text)
            self.assertIn("unit001.ts", text)
            self.assertNotIn("unit119.ts", text)
            self.assertIn("118 more", text)
            self.assertLess(len(text.splitlines()), 35)
            full = self.report(*args)
            self.assertEqual(len(full["modules"]), 120)
            self.assertEqual(len(full["findings"][0]["edges"]), 120)
        explain = self.run_jeny("coupling", "--explain")
        self.assertLess(len(explain), 6000)
        self.assertNotIn("unit119.ts", explain)
        for label in ("100 more members", "100 more edges", "100 more modules", "--json"):
            self.assertIn(label, explain)
        self.assertIn("unit119.ts", self.run_jeny("coupling", "--explain", "--top=120"))
        self.write("unit119.ts", "export const end = true;")
        clean = self.run_jeny("coupling")
        self.assertIn("0 cycles", clean)
        self.assertNotIn("unit", clean)
        self.write("unit000.ts", "".join(f"import './unit{i:03d}';\n" for i in range(1, 120)))
        limited = self.run_jeny("coupling", "--explain", "--top=1")
        self.assertIn("L1 -> unit001.ts", limited)
        self.assertNotIn("L2 ->", limited)
        self.assertIn("118 more", limited)

    def test_explain_bounds_imports_names_nested_cycles_and_findings(self):
        names = ", ".join(f"name{i}" for i in range(80))
        source = [f"import {{ {names} }} from './leaf000';\n"]
        for i in range(100):
            name = f"leaf{i:03d}"
            source.append(f"import './{name}';\n")
            self.write(f"{name}.ts", "import './hub';")
        self.write("hub.ts", "".join(source))
        for i in range(30):
            # Place the hub inside both the module and component limits.
            group = f"group{i:02d}" if i < 15 else f"other{i:02d}"
            self.write(f"{group}.ts", f"import './{group}';")
        text = self.run_jeny("coupling", "--explain")
        self.assertLess(len(text), 16000)
        for label in ("11 more findings", "79 more nested cycles", "81 more imports",
                      "60 more names", "111 more modules"):
            self.assertIn(label, text)
        self.assertNotIn("name79", text)
        data = self.report("coupling", "--explain", "--top=1", "--path", "hub.ts")
        self.assertEqual(len(data["modules"]), 1)
        self.assertEqual(len(data["modules"][0]["imports"]), 101)
        self.assertEqual(len(data["modules"][0]["imports"][0]["names"]), 80)
        self.assertEqual(len(data["findings"][0]["nested_cycles"]), 99)
        self.assertEqual(len(data["findings"][0]["edges"]), 201)

    def test_explain_bounds_warnings_and_preserves_incomplete_status(self):
        for i in range(35):
            self.write(f"broken{i}.ts", "function unfinished() {")
        result = subprocess.run([JENY, "coupling", "--explain"], cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("15 more warnings", result.stdout)
        self.assertIn("35 warnings", result.stdout)

    def test_wide_imports_cannot_expand_default_explain_past_the_text_budget(self):
        names = ", ".join("veryLongName" * 6 + str(i) for i in range(20))
        self.write("types.ts", "export const value = 0;")
        for i in range(12):
            self.write(f"importer{i}.ts", f"export {{ {names} }} from './types';\n" * 12)
        text = self.run_jeny("coupling", "--explain")
        self.assertLess(len(text.encode()), 66000)
        self.assertIn("more lines", text)
        self.assertIn("13 files", text)
        self.assertGreater(len(self.run_jeny("coupling", "--explain", "--top=20")), 100000)

    def test_literal_return_import_connects_large_groups_without_hiding_a_pair(self):
        for i in range(362):
            edges = f"import './node{(i + 1) % 362:03d}';\n"
            if i == 1:
                edges += "import './node000';\n"
            self.write(f"node{i:03d}.ts", edges)
        self.write("side.ts", "import './peer'; import './node000';")
        self.write("peer.ts", "import './side';")
        pair = {"side.ts", "peer.ts"}
        self.write("node361.ts", "import './node000'; export const load = id => import('./' + id);")
        separate = self.report("coupling")
        self.assertEqual(sorted(len(f["members"]) for f in separate["findings"]), [2, 362])
        for link in ("import(`./side`)", "import('./side', {with: {type: 'json'}})"):
            self.write("node361.ts", f"import './node000'; export const load = () => {link};")
            joined = self.report("coupling", "--path=side.ts")
            group, = joined["findings"]
            self.assertEqual(len(group["members"]), 364)
            self.assertTrue(group["runtime_cycle"])
            self.assertIn(pair, [set(p) for p in group["nested_cycles"]])
            self.assertTrue(any(e["from"] == "node361.ts" and e["to"] == "side.ts"
                                and e["dynamic"] for e in group["edges"]))
            text = self.run_jeny("coupling")
            self.assertLess(len(text.splitlines()), 20)
            self.assertIn("peer.ts -> side.ts -> peer.ts", text)

    def test_cut_suggestions_shrink_the_value_component_when_applied(self):
        sources = {}
        for i in range(90):
            name = f"part{i:03d}.ts"
            # The shortest loop is inside one cluster. Cutting either link
            # between the clusters leaves a much smaller largest component.
            start = (i // 45) * 45
            edges = [start + (i + 1) % 45, start + (i - 1) % 45]
            if i in (0, 45):
                edges.append(45 - i)
            sources[name] = "".join(f"import './part{j:03d}';\n" for j in edges)
            self.write(name, sources[name])
        args = ("coupling", "--explain")
        cycle, = self.report(*args)["findings"]
        cuts = cycle["cut_candidates"]
        self.assertEqual(len(cuts), 2)
        text = self.run_jeny(*args)
        self.assertIn("Value cut", text)
        self.assertIn("90 -> 45", text)
        self.assertIn("part000.ts:3 -> part045.ts", text)
        for cut in cuts:
            self.assertEqual((cut["before_members"], cut["largest_remaining"]), (90, 45))
            edge, = cut["edges"]
            self.assertIn(edge, cycle["edges"])
            self.assertEqual(edge["kind"], "value")
            path = edge["from"]
            lines = sources[path].splitlines(keepends=True)
            del lines[edge["line"] - 1]
            self.write(path, "".join(lines))
            changed = self.report("coupling")
            self.assertEqual(max(len(r["members"]) for r in changed["findings"]), cut["largest_remaining"])
            self.write(path, sources[path])

    def test_cut_requires_all_parallel_value_imports_and_ignores_type_edges(self):
        for i in range(8):
            target = (i + 1) % 8
            self.write(f"part{i}.ts", f"import type {{ T }} from './part{target}';\n"
                       f"import './part{target}';\nexport const load = () => import('./part{target}');")
        cycle, = self.report("coupling")["findings"]
        cut = cycle["cut_candidates"][0]
        self.assertEqual((cut["before_members"], cut["largest_remaining"]), (8, 1))
        self.assertEqual([e["line"] for e in cut["edges"]], [2, 3])
        self.assertTrue(all(e["kind"] == "value" for e in cut["edges"]))
        self.assertIn("together", self.run_jeny("coupling", "--explain"))
        self.write("part0.ts", "import type { T } from './part1';")
        mixed, = self.report("coupling")["findings"]
        self.assertFalse(mixed["runtime_cycle"])
        self.assertNotIn("cut_candidates", mixed)
        self.assertNotIn("Value cut", self.run_jeny("coupling", "--explain"))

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

    def test_inline_import_types_do_not_close_a_runtime_cycle(self):
        self.write("b.ts", "import './a'; export interface Value { id: number }")
        types = """export interface Record {
  value: import('./b').Value;
  choices?: ReadonlyArray<import('./b').Value>;
  source: typeof import('./b');
}
type Pair = { left: import('./b').Value };
let item: import('./b').Value;
function copy(x: import('./b').Value): import('./b').Value { return x; }
class Box { value: import('./b').Value; }
const cast = source as import('./b').Value;
const checked = source satisfies import('./b').Value;
const typed = source as Array<import('./b').Value>;
const checkedObject = source satisfies {value: import('./b').Value};
class Collection extends Base<import('./b').Value> {
  size = 1
  first?: import('./b').Value
}
declare function item(): import('./b').Value;
let position: number, value: import('./b').Value;
"""
        self.write("a.ts", types)
        cycle, = self.report("coupling")["findings"]
        self.assertFalse(cycle["runtime_cycle"])
        links = [e for e in cycle["edges"] if e["from"] == "a.ts"]
        self.assertEqual([e["names"] for e in links], [["Value"], ["Value"], ["*"]] + [["Value"]] * 13)
        self.assertTrue(all(e["kind"] == "type-only" and not e["dynamic"] for e in links))
        for expr in ("import('./b')", "({ value: import('./b') })", "ready ? cached() : import('./b')",
                     "typeof import('./b')", "import('./b').then(use)", "x as unknown || import('./b')",
                     "a < b && !!import('./b') && c > (d + 1)",
                     "x satisfies Record<string, unknown> && import('./b')"):
            self.write("a.ts", types + "export const load = () => " + expr + ";")
            cycle, = self.report("coupling")["findings"]
            self.assertTrue(cycle["runtime_cycle"], expr)
            edge = [e for e in cycle["edges"] if e["from"] == "a.ts"][-1]
            self.assertEqual((edge["kind"], edge["dynamic"]), ("value", True))
        self.write("a.ts", "type Amount = number\nuse(import('./b'))")
        self.assertTrue(self.report("coupling")["findings"][0]["runtime_cycle"])

    def test_scan_health_counts_runtime_groups_like_coupling(self):
        self.write("a.ts", "import type { B } from './b';")
        self.write("b.ts", "import './a';")
        self.write("types.ts", "import type { T } from './types';")
        self.write("values.ts", "export const x = 0;")
        for count, code in ((0, "export const x = 0;"), (1, "import './values';"),
                            (2, "import './values'; import './a';")):
            self.write("values.ts", code)
            if count == 2:
                self.write("a.ts", "import type { B } from './b'; import './b';")
            summary = self.report("coupling")["cycle_summary"]
            self.assertEqual(summary["runtime"], count)
            for args in ((), ("--path=types.ts",)):
                health = self.report("scan", *args)["health"]
                self.assertEqual(health["cycles"]["count"], summary["cycles"])
                self.assertEqual(health["cycles"]["runtime"], count)
                self.assertNotIn("runtime", health["metrics"])

    def test_runtime_count_distinguishes_mixed_groups_with_and_without_value_cycles(self):
        self.write("a.ts", "import './b';")
        self.write("b.ts", "type A = import('./a').A;")
        self.write("c.ts", "import type { D } from './d'; import './d';")
        self.write("d.ts", "import './c';")
        summary = self.report("coupling")["cycle_summary"]
        self.assertEqual((summary["cycles"], summary["type_only"], summary["runtime"]), (2, 0, 1))
        self.assertIn("2 cycles   0 type-only   1 runtime", self.run_jeny("coupling"))
        for path, count in (("b.ts", 0), ("c.ts", 1)):
            summary = self.report("coupling", "--path", path)["cycle_summary"]
            self.assertEqual((summary["cycles"], summary["runtime"]), (1, count))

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
                         {"cycles": 0, "type_only": 0, "runtime": 0, "shortest": []})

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
        self.assertNotIn("cycle_splits", result["effectiveness"])

    def test_review_explains_split_and_classifies_each_surviving_component(self):
        files = {
            "a": "import './b';",
            "b": "import './a'; import './c';",
            "c": "import './d';",
            "d": "import type { C } from './c'; import './e';",
            "e": "import type { F } from './f';",
            "f": "import type { E } from './e';",
        }
        for name, code in files.items():
            self.write(f"before/{name}.ts", code + (" import './a';" if name == "f" else ""))
            self.write(f"after/{name}.ts", code)
        result = self.report("review", "before", "after", "--rule", "new-dependency-cycle", "--fail-on-findings")
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["effectiveness"]["removed_dependencies"], 1)
        self.assertEqual(result["before_health"]["cycles"]["count"], 1)
        self.assertEqual(result["health"]["cycles"]["count"], 3)
        split, = result["effectiveness"]["cycle_splits"]
        self.assertEqual(split["before"]["member_count"], 6)
        self.assertEqual({(r["representative"], r["member_count"], r["type_only"], r["runtime_cycle"])
                          for r in split["after"]}, {("a.ts", 2, False, True), ("c.ts", 2, False, False),
                                                     ("e.ts", 2, True, False)})
        text = self.run_jeny("review", "before", "after")
        self.assertIn("split into 3 cyclic components", text)
        self.assertIn("a.ts   2 members   value cycle", text)
        self.assertIn("c.ts   2 members   mixed, no value cycle", text)
        self.assertIn("e.ts   2 members   type-only, no value cycle", text)
        coupling = self.run_jeny("coupling", "after")
        self.assertIn("split", coupling)
        self.assertIn("mixed, no value cycle", coupling)
        self.assertIn("type-only, no value cycle", coupling)
        # A real new edge in a surviving group remains a review finding.
        self.write("after/a.ts", "import './b'; import './a';")
        fresh = self.report("review", "before", "after", "--rule", "new-dependency-cycle")
        self.assertEqual(len(fresh["findings"]), 1)
        self.assertEqual(fresh["findings"][0]["location"]["path"], "a.ts")

    def test_more_unrelated_cycles_are_not_a_split(self):
        for side in ("before", "after"):
            self.write(f"{side}/a.ts", "import './b';")
            self.write(f"{side}/b.ts", "import './a';")
        self.write("after/other.ts", "import './other';")
        data = self.report("review", "before", "after")
        self.assertNotIn("cycle_splits", data["effectiveness"])
        self.assertIn("new-dependency-cycle", {r["rule"] for r in data["findings"]})

    def test_split_includes_a_successor_that_gained_a_member(self):
        # Removing the return edge separates three groups. The last one
        # renames f to m and adds h, while a fourth cycle is unrelated.
        edges = {"a": "b", "b": "ac", "c": "d", "d": "ce", "e": "f", "f": "g", "g": "e"}
        after = dict(edges, e="m", g="eh", h="e", z="z")
        after["m"] = after.pop("f")
        for side, graph in (("before", dict(edges, g="ea")), ("after", after)):
            for name, targets in graph.items():
                self.write(f"{side}/{name}.ts", "".join(f"import './{t}';" for t in targets))
        args = ("review", "before", "after", "--rule", "new-dependency-cycle")
        report = self.report(*args)
        split, = report["effectiveness"]["cycle_splits"]
        self.assertEqual(split["before"]["member_count"], 7)
        self.assertEqual(len(split["after"]), 3)
        self.assertEqual({r["representative"]: (r["member_count"], r["retained_members"], r["added_members"])
                          for r in split["after"]},
                         {"a.ts": (2, 2, 0), "c.ts": (2, 2, 0), "e.ts": (4, 3, 1)})
        self.assertIn("e.ts   4 members   value cycle   3 retained, 1 added", self.run_jeny(*args))
        self.assertEqual({row["location"]["path"] for row in report["findings"]}, {"g.ts", "z.ts"})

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
