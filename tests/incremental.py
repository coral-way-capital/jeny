"""Branch comparisons, working tree scope, and cross-file context."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

APP = Path(os.environ.get("JENY_BIN", Path(__file__).resolve().parents[1] / "bin/jeny")).resolve()


class Incremental(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jeny scope ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(PATH=os.environ["PATH"], HOME=temp.name, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "git@example.org")
        self.git("config", "user.name", "Example")
        self.write("src/clean.ts", "export function clean() { return 42; }\n")
        self.write("old.js", "import { ignored } from './db';\n")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True).strip()

    def write(self, path, body):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "sample")
        return self.git("rev-parse", "HEAD")

    def call(self, *args, code=0, folder=None):
        r = subprocess.run([APP, *args], cwd=folder or self.root, env=self.env, capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(r.returncode, code, (args, r.stderr, r.stdout[:700]))
        return r.stdout

    def data(self, *args, **kw):
        return json.loads(self.call(*args, "--json", **kw))

    def split_branches(self):
        self.git("switch", "-qc", "feature")
        self.write("src/feature.js", "import { foo } from 'foo';\n")
        self.commit()
        self.git("switch", "-q", "main")
        self.write("upstream.ts", "export const upstream = true;\n")
        target = self.commit()
        self.git("switch", "-q", "feature")
        return target

    def test_explain_limits_changed_paths_only_in_text(self):
        for n in range(6):
            self.write(f"more{n}.ts", "export const n = 1;\n")
        args = ("scan", "--changed-since", "main", "--explain", "--top", "2")
        out = self.call(*args)
        self.assertIn("4 more changed paths", out)
        self.assertEqual(out.count("  added   "), 2)
        self.assertEqual(len(self.data(*args)["git"]["changes"]), 6)

    def test_branch_uses_merge_base_unless_exact(self):
        target = self.split_branches()
        report = self.data("review", "--since", "main")["git"]
        self.assertEqual(report["base_commit"], self.base)
        self.assertEqual(report["reference_commit"], target)
        self.assertEqual([c["path"] for c in report["changes"]], ["src/feature.js"])
        self.assertIn(self.base, self.call("review", "--since=main"))
        exact = self.data("review", "--exact-ref", "--since=main")["git"]
        self.assertEqual(exact["base_commit"], target)
        self.assertEqual({c["path"] for c in exact["changes"]}, {"src/feature.js", "upstream.ts"})

    def test_stale_branch_uses_the_upstream_merge_base_unless_exact(self):
        self.git("switch", "-qc", "feature")
        self.write("upstream.ts", "export const x = 'upstream';\n")
        shared = self.commit()
        self.git("switch", "-qc", "later")
        self.write("later.ts", "export const later = true;\n")
        upstream = self.commit()
        self.git("update-ref", "refs/remotes/origin/main", upstream)
        self.git("switch", "-q", "feature")
        self.write("src/feature.js", "export function version() { return 2; }")
        self.commit()
        for args in (("review", "--since"), ("scan", "--changed-since")):
            info = self.data(*args, "main")["git"]
            self.assertIn("origin/main", info["base_warning"])
            self.assertEqual(info["reference_commit"], self.base)
            self.assertEqual(info["base_commit"], shared)
            self.assertEqual(info["changes"], [{"path": "src/feature.js", "status": "added"}])
            exact = self.data(*args, "main", "--exact-ref")["git"]
            self.assertEqual(exact["base_commit"], self.base)
            self.assertEqual(len(exact["changes"]), 2)
        self.assertIn("behind", self.call("review", "--since", "main"))
        self.assertNotIn("base_warning", self.data("review", "--since", "origin/main")["git"])
        self.assertEqual(self.data("review", "--since", "origin/main")["git"]["base_commit"], shared)
        self.assertEqual(self.data("review", "--since", self.base)["git"]["base_commit"], self.base)

    def test_configured_tracking_branch_takes_precedence_and_divergence_is_preserved(self):
        self.git("remote", "add", "mirror", ".")
        self.git("switch", "-qc", "feature")
        self.write("shared.ts", "export const x = 1;\n")
        shared = self.commit()
        self.git("update-ref", "refs/remotes/mirror/trunk", shared)
        self.git("branch", "--set-upstream-to=mirror/trunk", "main")
        self.write("local.ts", "export const y = 2;\n")
        tip = self.commit()
        self.git("update-ref", "refs/remotes/origin/main", tip)
        info = self.data("review", "--since", "refs/heads/main")["git"]
        self.assertEqual(info["base_commit"], shared)
        self.assertIn("mirror/trunk", info["base_warning"])
        self.git("switch", "-q", "main")
        self.write("other.ts", "export const z = 3;\n")
        self.commit()
        self.git("switch", "-q", "feature")
        diverged = self.data("review", "--since", "main")["git"]
        self.assertEqual(diverged["base_commit"], self.base)
        self.assertIn("diverged", diverged["base_warning"])

    def test_changed_scope_and_empty_result(self):
        for command in ("scan", "metrics", "improve"):
            data = self.data(command, "--changed-since", "HEAD")
            self.assertFalse(data["findings"])
            self.assertEqual(data["summary"]["files"], 0)
            self.assertEqual(data["scope"]["scanned_files"], 2)
            self.assertEqual(data["scope"]["in_scope"], 0)
        self.split_branches()
        self.write("src/extra.js", "import { fresh } from 'fresh';\n")
        self.git("add", "src/extra.js")
        self.write("src/clean.ts", "export function clean() { return 43; }\n")
        self.write("untracked.ts", "import { newName } from 'lib';\n")
        for command in ("scan", "metrics", "improve"):
            result = self.data(command, ".", "--changed-since=main")
            self.assertEqual(result["git"]["base_commit"], self.base)
            self.assertEqual(result["summary"]["files"], 4)
            self.assertEqual(result["scope"]["scanned_files"], 5)
            self.assertEqual(result["scope"]["in_scope"], 4)
            self.assertNotIn("old.js", json.dumps(result))
            self.assertIn("4 in scope", self.call(command, "--changed-since", "main"))
            data = self.data(command, "src", "--changed-since", "main")
            self.assertEqual(data["summary"]["files"], 3)
            self.assertEqual(data["summary"]["files"], self.data(
                command, "--changed-since", "main", folder=self.root / "src")["summary"]["files"])
        one = self.data("scan", "src/feature.js", "--changed-since", "main")
        self.assertEqual([x["path"] for x in one["files"]], ["src/feature.js"])

    def test_context_kept_but_unchanged_report_rows_excluded(self):
        body = "export function same(n) {\n const x = n * 3;\n return x + 2;\n}\n"
        self.write("src/z.js", body)
        self.commit()
        self.write("src/a.js", body)
        data = self.data("scan", "--changed-since", "HEAD", "--min-tokens", "8", "--min-lines", "2")
        self.assertEqual([f["path"] for f in data["files"]], ["src/a.js"])
        self.assertEqual(data["summary"]["duplicated_blocks"], 1)
        clone = data["findings"][0]
        self.assertEqual(clone["location"]["path"], "src/a.js")
        self.assertEqual(clone["original"]["path"], "src/z.js")
        data = self.data("improve", "--changed-since", "HEAD", "--min-tokens", "8", "--min-lines", "2")
        self.assertTrue(data["findings"])
        self.assertTrue(all(row["location"]["path"] == "src/a.js" for row in data["findings"]))
        self.assertNotIn("old.js", json.dumps(data["source_findings"]))

    def test_incremental_subdirectory_patterns_do_not_double_the_prefix(self):
        self.write("src/jobs/run.ts", "export function run(x){if(x) return 1; return 0;}")
        for cmd in ("scan", "metrics", "improve"):
            options = [cmd, "src", "--changed-since", "HEAD", "--max-complexity=1"]
            result = self.data(*options, "--path", "src/jobs/**")
            self.assertEqual(result, self.data(*options, "--path", "jobs/**"))
            self.assertEqual(result["findings"][0]["location"]["path"], "src/jobs/run.ts")
            self.assertNotIn("src/src/", self.call(*options))

    def test_invalid_modes_and_histories(self):
        for args in [("review", "--exact-ref"), ("scan", "--changed-since", "--helpful"),
                     ("prune", "--changed-since", "main"), ("review", "--changed-since", "main"),
                     ("scan", "--changed-since", "HEAD", "--since", "main")]:
            self.call(*args, code=2)
        self.call("metrics", "--changed-since", "not-a-branch", code=2)
        self.git("switch", "-q", "--orphan", "unrelated")
        self.write("a.js", "export const a = 1;\n")
        self.commit()
        report = self.data("review", "--since", "main", code=2)
        self.assertIn("merge base", report["warnings"][0]["message"])
        self.assertEqual(self.data("review", "--since", "main", "--exact-ref")["git"]["base_commit"], self.base)


if __name__ == "__main__":
    unittest.main()
