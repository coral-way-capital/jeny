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
        result = self.data("next", "--limit", "20", "--fail-on-findings", code=1)
        self.assertEqual(result["available"], 24)
        self.assertEqual(len(result["tasks"]), 20)
        self.assert_selected(result)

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
