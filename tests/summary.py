"""Bounded terminal output and comparable full-scan health measurements."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class Summary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "a.ts").write_text("export function simple() { return 42; }\n")

    def cli(self, *args, code=0):
        p = subprocess.run([APP, *args], cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, code, (args, p.stderr, p.stdout[:200]))
        return p.stdout

    def data(self, *args, code=0):
        return json.loads(self.cli(*args, "--json", code=code))

    def many(self):
        data = "".join(f"export function task{i}(x) {{ if(x) return {i}; return 0; }}\n"
                       for i in range(250))
        (self.root / "bulk.ts").write_text(data + "export function hardest(a,b){if(a){if(b) return b;}return a;}\n")

    def test_health_components_are_independent_of_presentation(self):
        self.assertEqual(self.data("scan")["score"], 100)
        (self.root / "b.ts").write_text("import './c';\nfunction stale(){return 0;}\n")
        (self.root / "c.ts").write_text("import './b';\n")
        out = self.data("scan")
        h = out["health"]
        self.assertEqual(h["cycles"]["count"], 1)
        self.assertEqual(h["cycles"]["penalty"], 3.75)
        self.assertEqual(h["cycles"]["max_penalty"], 15)
        self.assertEqual(h["cycles"]["saturation_percent"], 25)
        self.assertFalse(h["cycles"]["near_saturation"])
        self.assertEqual(h["other"]["count"], 1)
        self.assertAlmostEqual(out["score"], 100 - sum(h[k]["penalty"] for k in ("metrics", "duplicates", "other", "cycles")))
        for command in ("metrics", "improve", "scan"):
            self.assertEqual(out["score"], self.data(command, "--path", "a.ts")["score"])
            self.assertIn("Health", self.cli(command))

    def test_health_identifies_saturation_without_changing_the_score(self):
        self.many()
        args = ("scan", "--max-complexity=1", "--no-duplicates")
        data = self.data(*args)
        part = data["health"]["metrics"]
        self.assertEqual(part["count"], 251)
        self.assertEqual(part["penalty"], 29.7)
        self.assertEqual(part["max_penalty"], 30)
        self.assertEqual(part["saturation_percent"], 99)
        self.assertTrue(part["near_saturation"])
        self.assertEqual(data["score"], 70.3)
        self.assertIn("Penalty saturation   metrics 99.0% (near cap)", self.cli(*args))
        for name in ("duplicates", "cycles", "other"):
            self.assertFalse(data["health"][name]["near_saturation"])
        self.assertEqual(self.data(*args, "--path", "a.ts")["health"], data["health"])

    def test_score_comparison_and_no_false_clean_score_on_error(self):
        for d in ("old", "new"):
            (self.root / d).mkdir()
            (self.root / d / "a.ts").write_text("export function ok(){return 1;}\n")
        (self.root / "old/b.ts").write_text("function stale(){return 1;}\n")
        report = self.data("review", "old", "new")
        self.assertEqual(report["before_score"], self.data("scan", "old")["score"])
        self.assertEqual(report["score"], 100)
        self.assertEqual(report["before_health"]["other"]["count"], 1)
        self.assertTrue(report["before_health"]["other"]["near_saturation"])
        self.assertEqual(report["health"]["other"]["saturation_percent"], 0)
        self.assertIn("Health", self.cli("review", "old", "new"))
        (self.root / "bug.ts").write_text("function bad(){")
        partial = self.data("scan", code=2)
        self.assertIsNone(partial["score"])
        self.assertIsNone(partial["health"])
        self.assertIn("incomplete", partial["score_unavailable_reason"])

    def test_incomplete_scan_keeps_health_keys_and_distinguishes_file_errors(self):
        missing = self.data("scan", "gone.ts", code=2)
        large = self.root / "oversize.ts"
        large.write_bytes(b" " * (4 * 1024 * 1024 + 1))
        partial = self.data("scan", code=2)
        for report in (missing, partial):
            self.assertIsNone(report["score"])
            self.assertIsNone(report["health"])
            self.assertIn("incomplete", report["score_unavailable_reason"])
            self.assertEqual(report["summary"]["warnings"], 1)
        self.assertIn("missing", missing["warnings"][0]["message"])
        self.assertNotIn("4 MiB", missing["warnings"][0]["message"])
        self.assertIn("exceeds", partial["warnings"][0]["message"])
        self.assertIn("4 MiB", partial["warnings"][0]["message"])
        self.assertEqual(partial["summary"]["files"], 1)
        large.unlink()
        complete = self.data("scan")
        self.assertEqual(complete["score"], complete["health"]["score"])
        self.assertNotIn("score_unavailable_reason", complete)

    def test_top_and_details(self):
        self.many()
        for cmd in ("scan", "metrics", "improve"):
            args = (cmd, "--max-complexity", "1", "--no-duplicates")
            out = self.cli(*args)
            self.assertLess(len(out.splitlines()), 23)
            self.assertIn("251", out)
            self.assertIn("simplify-function" if cmd == "improve" else "complexity", out)
            self.assertIn("--explain", out)
            self.assertLess(len(self.cli(*args, "--top", "2")), len(out))
            explained = self.cli(*args, "--explain")
            if cmd == "improve":
                self.assertGreater(len(explained.splitlines()), 250)
            else:
                self.assertLess(len(explained.splitlines()), 200)
                self.assertIn("232 more functions", explained)
                self.assertIn("231 more findings", explained)
                self.assertIn("--top N", explained)
                self.assertIn("--json", explained)
                short = self.cli(*args, "--explain", "--top=1")
                self.assertIn("hardest", short)
                self.assertNotIn("task0", short)
                self.assertIn("250 more findings", short)
                self.assertIn("251 findings", short)
                self.assertEqual(self.data(*args, "--explain", "--top=1"),
                                 self.data(*args, "--explain"))
            self.assertGreater(len(self.cli(*args, "--functions").splitlines()), 250)
            self.assertEqual(len(self.data(*args, "--top=1")["findings"]), 251)
        for cmd in ("scan", "metrics"):
            self.assertIn("hardest", self.cli(cmd, "--max-complexity=1", "--top=1"))

    def test_explain_bounds_profiles_decisions_and_preserves_check_status(self):
        self.many()
        (self.root / "long.js").write_text(
            "export function big(x) {\n" + "if (x) return x;\n" * 500 + "}\n")
        out = self.cli("explain", "--top=2", "--no-duplicates")
        self.assertIn("big", out)
        self.assertIn("498 more", out)
        self.assertNotIn("L500", out)
        self.assertLess(len(out.splitlines()), 45)
        full = self.cli("scan", "--explain", "--functions", "--no-duplicates")
        self.assertIn("L500", full)
        args = ("check", "--max-complexity=1", "--rule=complexity", "--explain", "--top=2")
        self.assertIn("Quality check failed   252 findings", self.cli(*args, code=1))
        self.assertEqual(252, len(self.data(*args, code=1)["findings"]))

    def test_metrics_show_clean_functions_and_bound_warnings(self):
        self.assertIn("simple", self.cli("metrics"))
        self.cli("scan", "--top=0", code=2)
        self.cli("review", "--top=10", code=2)
        for i in range(100):
            (self.root / f"bad{i}.ts").write_text("function bad(){")
        for cmd in ("scan", "metrics", "improve"):
            self.assertLess(len(self.cli(cmd, code=2).splitlines()), 25)
            self.assertEqual(len(self.data(cmd, code=2)["warnings"]), 100)
        for cmd in ("scan", "coupling"):
            out = self.cli(cmd, "--explain", "--top=2", code=2)
            self.assertIn("98 more warnings", out)
            self.assertEqual(out.count("  warning   "), 2)
            self.assertEqual(len(self.data(cmd, "--top=2", code=2)["warnings"]), 100)
        self.assertLess(len(self.cli("coupling", code=2).splitlines()), 20)

    def test_explain_still_identifies_files_without_functions(self):
        for i in range(30):
            (self.root / f"const{i:02}.ts").write_text(f"export const v = {i};\n")
        (self.root / "a.ts").rename(self.root / "z.ts")
        args = ("scan", "--explain", "--top=2")
        out = self.cli(*args)
        self.assertIn("29 more files", out)
        self.assertIn("simple", out)
        self.assertEqual(out.count("No functions recognized"), 1)
        (self.root / "z.ts").unlink()
        out = self.cli(*args)
        self.assertIn("28 more files", out)
        self.assertEqual(out.count("No functions recognized"), 2)
        self.assertEqual(len(self.data(*args)["files"]), 30)
        limited = self.cli("coupling", "--functions", "--top=2")
        self.assertIn("28 more files", limited)
        self.assertNotIn("const02.ts", limited)

    def test_prune_top_limits_each_text_section_only(self):
        (self.root / "prune.ts").write_text("""
