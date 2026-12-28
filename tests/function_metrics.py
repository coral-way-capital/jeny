"""Compare a named function with its updated version and likely extractions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()
BODY = """export function calculate(x) {
    if (x) {
        if (x > 3) return 12;
    }
    return 0;
}
"""


class FunctionMetrics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for d in ("before", "after"):
            root = self.root / d
            root.mkdir()
            (root / "a.ts").write_text(BODY)

    def cli(self, *args, code=0):
        p = subprocess.run([APP, *args], cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, code, (args, p.stderr, p.stdout[:500]))
        return p.stdout

    def review(self, *args, code=0):
        return json.loads(self.cli("review", "before", "after", "--json", *args, code=code))

    def test_metrics_follow_extraction_across_files(self):
        (self.root / "after/a.ts").write_text(
            "import { price } from './helper';\nexport function calculate(x) { return price(x); }\n")
        (self.root / "after/helper.ts").write_text(BODY.replace("calculate", "price"))
        flags = ["--function", "a.ts:calculate", "--max-cognitive=1"]
        out = self.review(*flags)
        detail = out["function_metrics"]
        self.assertEqual(detail["before"]["cognitive"], 3)
        self.assertEqual(detail["after"]["cognitive"], 0)
        helper, = detail["helpers"]
        self.assertEqual(helper["symbol"], "price")
        self.assertEqual(helper["location"]["path"], "helper.ts")
        for field in ("cognitive", "complexity", "lines", "depth", "parameters"):
            self.assertEqual(helper[field], detail["before"][field])
        self.assertEqual(helper["violations"], ["cognitive-complexity"])
        self.assertTrue(detail["helper_over_limit"])
        self.assertFalse(detail["after"]["over_limit"])
        self.assertIn("Helper over limit", self.cli("review", "before", "after", *flags))
        self.assertFalse(self.review(*flags[:2])["function_metrics"]["helper_over_limit"])

    def test_no_selector_or_no_change(self):
        self.assertNotIn("function_metrics", self.review())
        row = self.review("--function=./a.ts:calculate")["function_metrics"]
        self.assertEqual(row["before"], row["after"])
        self.assertEqual(row["helpers"], [])

    def test_follow_rename_and_report_removal(self):
        (self.root / "after/a.ts").unlink()
        (self.root / "after/b.ts").write_text(BODY.replace("calculate", "newName"))
        row = self.review("--function=a.ts:calculate")["function_metrics"]
        self.assertEqual(row["after"]["symbol"], "newName")
        (self.root / "after/b.ts").write_text("export const version = 2;\n")
        self.assertIsNone(self.review("--function=a.ts:calculate")["function_metrics"]["after"])

    def test_missing_and_ambiguous_function_are_errors(self):
        self.cli("scan", "--function=a.ts:calculate", code=2)
        self.cli("review", "before", "after", "--function=foo", code=2)
        self.assertTrue(self.review("--function=a.ts:noSuchFunction", code=2)["warnings"])
        for d in ("before", "after"):
            (self.root / d / "a.ts").write_text(
                "class A { work() {return 1;} }\nclass B { work() {return 2;} }\n")
        self.assertTrue(self.review("--function=a.ts:work", code=2)["warnings"])
        detail = self.review("--function=a.ts:B.work")["function_metrics"]
        self.assertEqual(detail["after"]["symbol"], "B.work")

    def test_preserve_old_cycle_across_rename(self):
        for folder, name in (("before", "a"), ("after", "z")):
            path = self.root / folder
            (path / "a.ts").unlink()
            (path / (name + ".ts")).write_text("import './m';\n")
            (path / "m.ts").write_text(f"import './{name}';\n")
        report = self.review("--all-files")
        self.assertFalse(report["findings"])
        for count in ("added_dependencies", "removed_dependencies"):
            self.assertEqual(report["effectiveness"][count], 0)


if __name__ == "__main__":
    unittest.main()
