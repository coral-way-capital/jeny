"""Output filters, rule-scoped exceptions and their interaction with reporting."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class Filters(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = "import { old } from 'lib';\nfunction stale(){return 1;}\n"
        for path in ("ui/a.ts", "ui2/b.ts", "qa/c.js"):
            self.write(path, self.a)

    def write(self, path, source):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(source)

    def config(self, entries):
        self.write("jeny.json", json.dumps({"allowlist": entries}))

    def run_cli(self, *args, code=0):
        p = subprocess.run([APP, *args], cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, code, (args, p.stderr, p.stdout[:400]))
        return p.stdout

    def data(self, *args, code=0):
        return json.loads(self.run_cli(*args, "--json", code=code))

    def test_combination_and_repeatable_filters(self):
        args = ["--path", "ui/", "--path=qa/**/*.js", "--rule=dead-code", "--rule", "unused-import"]
        out = self.data("scan", *args)
        self.assertEqual([r["path"] for r in out["files"]], ["qa/c.js", "ui/a.ts"])
        self.assertEqual(out["summary"]["unused_imports"], 2)
        self.assertEqual(out["summary"]["dead_functions"], 2)
        self.assertEqual(len(out["findings"]), 4)
        self.assertNotIn("ui2/", self.run_cli("scan", *args))
        self.assertEqual(self.data("metrics", "--path", "*.ts")["summary"]["files"], 2)
        self.run_cli("check", "--rule", "silent-failure")
        self.run_cli("check", "--rule", "unused-import", code=1)
        self.run_cli("scan", "--rule", "--json", code=2)
        for s in ("../escape", "", "/etc", "!not", "a//b"):
            self.run_cli("scan", "--path", s, code=2)

    def test_improve_reindexes_sources_and_preserves_evidence(self):
        out = self.data("improve", str(ROOT / "demo"), "--rule", "reuse-import")
        self.assertEqual(len(out["findings"]), 1)
        row = out["findings"][0]
        self.assertEqual(row["rule"], "reuse-import")
        self.assertEqual([out["source_findings"][i]["rule"] for i in row["addresses"]],
                         ["unused-import", "renamed-duplicate"])
        self.assertEqual(len(out["source_findings"]), 2)
        self.assertNotIn("delivery.rs", self.run_cli("improve", str(ROOT / "demo"), "--rule", "reuse-import"))
        self.assertFalse(self.data("improve", str(ROOT / "demo"), "--path", "other")["findings"])

    def test_subdirectory_filters_accept_both_roots(self):
        self.write("src/parsers/a.ts", "export function parse(x){if (x) return 1; return 0;}")
        self.write("src/other/b.ts", "export function other(x){if (x) return 2; return 0;}")
        for cmd in ("improve", "scan", "metrics"):
            args = [cmd, "./src/", "--max-complexity=1"]
            local = self.data(*args, "--path", "parsers/**")
            self.assertEqual(local["scope"], {"in_scope": 1, "scanned_files": 2})
            self.assertEqual(len(local["findings"]), 1)
            for pattern in ("src/parsers/**", "src/parsers", "./src/parsers/a.ts", "s*/parsers/*.ts"):
                with self.subTest(cmd=cmd, pattern=pattern):
                    self.assertEqual(self.data(*args, "--path", pattern), local)
        self.assertIn("1 in scope", self.run_cli("improve", "src", "--path", "src/parsers/**",
                                                  "--rule", "simplify-function", "--max-complexity=1"))
        self.assertEqual([m["path"] for m in self.data("coupling", self.root / "src",
                                                      "--path", "src/parsers")["modules"]], ["parsers/a.ts"])
        self.assertEqual(self.data("scan", "src/parsers/a.ts", "--path", "src/parsers/a.ts")
                         ["summary"]["files"], 1)

    def test_repo_relative_filter_from_nested_working_directory_without_git_on_path(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write("pkg/src/parsers/a.ts", self.a)
        args = [APP, "prune", "src", "--path", "pkg/src/parsers/**", "--json"]
        result = subprocess.run(args, cwd=self.root / "pkg", env={"PATH": ""}, capture_output=True, check=True)
        self.assertEqual(len(json.loads(result.stdout)["findings"]), 2)

    def test_scan_display_paths_include_the_selected_directory_once(self):
        self.write("src/lib/read.ts", "export function read() { try { load() } catch { return null } }")
        for cmd, code in (("scan", 0), ("check", 1), ("metrics", 0)):
            args = (cmd, "./src/", "--path", "src/lib/**", "--rule", "silent-failure")
            data = self.data(*args, code=code)
            self.assertEqual(data["files"][0]["path"], "src/lib/read.ts")
            self.assertEqual(data["findings"][0]["location"]["path"], "src/lib/read.ts")
            self.assertIn("src/lib/read.ts:1", self.run_cli(*args, "--explain", code=code))
        report = self.data("scan", ROOT / "demo", "--path", "cart.ts", "--rule", "renamed-duplicate")
        copy, = report["findings"]
        for key in ("location", "original"):
            self.assertTrue(Path(copy[key]["path"]).is_file())
        deep = "long" * 32 + "/worker.ts"
        self.write("src/" + deep, self.a)
        self.assertIn("src/" + deep + ":2", self.run_cli("scan", "src", "--rule", "dead-code"))
        self.write("src/lib/bad.ts", "function broken( {")
        broken = self.data("scan", "src", code=2)
        self.assertEqual(broken["warnings"][0]["path"], "src/lib/bad.ts")

    def test_scan_lists_only_selected_suppressed_findings(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.assertEqual(self.data("scan")["suppressed_findings"], [])
        self.write("src/input.ts", """// jeny-ignore-next-line silent-failure -- optional cache