function first() {}
function second() {}
function third() {}
function shared() { inner() }
function inner() {}
test("uses helper", () => shared())
function maybe() { indirect() }
function indirect() {}
export const callback = registry["maybe"]
""")
        args = ("prune", "--explain", "--functions", "--fail-on-findings")
        full = self.data(*args, code=1)
        self.assertEqual(len(full["findings"]), 3)
        self.assertEqual(len(full["uncertain"]), 2)
        self.assertEqual(len(full["kept"]), 2)
        self.assertEqual(self.data(*args, "--top", "1", code=1), full)
        short = self.cli(*args, "--top=1", code=1)
        self.assertEqual(short.count("  unreferenced   "), 1)
        self.assertEqual(short.count("  unknown   "), 1)
        self.assertEqual(short.count("  test-only   "), 1)
        self.assertIn("2 more findings", short)
        self.assertIn("3 findings", short)
        self.assertIn("more functions", short)
        self.assertIn("--top N", short)
        self.assertEqual(self.cli("prune", "--top", "2").count("  unreferenced   "), 2)
        self.cli("prune", "--rule", "dead-code", "--top", "10")
        self.cli("prune", "--top", "0", code=2)
        self.cli("prune", "--top=1001", code=2)


if __name__ == "__main__":
    unittest.main()
