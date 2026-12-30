#!/usr/bin/env python3
"""Exercise Jeny against local, disposable Git repositories. No model needed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
JENY = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class GitReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jeny git ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / "code café"
        self.repo.mkdir()
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        }
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "jeny@localhost")
        self.git("config", "user.name", "Jeny Tests")

    def git(self, *args, expected=0):
        result = subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                                capture_output=True, timeout=12)
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout.decode().rstrip("\n")

    def write(self, name, code):
        f = self.repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(code)
        return f

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--allow-empty", "-qm", "sample")
        return self.git("rev-parse", "HEAD")

    def review(self, *options, code=0, cwd=None):
        result = subprocess.run([JENY, "review", *options, "--json"], cwd=cwd or self.repo,
                                env=self.env, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, (options, result.stderr, result.stdout[:500]))
        self.assertFalse(result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["command"], "review")
        self.assertEqual(data["summary"]["warnings"], len(data["warnings"]))
        self.assertEqual(data["summary"]["findings"], len(data["findings"]))
        if code == 2:
            self.assertTrue(data["warnings"])
            self.assertEqual(data["findings"], [])
        else:
            self.assertFalse(data["warnings"])
            self.assertEqual(data["git"]["repository"], str(self.repo.resolve()))
        return data

    @staticmethod
    def changes(data):
        return {entry["path"]: entry["status"] for entry in data["git"]["changes"]}

    def test_fail_on_findings_uses_selected_results_and_preserves_errors(self):
        path = self.write("fee.ts", "export function fee(n) { return n > 25; }")
        self.commit()
        args = ("--since", "main", "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        path.write_text("export function fee(n) { return n >= 25; }")
        default = self.review("--since", "main")
        self.assertEqual([r["rule"] for r in default["findings"]], ["boundary-change"])
        self.assertEqual(self.review(*args, code=1), default)
        self.assertFalse(self.review(*args, "--rule", "threshold-change")["findings"])
        self.assertFalse(self.review(*args, "--path", "other.ts")["findings"])
        self.review("--since", "missing-ref", "--fail-on-findings", code=2)

    def test_health_uses_each_snapshots_allowlist(self):
        self.write("read.ts", "export function read() { try { load() } catch { return null } }")
        self.commit()
        scan = json.loads(subprocess.check_output([JENY, "scan", "--json"], cwd=self.repo, env=self.env))
        self.assertEqual(scan["health"]["other"]["count"], 1)
        entry = {"rule": "silent-failure", "path": "read.ts", "symbol": "read"}
        policy = self.write("jeny.json", json.dumps({"allowlist": [entry]}))
        for flags in ((), ("--since", "main"), ("--staged",), ("--last",)):
            if flags == ("--staged",):
                self.git("add", "jeny.json")
            if flags == ("--last",):
                self.commit()
                policy.write_text("{}")
            report = self.review(*flags)
            self.assertEqual(report["before_health"], scan["health"], flags)
            self.assertEqual(report["before_score"], scan["score"])
            self.assertEqual(report["score"], 100)
            self.assertEqual(self.changes(report), {})
        restored = self.review()
        self.assertEqual(restored["before_score"], 100)
        self.assertEqual(restored["health"], scan["health"])

    def test_new_allowlist_exceptions_are_separate_from_findings(self):
        self.write("src/read.ts", "export function read() { try { load() } catch { return null } }")
        original = {"rule": "unused-import", "path": "src/read.ts"}
        policy = self.write("jeny.json", json.dumps({"allowlist": [original]}))
        self.commit()
        added = [
            {"rule": "silent-failure", "path": "src/read.ts", "symbol": "read", "reason": "Cache miss"},
            {"rule": "dead-code", "symbol": "reserved"},
            {"rule": "complexity", "path": "src/**"},
        ]
        policy.write_text(json.dumps({"allowlist": [added[0], dict(original, reason="edited")]}))
        self.write(".jeny.json", json.dumps({"allowlist": added[1:]}))
        gate = "--fail-on-new-exceptions"
        default = self.review("--fail-on-findings")
        self.assertFalse(default["findings"])
        self.assertEqual(default["summary"]["findings"], 0)
        self.assertEqual(default["new_exceptions"],
                         [{"path": "", "symbol": "", "reason": "", **entry} for entry in added])
        self.assertEqual(self.review(gate, code=1), default)
        self.assertNotIn("new_exceptions", self.review("--staged", gate))
        self.git("add", "jeny.json")
        staged = self.review("--staged", gate, code=1)
        self.assertEqual(staged["new_exceptions"], [added[0]])
        self.assertNotIn("new_exceptions", self.review("--path", "other.ts", gate))
        self.assertNotIn("new_exceptions", self.review("--rule", "boundary-change", gate))
        self.assertEqual(self.review("--rule", "silent-failure", gate, code=1)["new_exceptions"], [added[0]])
        self.assertEqual(len(self.review("--path", "src/read.ts", gate, code=1)["new_exceptions"]), 3)
        text = subprocess.check_output([JENY, "review"], cwd=self.repo, env=self.env, text=True)
        for phrase in ("New allowlist exceptions", "silent-failure", "src/read.ts", "read", "Cache miss"):
            self.assertIn(phrase, text)
        self.commit()
        self.assertEqual(self.review("--last", gate, code=1)["new_exceptions"], default["new_exceptions"])
        policy.write_text(json.dumps({"allowlist": [original, dict(added[0], path="./src/read.ts")]}))
        self.assertNotIn("new_exceptions", self.review(gate))
        policy.write_text("{")
        self.review(gate, code=2)

    def test_unmatched_gate_only_checks_selected_changed_files(self):
        self.write("stable.ts", "function f() {} function f() {}")
        self.write("main.ts", "export function run() { return 1; }")
        self.commit()
        gate = "--fail-on-unmatched"
        stable = self.review("--all-files", gate)
        self.assertFalse(stable["unmatched"][0]["changed_file"])
        self.write("main.ts", "export function run() { return helper(); }\nfunction helper() { return 1; }")
        args = ("--since", "main")
        default = self.review(*args)
        self.assertEqual(default["summary"]["unmatched"], 1)
        self.assertEqual(default["unmatched"][0]["symbol"], "helper")
        self.assertEqual(self.review(*args, "--fail-on-findings"), default)
        for flags in ((gate,), (gate, "--fail-on-findings")):
            self.assertEqual(self.review(*args, *flags, code=1), default)
        self.assertEqual(self.review(gate, "--path", "stable.ts")["summary"]["unmatched"], 0)
        self.assertEqual(self.review(gate, "--rule", "boundary-change")["summary"]["unmatched"], 0)
        self.review("--since", "missing-ref", gate, "--fail-on-findings", code=2)

    def test_unchanged_anonymous_callbacks_do_not_fail_review(self):
        body = """export function run(rows) {
  rows.map(x => x.a);
  rows.map(x => x.b);
  rows.map(x => x.a);
  rows.filter(x => x.count > 0);
  return 1;
}"""
        path = self.write("rows.ts", body)
        self.commit()
        changed = body.replace("return 1", "return 2").replace("x =>", "x /* item */ =>")
        path.write_text(changed)
        self.assertEqual(self.review("--fail-on-unmatched")["summary"]["unmatched"], 0)
        for edit in (changed.replace("x.a", "x.b", 1), changed.replace("> 0", ">= 0")):
            path.write_text(edit)
            row, = self.review("--fail-on-unmatched", code=1)["unmatched"]
            self.assertEqual(row["symbol"], "run.<anonymous>")
            self.assertIn("4 before, 4 after", row["reason"])

    def test_named_callback_properties_match_within_their_own_group(self):
        first = "submit({try: async () => load(1), catch: e => recover(e)});"
        second = "submit({try: async () => load(2), catch: e => recover(e)});"
        body = "export function run() {\n%s\n%s\nreturn %d;\n}"
        path = self.write("callbacks.ts", body % (first, second, 1))
        self.commit()
        gate = "--fail-on-unmatched"
        path.write_text(body % (second, first.replace("async", "async /* same */"), 2))
        self.assertEqual(self.review(gate)["summary"]["unmatched"], 0)
        for changed, names in [(first.replace("load(1)", "load(2)"), ["run.try"]),
                               (first.replace("e =>", "x =>"), ["run.catch"]),
                               (first.replace("async ", ""), ["run.try"]),
                               ("", ["run.try", "run.catch"])]:
            path.write_text(body % (changed, second, 2))
            rows = self.review(gate, code=1)["unmatched"]
            self.assertCountEqual([row["symbol"] for row in rows], names)
            self.assertTrue(all("Ambiguous name" in row["reason"] for row in rows))

    def test_repeated_object_methods_are_callbacks_but_declarations_remain_ambiguous(self):
        callback = "submit({ done() { save(1); }, async fail(e) { await recover(e); } });\n"
        original = "export function run() {\n" + callback * 2 + "return 0;\n}"
        path = self.write("callbacks.ts", original)
        other = self.write("ordinary.js", "function same() {}\n" * 2 + "export const tag = 0;\n")
        self.commit()
        gate = "--fail-on-unmatched"
        path.write_text(original.replace("return 0", "return 1"))
        self.assertEqual(self.review(gate)["summary"]["unmatched"], 0)
        path.write_text(original.replace("save(1)", "save(2)", 1))
        other.write_text(other.read_text().replace("tag = 0", "tag = 1"))
        rows = self.review(gate, code=1)["unmatched"]
        self.assertCountEqual([row["symbol"] for row in rows], ["run.done", "same"])

    def test_initial_commit_and_clean_tree(self):
        self.assertFalse(self.changes(self.review("--fail-on-findings")))
        self.review("--last", code=2)
        self.write("main.ts", "export const flag = 1;\n")
        self.assertEqual(self.changes(self.review()), {"main.ts": "added"})
        self.assertEqual(self.changes(self.review("--staged")), {})
        self.git("add", "--all")
        self.assertEqual(self.changes(self.review("--staged")), {"main.ts": "added"})
        head = self.commit()
        first = self.review("--last")
        self.assertEqual(first["git"]["base"], "empty tree")
        self.assertEqual(first["git"]["target_commit"], head)
        self.assertEqual(self.changes(first), {"main.ts": "added"})
        clean = self.review("--ai", "--fail-on-findings")
        self.assertFalse(self.changes(clean))
        self.assertNotIn("git", json.loads(subprocess.check_output(
            [JENY, "review", ".", ".", "--json"], cwd=self.repo, env=self.env)))
        self.assertEqual(clean["ai"]["status"], "skipped")

    def test_index_and_worktree_are_independent(self):
        def edit(op):
            return self.write("nested dir/fee.js", f"export function fee(x) {{ return x {op} 25; }}\n")
        path = edit(">")
        base = self.commit()
        edit(">=")
        self.git("add", "--all")
        edit("<=")
        self.write("new.ts", "export const newItem = true;\n")
        index = self.review("--staged", "--fail-on-findings", "--ai-preview", code=1, cwd=path.parent)
        self.assertEqual(index["git"]["base_commit"], base)
        self.assertEqual(self.changes(index), {"nested dir/fee.js": "modified"})
        self.assertEqual(index["findings"][0]["after"], "x >= 25")
        self.assertNotIn("x <= 25", str(index["ai"]))
        local = self.review("--fail-on-findings", "--ai-preview", code=1)
        self.assertEqual(self.changes(local), {"nested dir/fee.js": "modified", "new.ts": "added"})
        self.assertEqual(local["findings"][0]["after"], "x <= 25")
        self.assertNotIn("x >= 25", str(local["ai"]))
        edit(">")
        self.assertNotIn("nested dir/fee.js", self.changes(self.review()))
        self.assertEqual(self.review("--staged", "--ai-preview"), index)
        path.write_text("function unparseable(")
        self.assertEqual(self.review("--staged", "--ai-preview"), index)
        self.assertEqual(self.review("--ai", code=2)["ai"]["status"], "skipped")

    def test_last_and_since(self):
        self.write("a.blood", "namespace a\npub fn result() -> u64 { 0 }\n")
        main = self.commit()
        self.git("switch", "-qc", "feature")
        self.write("feature.js", "export const first = true;\n")
        feature = self.commit()
        self.write("staged.rs", "pub fn score() -> u32 { 3 }\n")
        self.git("add", "--all")
        self.write("working.ts", "export const title = 'hello';\n")
        last = self.review("--last", "--functions")
        self.assertEqual(last["git"]["base_commit"], main)
        self.assertEqual(last["git"]["target_commit"], feature)
        self.assertEqual(self.changes(last), {"feature.js": "added"})
        self.assertEqual(len(last["files"]), 2)
        self.assertEqual(set(self.changes(self.review("--since", "main"))),
                         {"feature.js", "staged.rs", "working.ts"})
        self.assertEqual(self.changes(self.review("--since=HEAD~1")),
                         self.changes(self.review("--since", main)))
        self.assertEqual(set(self.changes(self.review())), {"staged.rs", "working.ts"})
        self.assertEqual(self.changes(self.review("--staged")), {"staged.rs": "added"})
        self.review("--since", "missing-branch", code=2)
        self.review("--since", "HEAD:feature.js", code=2)
        self.review("--since", "not-real;touch", code=2)

    def test_ai_uses_index_blobs_for_both_change_and_unchanged_helper(self):
        shutil.copytree(ROOT / "demo", self.repo, dirs_exist_ok=True)
        self.commit()
        shutil.copyfile(ROOT / "demo-ai/cart.ts", self.repo / "cart.ts")
        self.git("add", "cart.ts")
        self.write("cart.ts", "export const private_cart = 123;\n")
        self.write("receipt.js", "export const private_receipt = 456;\n")
        data = self.review("--staged", "--ai-preview", "--intent", "Preserve discounts")
        items = data["ai"]["preview"]["evidence"]
        self.assertEqual([x["side"] for x in items], ["before", "after", "context"])
        self.assertIn("return oldTotal(prices, 0);", items[1]["code"])
        self.assertIn("export function receiptTotal", items[2]["code"])
        self.assertNotIn("private_", json.dumps(data))
        self.git("commit", "-qm", "staged changes only")
        self.assertEqual(self.review("--last", "--ai-preview", "--intent", "Preserve discounts")["ai"],
                         data["ai"])

    def test_ai_keeps_named_changes_and_helpers_in_a_busy_index(self):
        shutil.copytree(ROOT / "demo", self.repo, dirs_exist_ok=True)
        for i in range(9):
            self.write(f"app_{i}.ts", f"// before\nexport const item{i} = 1;\n")
        self.commit()
        shutil.copyfile(ROOT / "demo-ai/cart.ts", self.repo / "cart.ts")
        for value in (1, 2):
            for i in range(9):
                self.write(f"app_{i}.ts", f"// after\nexport const item{i} = {value};\n")
            self.git("add", "--all")
            for goal in ("Preserve cart discounts", "Check cartTotal"):
                data = self.review("--staged", "--ai-preview", "--intent", goal)
                self.assertEqual(len(self.changes(data)), 10)
                items = data["ai"]["preview"]["evidence"]
                self.assertLessEqual(len(items), 6)
                self.assertTrue(data["ai"]["limited"])
                self.assertEqual([(s["path"], s["side"]) for s in items[:3]],
                                 [("cart.ts", "before"), ("cart.ts", "after"), ("receipt.js", "context")])
            if value == 1:
                data = self.review("--staged", "--ai-preview")
                self.assertEqual(data["ai"]["preview"]["evidence"][1]["path"], "cart.ts")

    def test_renames_deletions_and_unusual_names(self):
        old = self.write("old.ts", "export function total(n) { return n; }\n")
        self.commit()
        new_name = "-prices\n name\t☃.ts"
        old.rename(self.repo / new_name)
        expected = {"old.ts": "deleted", new_name: "added"}
        self.assertEqual(self.changes(self.review()), expected)
        self.git("add", "--all")
        staged = self.review("--staged", "--ai-preview")
        self.assertEqual(self.changes(staged), expected)
        self.assertEqual(staged["summary"]["unmatched"], 0)
        self.commit()
        self.assertEqual(self.changes(self.review("--last")), expected)
        (self.repo / new_name).unlink()
        removed = self.review("--ai-preview")
        self.assertEqual(self.changes(removed), {new_name: "deleted"})
        self.assertEqual(removed["summary"]["files"], 0)
        self.assertEqual(removed["ai"]["preview"]["evidence"][0]["side"], "before")
        self.git("add", "--all")
        self.assertEqual(self.review("--staged", "--ai-preview")["ai"], removed["ai"])

    def test_intent_to_add_and_real_empty_file(self):
        self.write("uncommitted.ts", "export const real = 5;\n")
        self.write("empty.js", "")
        self.git("add", "-N", "uncommitted.ts")
        self.git("add", "empty.js")
        self.assertEqual(self.changes(self.review("--staged")), {"empty.js": "added"})
        self.assertEqual(self.changes(self.review()), {"empty.js": "added", "uncommitted.ts": "added"})
        self.git("commit", "-qm", "empty source")
        self.assertFalse(self.changes(self.review("--staged")))
        self.git("add", "uncommitted.ts")
        self.assertEqual(self.changes(self.review("--staged")), {"uncommitted.ts": "added"})

    def test_crlf_working_copy(self):
        self.write(".gitattributes", "*.ts text eol=crlf\n")
        self.write("item.ts", "export const id = 1;\r\n")
        self.commit()
        self.assertFalse(self.git("status", "--porcelain"))
        self.assertFalse(self.changes(self.review()))
        self.write("item.ts", "export const id = 2;\r\n")
        data = self.review("--ai-preview")
        self.assertEqual(self.changes(data), {"item.ts": "modified"})
        self.assertEqual(data["ai"]["sources"], 2)
        self.assertIn("id = 2", data["ai"]["preview"]["evidence"][1]["code"])

    def test_filters_and_ignored_sources(self):
        self.write(".gitignore", "local-only*.ts\n")
        self.write(".jenyignore", "former/\n")
        self.write("former/hide.js", "export const PREVIOUSLY_HIDDEN = 1;\n")
        self.write("later/hide.js", "export const NEWLY_HIDDEN = 1;\n")
        self.commit()
        self.write(".jenyignore", "later/\n")
        for path in ("former/hide.js", "later/hide.js", "local-only.ts", "vendor/v.ts",
                     "dir/nested.min.js", "src/types.d.ts", "extra/log.rs", "src/local.ts"):
            self.write(path, "function invalid(\n")
        self.write("keep.js", "export const visible = 42;\n")
        filtered = self.review("--ai-preview", "--exclude", "extra", "--exclude=local.ts")
        self.assertEqual(self.changes(filtered), {"keep.js": "added"})
        self.assertNotIn("HIDDEN", json.dumps(filtered))
        self.git("add", "--all")
        staged = self.review("--staged", "--ai-preview", "--exclude=extra", "--exclude", "local.ts")
        self.assertEqual(staged["ai"], filtered["ai"])
        self.assertEqual(self.changes(staged), self.changes(filtered))

    def test_symlink_replacing_parent_cannot_supply_an_excerpt(self):
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "prices.ts").write_text("export const PRIVATE_SOURCE = 1;\n")
        self.write("calc/prices.ts", "export const publicPrice = 2;\n")
        self.commit()
        shutil.rmtree(self.repo / "calc")
        (self.repo / "calc").symlink_to(outside, target_is_directory=True)
        (self.repo / "alias.ts").symlink_to(outside / "prices.ts")
        for options in [(), ("--staged",)]:
            if options:
                self.git("add", "--all")
            data = self.review(*options, "--ai-preview")
            self.assertEqual(self.changes(data), {"calc/prices.ts": "deleted"})
            self.assertNotIn("PRIVATE_SOURCE", json.dumps(data))

    def test_sparse_paths_are_not_deletions(self):
        self.write("sparse/a.ts", "export const keepMe = 3;\n")
        self.commit()
        self.git("update-index", "--skip-worktree", "sparse/a.ts")
        (self.repo / "sparse/a.ts").unlink()
        self.assertFalse(self.changes(self.review()))
        self.assertEqual(self.review()["summary"]["files"], 1)

    def test_conflict_is_incomplete(self):
        self.write("f.ts", "export const x = 1;\n")
        self.commit()
        self.git("switch", "-qc", "second")
        self.write("f.ts", "export const x = 2;\n")
        self.commit()
        self.git("switch", "-q", "main")
        self.write("f.ts", "export const x = 3;\n")
        self.commit()
        self.git("merge", "second", expected=1)
        for options in [(), ("--staged",)]:
            result = self.review(*options, "--ai", "--fail-on-findings", code=2)
            self.assertIn("unmerged", result["warnings"][0]["message"])
            self.assertEqual(result["ai"]["status"], "skipped")
        self.assertIn("f.ts", self.changes(self.review("--last")))

    def test_merge_uses_first_parent(self):
        self.commit()
        self.git("switch", "-qc", "topic")
        self.write("topic.ts", "export const title = 'hello';\n")
        self.commit()
        self.git("switch", "-q", "main")
        self.write("base.rs", "pub fn result() -> i32 { 0 }\n")
        parent = self.commit()
        self.git("merge", "--no-edit", "--no-ff", "topic")
        last = self.review("--last")
        self.assertEqual(last["git"]["base_commit"], parent)
        self.assertEqual(self.changes(last), {"topic.ts": "added"})

    def test_linked_worktree_uses_its_own_head_and_index(self):
        self.write("f.ts", "export const data = 0;\n")
        base = self.commit()
        linked = self.home / "other checkout"
        self.git("worktree", "add", "-q", "-b", "topic", str(linked))
        self.write("f.ts", "export const data = 1;\n")
        self.commit()
        primary = self.repo
        self.repo = linked
        self.write("f.ts", "export const data = 2;\n")
        self.git("add", "f.ts")
        self.write("f.ts", "export const data = 3;\n")
        result = self.review("--staged", "--ai-preview")
        self.assertEqual(result["git"]["base_commit"], base)
        self.assertEqual([s["code"] for s in result["ai"]["preview"]["evidence"]],
                         ["1 export const data = 0;", "1 export const data = 2;"])
        self.assertEqual(self.changes(self.review("--since", "main")), {"f.ts": "modified"})
        self.repo = primary
        self.assertFalse(self.changes(self.review("--staged")))

    def test_shallow_head_is_not_reported_as_an_initial_commit(self):
        self.write("a.js", "export const x = 1;\n")
        self.commit()
        self.write("a.js", "export const x = 2;\n")
        self.commit()
        shallow = self.home / "shallow"
        self.git("clone", "-q", "--no-local", "--depth=1", ".", str(shallow))
        self.repo = shallow
        info = self.review("--last", "--ai", code=2)
        self.assertIn("shallow", str(info["warnings"]))
        self.assertEqual(info["ai"]["status"], "skipped")
        self.assertFalse(self.changes(self.review()))

    def test_alternate_index(self):
        self.write("f.ts", "export const x = 1;\n")
        self.commit()
        alternate = self.home / "other staged content"
        shutil.copyfile(self.repo / ".git/index", alternate)
        self.env["GIT_INDEX_FILE"] = str(alternate)
        self.write("f.ts", "export const x = 2;\n")
        self.git("add", "f.ts")
        self.assertEqual(self.changes(self.review("--staged")), {"f.ts": "modified"})
        del self.env["GIT_INDEX_FILE"]
        self.assertFalse(self.changes(self.review("--staged")))

    def test_multiple_pipe_reads_and_size_limit(self):
        for i in range(240):
            self.write(f"data/page_{i:04d}.ts", f"export const value{i} = {i};\n")
        source = "/*" + "a" * 360_000 + "*/\n"
        self.write("big.js", source + "export const size = 1;\n")
        self.commit()
        self.write("big.js", source + "export const size = 2;\n")
        self.git("add", "big.js")
        staged = self.review("--staged", "--ai-preview")
        self.assertEqual(staged["summary"]["files"], 241)
        self.assertEqual(self.changes(staged), {"big.js": "modified"})
        self.assertIn("size = 2", staged["ai"]["preview"]["evidence"][1]["code"])
        self.write("big.js", "a" * (4194304 + 1))
        self.git("add", "big.js")
        for mode in [(), ("--staged",)]:
            bad = self.review(*mode, "--ai", code=2)
            self.assertIn("big.js", bad["warnings"][0]["message"])
            self.assertEqual(bad["ai"]["status"], "skipped")
            self.assertEqual(self.review(*mode, "--exclude", "big.js")["summary"]["files"], 240)

    def test_read_only_and_no_repository_programs(self):
        self.write("item.ts", "export const x = 1;\n")
        self.commit()
        self.write("item.ts", "export const x = 2;\n")
        self.git("add", "item.ts")
        self.write("item.ts", "export const x = 3;\n")
        self.write(".gitattributes", "*.ts diff=custom filter=custom\n")
        script = self.write("repo-tool", "#!/bin/sh\ntouch unexpected\n")
        script.chmod(0o700)
        for key in ("diff.external", "diff.custom.textconv", "filter.custom.clean",
                    "filter.custom.smudge", "core.fsmonitor"):
            self.git("config", key, str(script))
        self.env["GIT_EXTERNAL_DIFF"] = str(script)

        def state():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.repo.rglob("*")
                    if p.is_file()}

        baseline = state()
        for flags in [(), ("--since", "main"), ("--staged",), ("--last",)]:
            self.review(*flags, "--ai-preview")
            self.assertFalse((self.repo / "unexpected").exists())
            self.assertEqual(state(), baseline)

    def test_outside_working_tree(self):
        # A bare repository stays outside any enclosing checkout, even in TMPDIR.
        bare = self.home / "bare"
        self.git("init", "--bare", "-q", str(bare))
        info = self.review("--staged", "--ai-preview", cwd=bare, code=2)
        self.assertIn("Git working tree", str(info["warnings"]))
        self.assertEqual(info["ai"]["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