export function read() { try { load() } catch { return null; } }
function stale() {}
""")
        self.config([{"rule": "dead-code", "path": "src/**", "reason": "entry point"}])
        out = self.data("scan", "src", "--fail-on-findings")
        self.assertEqual(out["summary"]["suppressed"], 2)
        self.assertEqual(out["findings"], [])
        rows = {r["rule"]: r for r in out["suppressed_findings"]}
        self.assertEqual(set(rows), {"dead-code", "silent-failure"})
        for rule, line, source, reason in (("dead-code", 3, "inherited-allowlist", "entry point"),
                                           ("silent-failure", 2, "jeny-ignore-next-line", "optional cache")):
            row = rows[rule]
            self.assertEqual((row["location"]["path"], row["location"]["line"]), ("src/input.ts", line))
            self.assertEqual(row["suppression"]["source"], source)
            self.assertEqual(row["suppression"]["reason"], reason)
            self.assertEqual(row["suppression"]["location"], row["location"])
        selected = self.data("scan", "--path=src", "--rule=dead-code")
        row, = selected["suppressed_findings"]
        self.assertEqual(row["suppression"]["source"], "allowlist")
        self.assertEqual(selected["summary"]["suppressed"], 1)
        self.assertEqual(self.data("scan", "--path=ui")["suppressed_findings"], [])

    def test_scan_counts_suppressions_on_the_verdict_line(self):
        self.config([{"rule": "dead-code", "path": "ui/**"}])
        for cmd, code in (("scan", 0), ("check", 1)):
            text = self.run_cli(cmd, code=code)
            self.assertIn("5 findings   1 suppressed   0 duplicate blocks", text)
            self.assertEqual(text.count("suppressed"), 1)
        shown = self.run_cli("check", "--path", "ui", "--rule", "dead-code")
        self.assertIn("Quality check passed   0 findings   1 suppressed", shown)

    def test_subdirectory_inherits_root_allowlist_with_each_pattern_at_its_origin(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write("src/lib/read.ts", self.a)
        self.write("src/rest/write.ts", self.a)
        self.write("jeny.json", json.dumps({
            "ignore": ["src/rest"],
            "allowlist": [{"rule": "dead-code", "symbol": "stale", "path": "src/lib/**"},
                          {"rule": "unused-import", "path": "lib/**"}],
        }))
        self.write(".jeny.json", '{"allowlist":[{"rule":"unused-import","path":"src/rest"}]}')
        self.write("src/jeny.json", '{"allowlist":[{"rule":"dead-code","path":"rest/**"}]}')
        for path in ("./src/", self.root / "src"):
            data = self.data("scan", path)
            self.assertEqual(data["summary"]["files"], 2)
            self.assertEqual(data["summary"]["suppressed"], 3)
            self.assertEqual(data["health"]["other"]["count"], 1)
            row, = data["findings"]
            self.assertEqual((row["rule"], row["location"]["path"]),
                             ("unused-import", str(Path(path) / "lib/read.ts")))
            self.assertEqual(self.data("next", path)["available"], 1)
        self.assertEqual(self.data("scan", "src/lib/read.ts")["summary"]["suppressed"], 0)
        self.assertEqual(self.data("check", "src", "--rule", "dead-code")["summary"]["suppressed"], 2)

    def test_worktree_allowlist_without_git_and_nested_checkout_boundary(self):
        self.write(".git", "gitdir: worktrees/fixture\n")
        self.write("pkg/src/lib/read.ts", "export function read() { try { load() } catch { return [] } }")
        self.config([{"rule": "silent-failure", "path": "pkg/src/**"}])
        args = [APP, "scan", "src", "--json"]
        def run():
            out = subprocess.run(args, cwd=self.root / "pkg", env={"PATH": ""}, capture_output=True, check=True)
            return json.loads(out.stdout)["summary"]
        self.assertEqual(run()["suppressed"], 1)
        (self.root / "pkg/.git").mkdir()
        self.assertEqual(run()["findings"], 1)

    def test_invalid_inherited_policy_is_reported_before_scanning(self):
        (self.root / ".git").mkdir()
        self.write("jeny.json", '{"allowlist":[{"rule":"dead-code","path":"../bad"}]}')
        report = self.data("scan", "ui", code=2)
        self.assertEqual(report["summary"]["files"], 0)
        self.assertIn("Invalid Jeny configuration", report["warnings"][0]["message"])

    def test_prune_coupling_and_review(self):
        data = self.data("prune", "--path", "qa", "--rule", "unused-import")
        self.assertEqual([(r["location"]["path"], r["rule"]) for r in data["findings"]],
                         [("qa/c.js", "unused-import")])
        data = self.data("coupling", str(ROOT / "showcase"), "--path", "src/ui", "--rule", "dependency-cycle")
        self.assertEqual(len(data["modules"]), 1)
        self.assertEqual(data["cycle_summary"]["cycles"], 1)
        boundaries = self.data("coupling", str(ROOT / "showcase"), "--rule", "boundary-violation")
        self.assertEqual(boundaries["cycle_summary"]["cycles"], 0)
        self.assertEqual(len(data["findings"]), 1)
        data = self.data("review", str(ROOT / "demo"), str(ROOT / "demo-after"),
                         "--rule", "boundary-change", "--path", "delivery.rs")
        self.assertEqual([x["rule"] for x in data["findings"]], ["boundary-change"])
        self.run_cli("review", str(ROOT / "demo"), str(ROOT / "demo-after"),
                     "--path", "absent", "--fail-on-findings")

    def test_rule_and_symbol_scope(self):
        self.config([{"rule": "dead-code", "path": "ui/**", "symbol": "stale"},
                     {"rule": "unused-import", "path": "qa", "symbol": "different"}])
        d = self.data("scan")
        self.assertEqual(d["summary"]["suppressed"], 1)
        self.assertEqual(d["summary"]["dead_functions"], 2)
        self.assertEqual(d["summary"]["unused_imports"], 3)
        self.assertIn("1 suppressed", self.run_cli("scan"))
        self.assertEqual(self.data("prune")["summary"]["suppressed"], 1)
        self.config([{"rule": "dead-code", "symbol": "stale"}])
        self.assertEqual(self.data("scan")["summary"]["dead_functions"], 0)

    def test_next_line_only_and_not_a_string(self):
        self.write("fallback.ts", """export function safe() {
  // jeny-ignore-next-line silent-failure -- missing data
  try { load() } catch { return null; }
  const s = "// jeny-ignore-next-line silent-failure";
  try { load() } catch { return null; }
  // jeny-ignore-next-line silent-failure

  try { load() } catch { return null; }
}
""")
        data = self.data("scan", "--path", "fallback.ts")
        self.assertEqual(data["summary"]["suppressed"], 1)
        self.assertEqual([r["location"]["line"] for r in data["findings"]], [5, 8])
        self.write("unused.rs", "// jeny-ignore-next-line dead-code\nfn hidden() {}\n")
        self.assertFalse(self.data("scan", "--path", "unused.rs")["findings"])
        self.write("a.ts", "export function foo() { return 0; }\n")
        self.write("b.ts", "// jeny-ignore-next-line silent-failure\nexport function foo() { try{}catch{} }\n")
        before = self.data("review", "a.ts", "b.ts")
        self.assertEqual([r["rule"] for r in before["findings"]], ["new-suppression"])

    def test_scoped_exceptions_remain_reviewable_with_or_without_reasons(self):
        self.write("old.ts", "export function check() { return true; }")
        reason = "a missing resource means closed"
        self.write("new.ts", f"""export function check() {{
  // jeny-ignore-next-line silent-failure -- {reason}
  try {{ load() }} catch {{ return false }}
  // jeny-ignore-next-line silent-failure
  try {{ other() }} catch {{ return null }}
  // eslint-disable-next-line
  return true
}}""")
        args = ("review", "old.ts", "new.ts", "--rule", "new-suppression", "--fail-on-findings")
        rows = self.data(*args, code=1)["findings"]
        self.assertEqual([r["location"]["line"] for r in rows], [2, 4, 6])
        self.assertIn("documented", rows[0]["reason"])
        self.assertIn("rule-scoped", rows[0]["reason"])
        self.assertIn("without a reason", rows[1]["reason"])
        self.assertNotIn("rule-scoped", rows[2]["reason"])
        self.assertNotIn(reason, json.dumps(rows))
        self.assertIn("documented", self.run_cli(*args, code=1))
        self.write("old.ts", (self.root / "new.ts").read_text().replace(" -- " + reason, ""))
        self.assertEqual(self.data(*args)["findings"], [])

    def test_duplicate_exception_keeps_metric_reports_and_pair_indices(self):
        for name in ("a", "b", "c"):
            self.write("stories/" + name + ".ts", "export function long(x){ if (x) return x * 3; return 0; }")
        self.config([{"rule": "duplicate", "path": "**/b.ts"}])
        args = ["--min-lines=1", "--min-tokens=10", "--max-complexity=1", "--path", "stories/"]
        data = self.data("scan", *args)
        self.assertEqual(data["summary"]["duplicated_blocks"], 1)
        suppressed, = data["suppressed_findings"]
        self.assertEqual(suppressed["suppression"]["location"]["path"], "stories/b.ts")
        self.assertEqual(suppressed["suppression"]["reason"], "")
        self.assertEqual(len([r for r in data["findings"] if r["rule"] == "complexity"]), 3)
        suggestions = self.data("improve", *args)
        self.assertTrue(all(i < len(suggestions["source_findings"])
                            for r in suggestions["findings"] for i in r["addresses"]))

    def test_exceptions_match_the_handler_by_name(self):
        self.write("handlers.ts", "export function parse() { try {} catch { return null; } }\n"
                                  "export function load() { try {} catch { return null; } }")
        self.config([{"rule": "silent-failure", "symbol": "parse", "path": "handlers.ts"}])
        out = self.data("scan", "--rule", "silent-failure")
        self.assertEqual([f["function"] for f in out["findings"]], ["load"])
        self.assertEqual(out["summary"]["suppressed"], 1)
        tasks = self.data("next", "--limit", "20")
        self.assertEqual([t["location"]["line"] for t in tasks["tasks"]
                          if t["rule"] == "silent-failure"], [2])

    def test_explicit_review_lists_new_exceptions_without_source_changes(self):
        for side in ("left", "right"):
            self.write(side + "/a.ts", self.a)
        self.write("right/jeny.json", json.dumps({
            "allowlist": [{"path": "a.ts", "rule": "dead-code", "symbol": "stale", "reason": "ok\nnext"}],
        }))
        args = ("review", "left", "right", "--rule", "new-suppression")
        row, = self.data(*args, "--fail-on-new-exceptions", code=1)["new_exceptions"]
        self.assertEqual((row["symbol"], row["reason"]), ("stale", "ok\nnext"))
        self.assertIn(r'"ok\nnext"', self.run_cli(*args))
        self.run_cli("scan", "--fail-on-new-exceptions", code=2)

    def test_invalid_allowlist_is_a_configuration_error(self):
        for row in ({}, {"path":"ui"}, {"rule":"dead-code"}, {"rule":"*", "path":"ui"},
                    {"rule":"dead-code", "path":"../escape"}, {"rule":"unused-import","path":"qa","file":"x"}):
            self.config([row])
            self.assertTrue(self.data("scan", code=2)["warnings"])


if __name__ == "__main__":
    unittest.main()
