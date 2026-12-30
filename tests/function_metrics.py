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

    def test_parent_excludes_nested_helpers_and_inline_callbacks_from_its_limit(self):
        page = self.root / "panel.tsx"
        statements = "".join(f"    update({i});\n" for i in range(32))
        source = ("export function Panel() {\n  function render() {\n" + statements
                  + "    return <span />;\n  }\n  return <button onClick={() => {\n"
                  + statements + "  }}>{render()}</button>;\n}\n")
        page.write_text(source)
        args = ("scan", "panel.tsx", "--rule=function-lines")
        report = json.loads(self.cli(*args, "--json"))
        self.assertFalse(report["findings"])
        outer, render, callback = report["files"][0]["functions"]
        self.assertEqual((outer["lines"], render["lines"], callback["lines"]), (4, 35, 34))
        self.assertEqual(outer["end_line"], len(source.splitlines()))
        self.assertEqual(report["summary"]["code_lines"], len(source.splitlines()))
        rows = json.loads(self.cli(*args, "--max-lines=34", "--json"))["findings"]
        self.assertEqual([(r["function"], r["value"]) for r in rows], [("render", 35)])
        page.write_text(source.replace("    return <span />;", statements + "    return <span />;"))
        row, = json.loads(self.cli(*args, "--json"))["findings"]
        self.assertEqual((row["function"], row["value"]), ("render", 67))

    def test_length_names_suite_registration_and_distinguishes_test_bodies(self):
        (self.root / "stock.spec.ts").write_text("""describe.only("stock", () => {
  beforeEach(reset);
  it("counts boxes", { timeout: 20 }, async () => {
    const count = await load();
    expect(count).toBe(3);
  });
  test('empty tray', function () {
    expect(items).toHaveLength(0);
  }, 20);
});
suite('returns', function register() {
  prepare();
});
""")
        args = ("scan", "stock.spec.ts", "--max-lines=2", "--rule=function-lines")
        report = json.loads(self.cli(*args, "--line-ranges", "--json"))
        labels = ['describe.only("stock") [suite registration]', 'it("counts boxes") [test body]',
                  "test('empty tray') [test body]", "suite('returns') [suite registration] register"]
        functions = report["files"][0]["functions"]
        self.assertEqual([f["name"] for f in functions], labels)
        self.assertEqual([f["lines"] for f in functions], [7, 4, 3, 3])
        self.assertEqual([(r["function"], r["value"]) for r in report["findings"]],
                         list(zip(labels, (7, 4, 3, 3))))
        text = self.cli(*args)
        for label in labels:
            self.assertIn(label, text)

    def test_callback_labels_only_apply_to_direct_registration_arguments(self):
        (self.root / "nested.js").write_text("""describe('inventory', () => {
  values.map(() => check());
  it('case', wrap(() => run()));
});
client.describe('other', () => load());
""")
        data = json.loads(self.cli("metrics", "nested.js", "--json"))
        self.assertEqual([f["name"] for f in data["files"][0]["functions"]],
                         ["describe('inventory') [suite registration]"] + ["<anonymous>"] * 3)

    def test_line_ranges_cover_exactly_the_counted_lines(self):
        (self.root / "panel.tsx").write_text("""export function Panel() {
  // no code
  const title = `a

b`;
  function inner() {
    return title;
  }
  return <button onClick={() => {
    notify();
  }}>{inner()}</button>;
}
""")
        args = ("panel.tsx", "--max-lines=5", "--rule=function-lines")
        plain = json.loads(self.cli("metrics", *args, "--json"))
        self.assertNotIn("line_ranges", plain["files"][0]["functions"][0])
        self.assertNotIn("line_ranges", plain["findings"][0])
        for cmd, code in (("metrics", 0), ("scan", 0), ("check", 1)):
            report = json.loads(self.cli(cmd, *args, "--line-ranges", "--json", code=code))
            self.assertEqual(report["summary"], plain["summary"])
            functions = report["files"][0]["functions"]
            expected = [[(1, 1), (3, 5), (9, 9), (11, 12)], [(6, 8)], [(9, 11)]]
            self.assertEqual(len(functions), len(expected))
            for f, spans in zip(functions, expected):
                self.assertEqual([(r["line"], r["end_line"]) for r in f["line_ranges"]], spans)
                self.assertEqual(sum(last - first + 1 for first, last in spans), f["lines"])
            row, = report["findings"]
            self.assertEqual(row["line_ranges"], functions[0]["line_ranges"])
        for cmd in ("scan", "metrics"):
            text = self.cli(cmd, "panel.tsx", "--max-lines=5", "--line-ranges")
            self.assertIn("Counted lines   1, 3-5, 9, 11-12", text)
        self.assertIn("Counted lines   9-11", self.cli("metrics", "panel.tsx", "--functions", "--line-ranges"))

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
        text = self.cli("review", "before", "after", *flags)
        self.assertIn("Helper over limit", text)
        self.assertIn("Next, simplify price at helper.ts:1-6 (cognitive-complexity)", text)
        self.assertFalse(self.review(*flags[:2])["function_metrics"]["helper_over_limit"])
        self.assertNotIn("Next, ", self.cli("review", "before", "after", *flags[:2]))

    def test_follow_up_names_each_helper_still_over_the_line_limit(self):
        (self.root / "after/a.ts").write_text(
            "export function calculate(x) { return price(x) + fee(x) + tax(x); }\n" +
            BODY.replace("calculate", "price") +
            "function fee(x){return x/10;}\n" +
            BODY.replace("calculate", "tax"))
        args = ("--function=a.ts:calculate", "--max-lines=4")
        report = self.review(*args)["function_metrics"]
        self.assertTrue(report["helper_over_limit"])
        self.assertFalse(report["after"]["over_limit"])
        text = self.cli("review", "before", "after", *args)
        self.assertIn("Next, shorten price at a.ts:2-7 from 6 lines to at most 4.", text)
        self.assertIn("Next, shorten tax at a.ts:9-14 from 6 lines to at most 4.", text)
        self.assertNotIn("Next, shorten fee", text)

    def test_nested_helper_takes_precedence_over_same_name_elsewhere(self):
        (self.root / "after/a.ts").write_text(
            "export function calculate(x) {\n" +
            BODY.replace("export function calculate", "function price") +
            "return price(x);\n}\n")
        (self.root / "after/b.ts").write_text("export function price(y){return y;}\n")
        row = self.review("--function=a.ts:calculate", "--max-cognitive=1")["function_metrics"]
        self.assertEqual([h["symbol"] for h in row["helpers"]], ["calculate.price"])
        self.assertTrue(row["helper_over_limit"])

    def test_git_selection_and_multiple_helpers(self):
        tree = self.root / "before"
        env = dict(PATH=os.environ["PATH"], HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1")
        for args in (["init", "-qb", "main"], ["add", "a.ts"],
                     ["-c", "user.name=Tests", "-c", "user.email=test@example.org",
                      "commit", "-qm", "baseline"]):
            subprocess.run(["git", *args], cwd=tree, env=env, check=True, timeout=10)
        (tree / "a.ts").write_text(
            "export function calculate(x) { return price(x) + fee(x); }\n" +
            BODY.replace("calculate", "price") +
            "function fee(x){return x/10;}\n")
        p = subprocess.run([APP, "review", "--since", "main", "--function", "a.ts:calculate",
                            "--max-cognitive", "1", "--json"], env=env,
                           cwd=tree, capture_output=True, check=True, timeout=15)
        report = json.loads(p.stdout)
        row = report["function_metrics"]
        self.assertEqual([h["symbol"] for h in row["helpers"]], ["price", "fee"])
        self.assertEqual([h["over_limit"] for h in row["helpers"]], [True, False])
        self.assertEqual(report["git"]["comparison"], "merge base")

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
