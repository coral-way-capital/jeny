"""The ranked queue shares the findings contract and prints usable paths."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class NextTests(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)
        self.src = self.root / "src"

    def cli(self, *args, cwd=None, code=0):
        result = subprocess.run([APP, *args], cwd=cwd or self.root,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, (args, result.stderr, result.stdout[:800]))
        return result.stdout

    def data(self, *args, **opts):
        return json.loads(self.cli(*args, "--json", **opts))

    def assert_selected(self, result):
        tasks = result["tasks"]
        if "available" in result:
            self.assertEqual(result["summary"]["available_tasks"], result["available"])
            self.assertEqual(result["summary"]["selected_tasks"], len(tasks))
        else:
            self.assertNotIn("available_tasks", result["summary"])
        self.assertEqual(result["summary"]["findings"], len(tasks))
        self.assertEqual(len(result["findings"]), len(tasks))
        for task, finding in zip(tasks, result["findings"]):
            for key in ("id", "rule", "location", "symbol", "delegation"):
                self.assertEqual(finding.get(key, ""), task.get(key, ""))
            self.assertEqual(finding["reason"], task["goal"])
            self.assertEqual(finding.get("evidence", []), task["evidence"])

    def test_limit_is_applied_before_mirroring_the_queue(self):
        self.src.mkdir()
        for number in range(24):
            (self.src / f"file{number}.ts").write_text(
                f'import {{ unused }} from "./lib"; export const value = {number};\n')
        default = self.data("next")
        self.assertEqual(default["summary"]["available_tasks"], 24)
        self.assertEqual(default["summary"]["selected_tasks"], 1)
        self.assert_selected(default)
        result = self.data("next", "--limit", "20", "--fail-on-findings", code=1)
        self.assertEqual(result["available"], 24)
        self.assertEqual(len(result["tasks"]), 20)
        self.assert_selected(result)

    def test_next_counts_suppressed_source_findings_even_with_an_empty_queue(self):
        self.src.mkdir()
        (self.src / "read.ts").write_text(
            "export function read() {\n"
            "  // jeny-ignore-next-line silent-failure -- missing is allowed\n"
            "  try { load() } catch { return null }\n}\n")
        (self.root / "other.ts").write_text("function unused() {}\n")
        (self.root / "jeny.json").write_text(json.dumps({
            "allowlist": [{"rule": "dead-code", "symbol": "unused"}],
        }))
        for args, count in [(("src/read.ts",), 1), ((), 2), (("--path", "src/**"), 1)]:
            for command in ("scan", "improve", "next"):
                result = self.data(command, *args)
                self.assertEqual(result["summary"]["suppressed"], count, (command, args))
                self.assertEqual(result["findings"], [])
        self.assertIn("2 suppressed", self.cli("next"))
        (self.src / "read.ts").write_text("export function read() { return null }\n")
        self.assertEqual(self.data("next", "src/read.ts")["summary"]["suppressed"], 0)

    def test_unscoped_queue_can_rank_an_out_of_scope_hotspot_first(self):
        self.src.mkdir()
        (self.src / "job.ts").write_text('import { unused } from "./lib";')
        (self.root / "landing.ts").write_text("export function busy(x){if (x) return 1; return 0;}")
        args = ("next", "--max-complexity=1")
        default = self.data(*args)
        self.assertEqual(default["tasks"][0]["location"]["path"], "landing.ts")
        self.assertIn("--path", default["scope_hint"])
        self.assertIn("--path", self.cli(*args))
        scoped = self.data(*args, "--path", "src/**")
        self.assertEqual(scoped["tasks"][0]["location"]["path"], "src/job.ts")
        self.assertEqual(scoped["filtered_out"], 1)
        self.assertEqual(scoped["available"], 1)
        self.assert_selected(scoped)

    def test_findings_follow_agent_selection(self):
        shutil.copytree(ROOT / "demo", self.src)
        cart = self.src / "cart.ts"
        cart.write_text(cart.read_text().replace("let subtotal", "/*" + "x" * 12000 + "*/\n  let subtotal"))
        result = self.data("next", "src", "--agent", "inkling")
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(result["tasks"]), 1)
        self.assertNotEqual(result["tasks"][0]["id"], self.data("next", "src")["tasks"][0]["id"])
        self.assert_selected(result)

    def test_directory_location_evidence_and_functions_use_the_same_prefix(self):
        shutil.copytree(ROOT / "demo", self.src)
        text = self.cli("next", "src", "--functions")
        self.assertIn("src/cart.ts:3-13", text)
        self.assertIn("src/receipt.js  (JavaScript)", text)
        self.assertIn("1 finding   0 warnings", text)
        baseline = self.data("next", cwd=self.src)["tasks"][0]
        self.assertEqual(baseline["location"]["path"], "cart.ts")
        for path in ("src", "./src/", self.src):
            with self.subTest(path=path):
                result = self.data("next", path, "--functions", "--explain")
                task = result["tasks"][0]
                self.assertEqual(task["id"], baseline["id"])
                self.assertEqual(task["location"]["path"], str(Path(path) / "cart.ts"))
                self.assertEqual([e["location"]["path"] for e in task["evidence"]],
                                 [str(Path(path) / name) for name in ("cart.ts", "receipt.js")])
                for file in result["files"]:
                    self.assertTrue((self.root / file["path"]).is_file(), file["path"])
                self.assert_selected(result)

    def test_improve_prefixes_locations_evidence_and_source_copies_once(self):
        shutil.copytree(ROOT / "demo", self.src)
        self.assertIn("src/cart.ts:3-13", self.cli("improve", "src"))
        self.assertIn("src/receipt.js:1-11", self.cli("improve", "src", "--explain"))
        for path in ("./src/", self.src):
            data = self.data("improve", path, "--path", "src/cart.ts", "--functions", "--explain")
            row, = data["findings"]
            self.assertEqual(row["location"]["path"], str(Path(path) / "cart.ts"))
            locations = [e["location"] for e in row["evidence"]]
            for f in data["source_findings"]:
                locations.append(f["location"])
                if f["original"]:
                    locations.append(f["original"])
            for location in locations + data["files"]:
                self.assertTrue((self.root / location["path"]).is_file(), location)
        self.assertIn("src/delivery.rs:1-17", self.cli("improve", "src/delivery.rs"))
        deep = self.src / ("nested" * 20)
        deep.mkdir()
        shutil.copy(ROOT / "demo/delivery.rs", deep)
        self.assertIn(f"{deep}/delivery.rs:1-17", self.cli("improve", deep))

    def test_filters_select_before_limit_and_preserve_ids_in_both_queues(self):
        self.src.mkdir()
        (self.src / "a.ts").write_text("export function busy(x){if (x) return 1; return 0;}")
        (self.src / "b.ts").write_text("import { unused } from './lib';")
        args = ["next", "src", "--max-complexity=1"]
        self.assertIn("--path", self.cli(*args))
        self.assertIn("--rule", self.cli(*args))
        full = self.data(*args, "--limit", "10")
        self.assertIn("--path", full["scope_hint"])
        self.assertIn("--rule", full["scope_hint"])
        self.assertEqual([t["rule"] for t in full["tasks"]], ["simplify-function", "unused-import"])
        for extra in ([], ["--agent", "inkling"]):
            for scope in (["--path", "src/b.ts"], ["--rule", "unused-import"],
                          ["--path", "b.ts", "--rule", "unused-import"]):
                with self.subTest(extra=extra, scope=scope):
                    result = self.data(*args, *scope, *extra)
                    self.assertEqual(result["available"], 1)
                    self.assertEqual(result["filtered_out"], 1)
                    self.assertNotIn("scope_hint", result)
                    self.assertEqual(result["tasks"], full["tasks"][1:])
                    self.assert_selected(result)
        none = self.data(*args, "--rule", "unused-import", "--path", "src/a.ts", "--fail-on-findings")
        self.assertEqual(none["filtered_out"], 2)
        self.assertEqual(none["tasks"], [])
        self.assertIn("2 outside scope", self.cli(*args, "--path", "missing"))

    def test_direct_file_and_parent_relative_paths(self):
        nested = self.src / "shared code"
        nested.mkdir(parents=True)
        (nested / "file.ts").write_text('import { unused } from "./lib";\n')
        for cwd, path in ((self.root, "src/shared code/file.ts"), (self.src, "../src/shared code/file.ts")):
            with self.subTest(path=path):
                result = self.data("next", path, cwd=cwd)
                self.assertEqual(result["tasks"][0]["location"]["path"], path)
                self.assertIn(path + ":1", self.cli("next", path, cwd=cwd))
                self.assert_selected(result)

    def test_display_paths_do_not_change_pinned_previews_or_verification(self):
        shutil.copytree(ROOT / "demo", self.src)
        after = shutil.copytree(self.src, self.root / "after")
        shutil.copy(ROOT / "demo-after/cart.ts", after)
        task = self.data("next", "src", "--agent", "codex")["tasks"][0]
        preview = self.data("fix", task["id"], "src", "--agent", "codex", "--preview")
        original = preview["results"][0]["preview"]["task"]
        self.assertEqual(original["id"], task["id"])
        self.assertEqual(original["location"]["path"], "cart.ts")
        self.assertEqual(self.data("verify", task["id"], "src", "after")["status"], "static-pass")
        self.assertEqual(task["location"]["path"], "src/cart.ts")

    def test_empty_and_incomplete_input_keep_the_queue_empty(self):
        self.src.mkdir()
        file = self.src / "file.ts"
        file.write_text("export const value = 1")
        clean = self.data("next", "src", "--fail-on-findings")
        self.assertEqual(clean["tasks"], [])
        self.assert_selected(clean)
        file.write_text("export function broken( {")
        incomplete = self.data("next", "src", code=2)
        self.assertEqual(incomplete["tasks"], [])
        self.assert_selected(incomplete)
        self.assertEqual(incomplete["warnings"][0]["path"], "src/file.ts")
        self.assertEqual(self.data("next", "missing", code=2)["warnings"][0]["path"], "missing")


if __name__ == "__main__":
    unittest.main()
