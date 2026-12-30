"""Scanner, configuration, graph and local Git integration tests."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()


class QualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def write(self, name, text):
        file = self.dir / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(text)
        return file

    def run_cmd(self, *args, code=0, cwd=None):
        result = subprocess.run(args, capture_output=True, cwd=cwd or self.dir, env=self.env, timeout=30)
        self.assertEqual(result.returncode, code, (args,result.stderr,result.stdout[:1200]))
        return result.stdout

    def report(self, *args, **options):
        return json.loads(self.run_cmd(APP, *args, "--json", **options))

    def commit(self, text="step"):
        self.run_cmd("git", "add", "-A")
        self.run_cmd("git", "-c", "user.name=Quality", "-c", "user.email=q@example.org", "commit", "-qm", text)

    def test_duplicate_ids_survive_counterpart_rematching(self):
        def block(name, amount=4):
            return (f"export function count({name}) {{\n"
                    f"  record({name});\n"
                    f"  return {name} + {amount};\n"
                    "}\n")

        self.write("b.ts", block("value"))
        self.write("c.ts", block("value"))
        args = ("scan", "--min-lines=3", "--min-tokens=14")
        first, = self.report(*args)["findings"]
        self.assertEqual(first["original"]["path"], "b.ts")
        self.write("a.ts", block("value"))
        self.write("c.ts", "// moved down\n" + block("value"))
        rows = self.report(*args)["findings"]
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["duplicate_id"] for r in rows}, {first["duplicate_id"]})
        self.assertEqual(len({r["location_id"] for r in rows}), 2)
        second = next(r for r in rows if r["location"]["path"] == "c.ts")
        self.assertEqual(second["original"]["path"], "a.ts")
        self.assertEqual(second["location_id"], first["location_id"])
        self.assertNotEqual(second["original_id"], first["original_id"])
        reverse = self.report(*args, "--path=a.ts")["findings"]
        self.assertEqual({r["original_id"] for r in reverse}, {r["location_id"] for r in rows})
        self.assertEqual({r["location_id"] for r in reverse}, {second["original_id"]})
        self.write("a.ts", block("item"))
        self.write("b.ts", block("thing"))
        renamed = self.report(*args)["findings"]
        self.assertEqual({r["rule"] for r in renamed}, {"renamed-duplicate"})
        self.assertEqual({r["duplicate_id"] for r in renamed}, {first["duplicate_id"]})
        self.write("b.ts", block("value", 9))
        self.write("c.ts", block("value", 9))
        (self.dir / "a.ts").unlink()
        changed, = self.report(*args)["findings"]
        self.assertNotEqual(changed["duplicate_id"], first["duplicate_id"])

    def test_duplicate_fragments_stop_before_the_next_test_title(self):
        body = """describe('%s', () => {
  it('first %s', () => {
    %s();
    expect(one).toBe(1);
    expect(two).toBe(2);
    expect(three).toBe(3);
    expect(four).toBe(4);
  });
  it.skip('common title', () => {
    %s();
  });
});
"""
        self.write("a.test.ts", body % ("fruit", "apple", "startA", "endA"))
        self.write("b.test.js", body % ("colors", "red", "startB", "endB"))
        # The shared tail has 46 tokens including the end of the first case.
        # The following title must not bring the tail over the default minimum.
        for flags in ([], ["--exact-only"]):
            self.assertFalse(self.report("scan", "--rule=duplicate", *flags)["findings"])
            row, = self.report("scan", "--min-tokens=46", "--rule=duplicate", *flags)["findings"]
            self.assertEqual(row["value"], 46)
            for key in ("original", "location"):
                self.assertEqual((row[key]["line"], row[key]["end_line"]), (3, 8))
            self.assertFalse(self.report("scan", "--min-tokens=46", "--min-lines=7",
                                         "--rule=duplicate", *flags)["findings"])

    def test_each_qualifying_sibling_copy_keeps_its_own_range_and_renames(self):
        cases = """test('packs orders', () => {
  const %s = pack();
  ship(%s);
});
test('opens boxes', () => {
  const %s = open();
  store(%s);
});
"""
        self.write("cases.ts", cases % (("parcel",) * 4) + cases % (("box",) * 4))
        args = ("scan", "--min-tokens=23", "--min-lines=4", "--rule=renamed-duplicate")
        rows = self.report(*args)["findings"]
        self.assertEqual(len(rows), 2)
        for i, row in enumerate(rows):
            self.assertEqual(row["value"], 23)
            self.assertEqual(row["renames"], [{"original": "parcel", "replacement": "box"}])
            for key, start in (("original", 1 + i * 4), ("location", 9 + i * 4)):
                self.assertEqual((row[key]["line"], row[key]["end_line"]), (start, start + 3))
        self.assertFalse(self.report(*args, "--min-tokens=24")["findings"])

    def test_fallback_count_is_stable_when_extracted_in_the_same_file(self):
        def failures(text):
            self.write("parse.ts", text)
            return self.report("scan", "--rule", "silent-failure")["findings"]

        moved = "try { return JSON.parse(raw); } catch { return []; }"
        for old in (moved, moved.replace("[]", "([])"),
                    "let items; try {items = JSON.parse(raw)} catch {items = [];} return items;"):
            before = failures("export function list(raw) { if (!raw) return []; " + old + " }")
            after = failures("export function list(raw) { if (!raw) return []; return parse(raw); }\n"
                             "function parse(raw) { " + moved + " }")
            self.assertEqual([f["function"] for f in before], ["list"])
            self.assertEqual([f["function"] for f in after], ["parse"])
            self.assertEqual(before[0]["reason"], after[0]["reason"])
        self.assertEqual(len(failures("function parse(raw){" + moved + "}\n"
                                      "function other(raw){" + moved + "}")), 2)
        self.assertFalse(failures("function f(){let a; try{work()}catch{a=[]} return recover(a)}"))
        self.assertFalse(failures("function f(){try{work()}catch{log(); return []}}"))

    def test_returned_failure_flag_cites_the_same_file_branch(self):
        body = """function attempt() {
  let failed = false;
  try { load() }
  catch { failed = true; }
  return failed;
}
export function route() {
  %s
}
"""
        def read(statement, source=body):
            self.write("src/worker.ts", source % statement)
            row, = self.report("scan", "src", "--rule", "silent-failure")["findings"]
            self.assertEqual((row["function"], row["location"]["line"]), ("attempt", 4))
            return row

        for statement, line in (("if (attempt()) queue();", 8),
                                ("if ((attempt()) === true) queue();", 8),
                                ("const failed = attempt();\n  if (!failed) finish();", 9),
                                ("const failed: boolean = attempt();\n  log();\n  if (failed !== false) queue();", 10)):
            row = read(statement)
            self.assertEqual(row["confidence"], "low")
            branch, = row["evidence"]
            self.assertEqual(branch["role"], "caller branch")
            self.assertEqual(branch["location"], {"path": "src/worker.ts", "line": line, "end_line": line})
            self.assertIn("attempt", branch["detail"])
            for flags in ([], ["--explain"]):
                text = self.run_cmd(APP, "scan", "src", *flags).decode()
                self.assertIn(f"src/worker.ts:{line}", text)
                self.assertIn("caller branch", text)
            task, = self.report("next", "src", "--rule", "silent-failure")["tasks"]
            self.assertEqual(task["evidence"], [branch])
        asynchronous = body.replace("function", "async function")
        self.assertEqual(read("if (await attempt()) queue();", asynchronous)["confidence"], "low")
        for statement, source in (("attempt();", body), ("if (obj.attempt()) queue();", body),
                                  ("if (attempt()) queue();", body.replace("route()", "route(attempt)")),
                                  ("if (attempt()) queue();", asynchronous),
                                  ("const failed = attempt() && ready; if (failed) queue();", body),
                                  ("const failed = attempt(); { const failed = true; if (failed) queue(); }", body),
                                  ("let failed = attempt(); failed = true; if (failed) queue();", body)):
            row = read(statement, source)
            self.assertNotIn("evidence", row)
            self.assertNotIn("confidence", row)
        mixed = read("attempt(); if (attempt()) queue();")
        self.assertIn("evidence", mixed)
        self.assertNotIn("confidence", mixed)

    def signal_report(self, caller):
        self.write("worker.ts", """function attempt() {
  let failed = false;
  try { load(); } catch { failed = true; }
  return failed;
}
""" + caller)
        row, = self.report("scan", "--rule", "silent-failure")["findings"]
        return row

    def test_ternary_consumes_a_returned_failure_flag(self):
        for body in ("return attempt() ? retry() : done();", "const job = !attempt() ? done : retry;",
                     "start()\nattempt() ? retry() : done()",
                     "const bad = attempt();\nreturn (bad === true) ? retry() : done();"):
            row = self.signal_report("export function run() {\n" + body + "\n}")
            self.assertEqual(row["confidence"], "low")
            branch, = row["evidence"]
            self.assertEqual((branch["role"], branch["location"]["line"]), ("caller branch", 7 + body.count("\n")))
        for body in ("attempt();", "return convert(attempt()) ? a : b;", "return ready && attempt() ? a : b;",
                     "return ready ? attempt() : false;"):
            row = self.signal_report("export function run() { " + body + " }")
            self.assertNotIn("evidence", row)
            self.assertNotIn("confidence", row)
        for use in ("attempt();", "register(attempt);"):
            mixed = self.signal_report("export function run() { " + use + " return attempt() ? 1 : 0; }")
            self.assertNotIn("confidence", mixed)
            self.assertIn("Other calls", mixed["evidence"][0]["detail"])

    def test_failure_flag_forwarded_through_a_returned_property(self):
        wrapper = """function run() {
  const failed = attempt();
  return { failed, label: "job" };
}
"""
        caller = """export function route() {
  const result = run();
  if (result.failed) retry();
}
"""
        for source in (wrapper + caller, wrapper.replace("failed,", "bad: failed,") + caller.replace(".failed", ".bad"),
                       wrapper.replace("failed,", "failed: attempt(),").replace("const failed = attempt();", "") + caller,
                       "async " + wrapper + caller.replace("function", "async function").replace("= run();", "= await run();"),
                       wrapper + caller.replace("if (result.failed) retry();", "return result.failed ? retry() : done();"),
                       wrapper + caller.replace("result.failed", "result?.failed"),
                       wrapper + caller.replace("if (result.failed)", "const bad = result.failed; if (bad)"),
                       wrapper + caller.replace("const result = run();", "").replace("result.", "run().")):
            row = self.signal_report(source)
            self.assertEqual(row["confidence"], "low")
            branch, = row["evidence"]
            self.assertEqual((branch["role"], branch["location"]["line"]), ("caller branch", 12))
            self.assertIn("attempt", branch["detail"])
            self.assertIn("run", branch["detail"])
        for source in (wrapper + caller.replace("if (", "result.failed = false; if ("),
                       wrapper + caller.replace("if (", "consume(result); if ("),
                       wrapper + caller.replace("if (result.failed)", "let bad = result.failed; bad = false; if (bad)"),
                       wrapper + caller.replace(".failed", ".other"),
                       wrapper.replace("failed,", "failed, ...extra,") + caller,
                       wrapper.replace("failed,", "failed, failed: true,") + caller,
                       wrapper.replace("const failed", "let failed").replace("return", "failed = false; return") + caller,
                       wrapper.replace("const failed", "if (cached) return cached; const failed") + caller,
                       "async " + wrapper + "async function next() { if (await run().failed) retry(); }",
                       wrapper + "run();"):
            row = self.signal_report(source)
            self.assertNotIn("confidence", row)
            self.assertNotIn("evidence", row)
        mixed = self.signal_report(wrapper + caller + "run();")
        self.assertNotIn("confidence", mixed)
        self.assertIn("Other calls", mixed["evidence"][0]["detail"])
        for name in ("run", "attempt"):
            escaped = self.signal_report(wrapper + caller + f"other({name});")
            self.assertNotIn("confidence", escaped)

    def test_failure_flag_survives_a_second_property_transfer(self):
        source = """function read() {
  const failed = attempt();
  return { failed, value: 1 };
}
async function relay() {
  const result = read();
  return { failed: result.failed };
}
export async function route() {
  const status = await relay();
  if (status.failed) retry();
}
"""
        for code in (source, source.replace("failed:", "bad:").replace("status.failed", "status.bad"),
                     source.replace("failed: result.failed };", "failed: result.failed } as const;"),
                     source.replace("const result", "const { failed }").replace("failed: result.failed", "failed"),
                     source.replace("failed: result.failed", "value: result.value, failed: result.failed"),
                     source.replace("failed: result.failed", "failed: result.failed, value: result.value"),
                     source.replace("status.failed", "status.failed || blocked")):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            evidence, = row["evidence"]
            self.assertEqual(evidence["location"]["line"], 16)
            for name in ("attempt", "read", "relay"):
                self.assertIn(name, evidence["detail"])
        for work in ("result.failed = false;", "const alias = result; alias.failed = false;",
                     "consume(result);", "if (cached) return cached;"):
            row = self.signal_report(source.replace("return { failed:", work + " return { failed:"))
            self.assertNotIn("confidence", row)
            self.assertNotIn("evidence", row)
        for code in (source.replace("failed: result.failed", "failed: result.failed, raw: result"),
                     source.replace("retry();", "retry(); status.failed = false;"),
                     source.replace("retry();", "retry(); consume(status);"),
                     source.replace("retry();", "retry(); const alias = status; alias.failed = false;")):
            self.assertNotIn("confidence", self.signal_report(code))
        for use in ("relay();", "subscribe(relay);", "read();"):
            row = self.signal_report(source + use)
            self.assertNotIn("confidence", row)
            self.assertIn("Other calls", row["evidence"][0]["detail"])

    def test_failure_flag_caller_through_a_unique_direct_return(self):
        source = """function read() { return { failed: attempt() }; }
async function packageResult() {
  const item = read();
  return { blocked: item.failed };
}
function forward() { return packageResult(); }
export async function route(busy) {
  const result = await forward();
  if (result.blocked || busy) retry();
}
"""
        for code in (source, source.replace("function forward() { return packageResult(); }",
                                           "const forward = () => packageResult();"),
                     source.replace("function forward() { return", "async function forward() { return await"),
                     source.replace("return packageResult();", "return (packageResult());")):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            evidence, = row["evidence"]
            self.assertEqual((evidence["role"], evidence["location"]["line"]), ("caller branch", 14))
            for name in ("attempt", "read", "packageResult", "forward"):
                self.assertIn(name, evidence["detail"])
        for code in (source.replace("await forward()", "forward()"),
                     source.replace("return packageResult();", "log(); return packageResult();"),
                     source.replace("return packageResult();", "return convert(packageResult());"),
                     source.replace("return packageResult();", "return\npackageResult();"),
                     source.replace("if (result", "result.blocked = false; if (result"),
                     source.replace("retry();", "retry(); consume(result);"),
                     source + "forward();", source + "register(forward);"):
            self.assertNotIn("confidence", self.signal_report(code))
        direct = "function forward() { return attempt(); }\nexport function run() { if (forward()) retry(); }"
        self.assertEqual(self.signal_report(direct)["confidence"], "low")
        copied = direct.replace("if (forward())", "const flag = forward(); if (flag)")
        self.assertNotIn("confidence", self.signal_report(copied.replace("retry();", "retry(); audit(flag);")))

    def test_failure_flag_caller_in_a_unique_local_consumer(self):
        source = """function read() { return { failed: attempt() }; }
function relay() { return { blocked: read().failed }; }
export function route(busy) {
  const result = relay();
  return decide(result, busy);
}
function decide(status: Status, pending: boolean) {
  if (status.blocked || pending) return retry();
  return done();
}
"""
        for code in (source, source.replace("const result = relay();", "").replace("decide(result,", "decide(relay(),"),
                     source.replace("result, busy", "busy, result").replace("status: Status, pending: boolean",
                                                                           "pending: boolean, status: Status"),
                     source.replace("status.blocked || pending", "status.blocked")):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            evidence, = row["evidence"]
            self.assertEqual((evidence["role"], evidence["location"]["line"]), ("caller branch", 13))
            self.assertIn("decide", evidence["detail"])
        arrow = source.split("function decide")[0].replace("decide(result, busy)", "decide(result)")
        arrow += "const decide = state => state.blocked ? retry() : done();"
        combined = arrow.replace("const result = relay();", "const result = forward();")
        combined += "\nfunction forward() { return relay(); }"
        for code in (arrow, combined):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            self.assertEqual(row["evidence"][0]["location"]["line"], 12)
        for work in ("status.blocked = false;", "const alias = status; alias.blocked = false;",
                     "audit(status);", "status = cached;", "if (cached) return done();"):
            row = self.signal_report(source.replace("if (status", work + " if (status"))
            self.assertNotIn("confidence", row)
        for code in (source.replace("return decide", "use(result); return decide"),
                     source.replace("return decide", "result.blocked = false; return decide"),
                     source.replace("return decide", "return service.decide"),
                     source.replace("return decide", "return unresolved"),
                     source.replace("route(busy)", "route(busy, decide)"),
                     source.replace("status.blocked", "status.other"),
                     source.replace("return done();", "status.blocked = false; return done();"),
                     source + "decide(other, false);", source + "register(decide);"):
            self.assertNotIn("confidence", self.signal_report(code))

    def test_failure_flag_after_earlier_consumer_exits(self):
        source = """function read() { return { failed: attempt() }; }
export function route(blocked) { return decide(read(), blocked); }
function decide(status, blocked) {
  if (blocked) return "review";
  if (status.failed) return "review";
  return "verified";
}
"""
        for code in (source, source.replace('return "review";', '{ return "review"; }'),
                     source.replace('if (blocked)', 'if (paused) return "review"; if (blocked)'),
                     source.replace('if (status.failed) return "review";\n  return',
                                    'return status.failed ? "review" :')):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            evidence, = row["evidence"]
            self.assertEqual(evidence["location"]["line"], 10)
            self.assertIn("decide", evidence["detail"])
        for code in (source.replace('"review"', '"verified"', 1),
                     source.replace('if (blocked)', 'if (paused) return "verified"; if (blocked)'),
                     source.replace("status.failed)", "!status.failed)"),
                     source.replace("if (blocked)", "if (blocked) throw err; if (blocked)"),
                     source + "read();"):
            self.assertNotIn("confidence", self.signal_report(code))

        direct = """function read() { return { failed: attempt() }; }
export function route(blocked) {
  const status = read();
  if (blocked) return "review";
  if (status.failed) return "review";
  return "verified";
}"""
        self.assertEqual(self.signal_report(direct)["confidence"], "low")
        self.assertNotIn("confidence", self.signal_report(direct.replace('"review"', '"verified"', 1)))

    def test_early_exit_checked_for_local_and_unpacked_failure_flags(self):
        wrapper = "function read() { return { failed: attempt() }; }\n"
        for initializer in ("const failed = attempt();", "const { failed } = read();",
                            "const failed = read().failed;"):
            prefix = "" if "attempt()" in initializer else wrapper
            source = prefix + """export function route(blocked) {
  %s
  if (blocked) return "review";
  if (failed) return "review";
  return "verified";
}""" % initializer
            with self.subTest(initializer=initializer):
                self.assertEqual(self.signal_report(source)["confidence"], "low")
                for changed in (source.replace('"review"', '"verified"', 1),
                                source.replace('if (blocked)', 'if (blocked) throw error; if (blocked)'),
                                source.replace('if (failed)', 'if (!failed)'),
                                source.replace('return "verified";', 'audit(failed); return "verified";')):
                    self.assertNotIn("confidence", self.signal_report(changed))
        for unpack in ('const { failed } = status; if (blocked) return "review";',
                       'if (blocked) return "review"; const { failed } = status;'):
            copy = wrapper + f"""export function route(blocked) {{
  const status = read();
  {unpack}
  if (failed) return "review";
  return "verified";
}}"""
            self.assertEqual(self.signal_report(copy)["confidence"], "low")
            self.assertNotIn("confidence", self.signal_report(copy.replace('"review"', '"verified"', 1)))

    def test_failure_flag_through_one_conditional_forwarding_path(self):
        source = """function read() { return { failed: attempt() }; }
function dispatch(blocked) { %s }
function decide(status) {
  if (status.failed) return "review";
  return "verified";
}
export function route(blocked) { return decide(dispatch(blocked)); }
"""
        for body in ("if (blocked) return { failed: true }; return read();",
                     "if (!blocked) { return read(); } else { return false; }",
                     "return blocked ? { failed: true } : read();",
                     "if (blocked) return null; return (read());"):
            row = self.signal_report(source % body)
            self.assertEqual(row["confidence"], "low")
            evidence, = row["evidence"]
            self.assertEqual(evidence["location"]["line"], 9)
            for name in ("dispatch", "decide"):
                self.assertIn(name, evidence["detail"])
        for body in ("if (blocked) return cached; return read();",
                     "if (blocked) return null; return change(read());",
                     "if (blocked) return null; const r = read(); r.failed = false; return r;"):
            self.assertNotIn("confidence", self.signal_report(source % body))
        forwarded = source % "if (blocked) return false; return read();"
        for extra in ("read();", "dispatch(false);", "register(dispatch);"):
            self.assertNotIn("confidence", self.signal_report(forwarded + extra))

    def test_failure_flag_destructuring_requires_an_unmodified_checked_binding(self):
        source = """async function run() { return { failed: attempt(), id: 1 }; }
export async function route() {
  const { failed } = await run();
  if (failed) retry();
}
"""
        for code in (source, source.replace("{ failed }", "{ id, failed: bad }").replace("(failed)", "(bad)"),
                     source.replace("{ failed } =", "{ failed }: Status ="),
                     source.replace("{ failed } =", "{ failed }: { failed: boolean } ="),
                     source.replace("if (failed)", "if (failed || blocked)"),
                     source.replace("const { failed } = await run();", "const obj = await run(); const { failed } = obj;")):
            row = self.signal_report(code)
            self.assertEqual(row["confidence"], "low")
            self.assertEqual(row["evidence"][0]["location"]["line"], 9)
        for code in (source.replace("const { failed }", "let { failed }").replace("if (", "failed = false; if ("),
                     source.replace("{ failed }", "{ other: failed }"),
                     source.replace("{ failed }", "{ failed = true }"),
                     source.replace("if (", "use(failed); if ("), source.replace("retry();", "retry(); use(failed);"),
                     source.replace("if (failed) retry();", "{ const failed = true; if (failed) retry(); }"),
                     source.replace("await run()", "run()")):
            self.assertNotIn("confidence", self.signal_report(code))

    def test_forwarded_flag_must_determine_the_short_circuit_branch(self):
        source = """function run() { return { failed: attempt() }; }
export function route(blocked) {
  const result = run();
  if (%s) retry();
}
"""
        for test in ("result.failed || blocked", "(result.failed) || blocked", "result.failed || ready && blocked",
                     "result.failed === true || blocked", "(result.failed !== false) || blocked"):
            row = self.signal_report(source % test)
            self.assertEqual(row["confidence"], "low")
            self.assertEqual(row["evidence"][0]["location"]["line"], 9)
        for test in ("blocked || result.failed", "result.failed && blocked", "!result.failed || blocked",
                     "result.failed === false || blocked", "result.failed !== true || blocked",
                     "result.failed || blocked ? a : b", "(result.failed || blocked) && ready",
                     "read(result.failed || blocked)"):
            row = self.signal_report(source % test)
            self.assertNotIn("confidence", row, test)
            self.assertNotIn("evidence", row, test)
        self.write("worker.ts", "function attempt() { let ok = true; try { load(); } "
                   "catch { ok = false; } return ok; }\n" + source % "result.failed || blocked")
        row, = self.report("scan", "--rule", "silent-failure")["findings"]
        self.assertNotIn("confidence", row)

    def test_sentinel_only_helpers_are_counted_at_each_handler(self):
        def failures(source):
            self.write("input.ts", source)
            return self.report("scan", "--rule", "silent-failure")["findings"]

        catch = "export function decode(raw) { try { return JSON.parse(raw) } catch { return %s } }"
        before, = failures(catch % "[]")
        for helper in ("const fallback = () => [];",
                       "function fallback() { return ([]); }",
                       "const fallback = () => empty(); function empty() { return [] }"):
            moved = (catch % "fallback()") + "\n" + helper
            row, = failures(moved)
            self.assertEqual(row, before)
            rows = failures(moved + "\nread().catch(fallback);\nsend().catch(() => fallback());")
            self.assertEqual([r["location"]["line"] for r in rows], [1, 3, 4])
        for helper in ("function fallback(){log(); return []}",
                       "const fallback = () => retry();",
                       "const fallback = () => fallback();",
                       "function other(){ function fallback(){return []} }",
                       "const fallback = (x = log()) => [];"):
            self.assertFalse(failures((catch % "fallback()") + "\n" + helper))
        self.assertFalse(failures((catch % "fallback(log())") + "\nfunction fallback(){return []}"))
        self.assertFalse(failures((catch % "fallback()").replace("(raw) {", "(raw, fallback) {") +
                                  "\nfunction fallback(){return []}"))

    def test_expected_rejection_cites_the_following_diagnostic_assertion(self):
        def report(body):
            self.write("queue.test.ts", body)
            row, = self.report("scan", "--rule=silent-failure")["findings"]
            return row

        source = """test("rejects", async () => {
  await pending.catch(() => undefined);
  %s
});"""
        for check in ("expect(stats.rejections).toBe(1);",
                      "assert.strictEqual(stats.checkoutTimeouts, 1);",
                      "expect(diagnostics()).toMatchObject({ cancelled: 1 });"):
            row = report(source % check)
            self.assertIn("test", row["reason"])
            self.assertIn("failure diagnostics", row["reason"])
            assertion, = row["evidence"]
            self.assertEqual((assertion["role"], assertion["location"]["line"]), ("test assertion", 3))
        observed = source % "expect(stats.rejected).toEqual(1);"
        caught = observed.replace("await pending.catch(() => undefined);", "try { await pending; } catch (err) {}")
        self.assertEqual(report(caught)["evidence"][0]["role"], "test assertion")
        later = observed.replace("expect(stats", "expect(started).toBe(true);\n  expect(stats")
        self.assertEqual(report(later)["evidence"][0]["location"]["line"], 4)
        for code in (source % "", source % "expect(stats.total).toBe(1);",
                     source % 'expect(message).toBe("rejected");',
                     source % "log(stats.rejections);", source % "expect(stats.rejections);",
                     source % "function later() { expect(stats.rejections).toBe(1); }",
                     (source % "") + '\nit("another", () => { expect(stats.rejections).toBe(1); });',
                     observed.replace("test(", "describe("),
                     observed.replace('test("rejects", async () =>', "async function run()").replace("});", "}")):
            row = report(code)
            self.assertIn("Possible swallowed error", row["reason"])
            self.assertNotIn("evidence", row)
            self.assertNotIn("confidence", row)

    def test_empty_object_fallback_and_intentional_recovery_guidance(self):
        self.write("handler.ts", """export function read() { try { load() } catch { return {}; } }
read().catch(() => ({}));
read().catch(() => ({ok: false}));
read().catch(() => false);
read().catch(() => null);
read().catch(() => {});
""")
        args = ("scan", "--rule", "silent-failure")
        rows = self.report(*args)["findings"]
        self.assertEqual([r["location"]["line"] for r in rows], [1, 2, 4, 5, 6])
        for r in rows[:2]:
            self.assertIn("empty {} fallback", r["reason"])
        for r in rows[2:4]:
            self.assertIn("fails closed", r["reason"])
        self.assertIn("empty handler", rows[-1]["reason"])
        for row in rows:
            self.assertIn("jeny-ignore-next-line silent-failure", row["reason"])
        for opts in ([], ["--explain"]):
            self.assertIn(b"jeny-ignore-next-line silent-failure", self.run_cmd(APP, *args, *opts))

    def test_ignore_configuration_stacks_and_prunes_subtrees(self):
        self.write("jeny.json", json.dumps({"ignore":["cache/","./packages/*/generated/**","**/*.spec.ts"]}))
        self.write(".jeny.json", '{"ignore":["lib/**/mocks","legacy/**/*.js"]}')
        self.write(".jenyignore", "# Existing policy\nnever/\n")
        for name in ("cache/f.ts", "a/cache/f.ts", "packages/foo/generated/deep/x.rs", "f.spec.ts",
                     "ab/c.spec.ts", "lib/mocks/x.js", "lib/x/y/mocks/x.tsx", "legacy/top.js",
                     "legacy/a/b/sample.js", "never/n.ts", "extra/u.blood", "storybook-static/demo.js"):
            self.write(name, "invalid(")
        self.write("packages/x/y/generated/a.ts", "export const x=0")
        self.write("src/ok.ts", 'export const info = "@generated";')
        self.write("src/server.rs", "// @generated\n invalid(")
        self.write("src/client.js", "/* GENERATED CODE. Do not edit */\n invalid(")
        flags = ["--exclude","extra/"]
        paths = ["packages/x/y/generated/a.ts","src/ok.ts"]
        for cmd in ["scan","metrics","check","improve","next","coupling","drift","prune"]:
            data = self.report(cmd,*flags)
            self.assertEqual(data["summary"]["files"],2,cmd)
            if "files" in data:
                self.assertEqual([f["path"] for f in data["files"]],paths)
        self.assertEqual(self.report("next",*flags)["tasks"],[])
        self.assertEqual(self.report("fix",*flags,"--preview")["results"],[])
        self.assertEqual(self.report("scan","cache/f.ts",code=2)["summary"]["files"],1)

    def test_git_excludes_are_opt_in_and_keep_tracked_paths(self):
        self.run_cmd("git", "init", "-q")
        self.write("src/scratch/keep.ts", "export const tracked = 1")
        self.commit()
        self.write(".git/info/exclude", "/src/scratch/\n/src/cache/\n*.local.ts\n!keep.local.ts\n")
        self.write("src/.gitignore", "temp.js\n")
        self.write("src/keep.local.ts", "export const live = 1")
        self.write("src/ordinary.ts", "export const ordinary = 1")
        self.write(".jenyignore", "ordinary.ts\n")
        for path in ("src/scratch/skip.ts", "src/cache/a.ts", "src/test file.local.ts", "src/temp.js"):
            self.write(path, "export function read() { try { load() } catch { return null } }")
        self.assertEqual(self.report("scan")["summary"]["files"], 6)
        self.assertEqual(self.report("next")["available"], 4)
        flag = "--respect-gitignore"
        expected = ["src/keep.local.ts", "src/scratch/keep.ts"]
        for cmd in ("scan", "metrics", "check", "improve", "next"):
            data = self.report(cmd, flag, "--functions")
            self.assertEqual([f["path"] for f in data["files"]], expected, cmd)
            self.assertEqual(data["findings"], [])
        data = self.report("scan", "src", flag, "--exclude", "ordinary.ts")
        self.assertEqual([f["path"] for f in data["files"]], expected)
        self.assertEqual(self.report("scan", "src/temp.js", flag)["summary"]["files"], 1)
        self.assertEqual(self.report("scan", "src/cache", flag, code=2)["summary"]["files"], 0)
        self.env["PATH"] = ""
        self.assertEqual(self.report("scan")["summary"]["files"], 6)
        missing = self.report("scan", flag, code=2)
        self.assertIn("Git is required", missing["warnings"][0]["message"])
        self.assertEqual(missing["summary"]["files"], 0)

    def test_config_rejected_before_scanning_or_sending_source(self):
        self.write("x.ts","export const value = 'hidden_from_agent'")
        for doc in ['{"ignor":["x"]}','{"ignore":["/machine"]}','{"ignore":["../x"]}',
                    '{"ignore":["!allow"]}', '{"ignore":true}', '{"ignore":["./"]}',
                    '{"boundaries":[{"from":"src"}]}', '{"boundaries":[{"from":"src","to":"api","typo":1}]}', '{"test":"malicious"}', " "*65537, "[]", "{"]:
            self.write("jeny.json",doc)
            r = self.report("scan", "--ai-preview",code=2)
            self.assertEqual(r["summary"]["files"],0,doc[:200])
            self.assertNotIn("hidden_from_agent",str(r))
            self.assertEqual(self.report("fix","--preview",code=2)["results"],[])
        (self.dir/"jeny.json").unlink()
        (self.dir/"jeny.json").symlink_to(self.write("elsewhere.txt","{}"))
        self.assertEqual(self.report("scan",code=2)["summary"]["files"],0)

    def test_tsx_generics_and_literals(self):
        self.write("card.tsx", """export const Card = <T,>(p: T) => <Box<T> /* leading */ key={'k'}>{'ok'}</Box>
export const delimiter = 'a\x00b';""")
        self.assertEqual(self.report("scan")["summary"]["warnings"],0)
        self.write("binary.ts","const x = \x00;")
        self.assertEqual(self.report("scan",code=2)["summary"]["warnings"],1)

    def test_profiles_and_limits_across_languages(self):
        self.write("a.ts","""export function save(x) {
  if (!x) return false;
  const a = x ?? 1;
  let b = a + 2;
  b += 1;
  fetch(x); fs.writeFile(x); db.user.update(b); state.a = a; setId(b);
  return a+b;
}""")
        self.write("b.js", "export function send(x) { try { call(x) } catch { return null; } }")
        self.write("c.rs","pub fn read(a:u64) { let x = f(a)?; if x > 2 { use_x(x) } }")
        self.write("d.blood","namespace j\npub fn read(a:u64) -> u64 { if a > 0 { return a }; 0 }")
        report = self.report("metrics","--max-live=1","--max-effects=2")
        self.assertEqual(len(report["files"]),4)
        for file in report["files"]:
            f = file["functions"][0]
            d = f["breakdown"]
            self.assertEqual(f["complexity"],1+sum(d.values())-d["nested"])
        f = report["files"][0]["functions"][0]
        self.assertEqual((f["breakdown"]["guards"],f["breakdown"]["defaults"]),(1,1))
        self.assertEqual((f["variables"]["peak_live"], f["variables"]["reassigned"]),(2,1))
        for kind in ["network","database_writes","ui_updates","filesystem","state_mutations"]:
            self.assertEqual(f["effects"][kind],1,kind)
        rules = {x["rule"] for x in report["findings"]}
        self.assertTrue({"mixed-effects","live-variables","silent-failure"} <= rules)
        self.report("check","--max-effects=2",code=1)
        self.assertEqual(self.report("next","a.ts","--max-effects=2")["tasks"][0]["rule"],"simplify-function")

    def test_graph_depth_cycles_aliases_boundaries_and_natives(self):
        self.write("jeny.json",'{"boundaries":[{"from":"src/domain","to":"src/ui/**"}]}')
        self.write("src/domain/fee.ts",'import "@/ui"; import "../ui/index";')
        self.write("src/ui/index.tsx",'import "../domain/fee.js"; import "../common"; import "./missing";')
        self.write("src/common/index.js","export const rate = 2;")
        self.write("src/lib.rs","mod math;\npub fn run() { math::run() }")
        self.write("src/math.rs","pub fn run() {}")
        self.write("api.blood","namespace lib\npub fn run() { write_value() }")
        self.write("io.blood","namespace lib\npriv fn write_value() {}")
        d = self.report("coupling","--explain","--fail-on-findings",code=1)
        mods = {item["path"]:item for item in d["modules"]}
        self.assertEqual(mods["api.blood"]["imports"][0]["path"],"io.blood")
        self.assertEqual(mods["src/lib.rs"]["imports"][0]["path"],"src/math.rs")
        top = mods["src/domain/fee.ts"]
        self.assertEqual([top[x] for x in ("depth","component_size","fan_out","fan_in")],[1,2,1,1])
        self.assertEqual(mods["src/ui/index.tsx"]["unresolved"],1)
        self.assertEqual(mods["src/common/index.js"]["depth"],0)
        self.assertEqual({r["rule"] for r in d["findings"]},{"boundary-violation","dependency-cycle"})
        self.assertEqual(self.report("coupling","--exclude","src/ui")["findings"],[])

    def test_git_ignore_both_snapshots_and_git_boundary(self):
        self.run_cmd("git","init","-q")
        self.write("domain/fee.js","export const fee = 0")
        self.write("ui/index.js","export const view = 1")
        self.write("tmp/hide.ts","export const secretValue = 111")
        self.commit()
        policy = self.write("jeny.json",'{"ignore":["tmp"],"boundaries":[{"from":"domain","to":"ui"}]}')
        self.write("domain/fee.js",'import "../ui"; export const fee = 1')
        self.write("tmp/hide.ts","export const secretValue = 222")
        for args in [(), ("--staged",), ("--last",), ("--since","HEAD^")]:
            if args==("--staged",): self.run_cmd("git","add","-A")
            if args==("--last",): self.commit()
            r = self.report("review",*args,"--ai-preview")
            self.assertEqual([x["path"] for x in r["git"]["changes"]],["domain/fee.js"])
            self.assertNotIn("secretValue",str(r))
            self.assertTrue(any("boundary-violation" in f["rule"] for f in r["findings"]))
            self.assertEqual(r["effectiveness"]["added_dependencies"],1)
        policy.unlink()
        self.write("tmp/hide.ts","invalid(")
        self.assertEqual(self.report("review")["git"]["changes"],[])
        self.write("jeny.json",'{"unknown":3}')
        self.assertTrue(self.report("review",code=2)["warnings"])

    def test_rounding_drift_and_exact_repetitions(self):
        for f in ["one.ts","two.js"]:
            self.write(f,'export function tax(amount){ return Math.round(amount * 0.16) }')
        self.assertEqual(self.report("drift")["findings"],[])
        self.write("z.js",'export function vat(price){ return Math.floor(price * 0.16) }')
        row=self.report("drift","--fail-on-findings",code=1)["findings"][0]
        self.assertEqual((row["before"],row["after"],row["examples"]),("round","floor",["104"]))
        self.assertIn("17",row["reason"])
        self.assertEqual(self.report("drift","--min-lines=2")["findings"],[])
        self.run_cmd(APP,"drift","--exact-only",code=2)

    def test_drift_distinguishes_named_inverse_steps_and_unexpected_offsets(self):
        def compare(left, right, a="- 1", b="+ 1"):
            self.write("paired.ts", f"""export function controls() {{
  const {left} = () => setPage((page) => page {a});
  const {right} = () => setPage((page) => page {b});
  return {{{left}, {right}}};
}}""")
            row, = self.report("drift")["findings"]
            self.assertEqual([item["location"]["line"] for item in row["evidence"]], [2, 3])
            return row

        for names in (("previous", "next"), ("goPrevPage", "goNextPage"),
                      ("decrement_count", "increment_count")):
            row = compare(*names)
            self.assertEqual(row["rule"], "likely-inverse")
            self.assertEqual((row["before"], row["after"], row["similarity_percent"]), ("-", "+", 90))
        self.assertEqual(compare("next", "previous", "+ 1", "- 1")["rule"], "likely-inverse")
        for names in (("previousPage", "nextStep"), ("next", "previous"), ("tax", "fee")):
            self.assertEqual(compare(*names)["rule"], "inconsistent-duplicate")
        for a, b in (("- 2", "+ 2"), ("- 1 * 3", "+ 1 * 3"), ("- 1", "+ 2")):
            row = compare("previous", "next", a, b)
            self.assertEqual(row["rule"], "inconsistent-duplicate")
        self.assertEqual((row["before"], row["after"], row["similarity_percent"]), ("- 1", "+ 2", 80))
        self.write("paired.ts", """function previous(n) { return go(n - 1, true); }
function next(n) { return go(n + 2, true); }""")
        self.assertEqual(self.report("drift")["findings"][0]["rule"], "inconsistent-duplicate")

    def test_adjacent_anonymous_handlers_use_the_same_destination_and_property(self):
        def compare(step="+ 1", gap="", body="select({ page: current %s })"):
            self.write("paging.tsx", f"""export function Controls() {{
  return <>
    <button onClick={{() => {body % '- 1'}}}>Back</button>
{gap}    <button onClick={{() => {body % step}}}>Forward</button>
  </>;
}}""")
            row, = self.report("drift")["findings"]
            return row

        for body in ("select({ page: current %s })", "go(state.page %s)", "setPage((n) => n %s)",
                     "set('page', current %s)", "state.page = state.page %s"):
            row = compare(body=body)
            self.assertEqual(row["rule"], "likely-inverse")
            self.assertEqual([e["location"]["line"] for e in row["evidence"]], [3, 4])
        for body in ("select({ page: current %s })", "state.page = state.page %s"):
            row = compare("+ 2", body=body)
            self.assertEqual((row["rule"], row["before"], row["after"]), ("inconsistent-duplicate", "- 1", "+ 2"))
        self.assertEqual(compare(gap="    <span>More</span>\n")["rule"], "inconsistent-duplicate")
        self.assertEqual(compare(body="calculate(current %s, rate)")["rule"], "inconsistent-duplicate")
        self.assertEqual(compare(body="state.page = state.count %s")["rule"], "inconsistent-duplicate")

    def test_inverse_steps_stored_in_jsx_callback_blocks(self):
        def compare(right="+ 1", action="setPage(next);", multiline=False, semicolons=True):
            def handler(step):
                block = f"const next = page {step}; {action}"
                if multiline:
                    block = "\n      " + block.replace("; ", ";\n      ") + "\n    "
                if not semicolons:
                    block = block.replace(";", "")
                return "<button onClick={() => { " + block + " }} />"

            self.write("pager.tsx", "export function Pager() { return <>\n    " +
                       handler("- 1") + "\n    " + handler(right) + "\n  </>; }")
            row, = self.report("drift")["findings"]
            return row

        for multiline in (False, True):
            row = compare(multiline=multiline)
            self.assertEqual(row["rule"], "likely-inverse")
            changed = compare("+ 2", multiline=multiline)
            self.assertEqual((changed["rule"], changed["before"], changed["after"]),
                             ("inconsistent-duplicate", "- 1", "+ 2"))
        self.assertEqual(compare(multiline=True, semicolons=False)["rule"], "likely-inverse")
        for action in ("setPage(page);", "audit(next);", "setPage(convert(next));", "log(); setPage(next);"):
            self.assertEqual(compare(action=action)["rule"], "inconsistent-duplicate")

    def test_inverse_steps_in_object_properties_and_clamped_click_handlers(self):
        for template in (
            "export const actions = {\n  back: () => %s,\n  next: () => %s\n};",
            "export const buttons = [\n  { onClick: () => %s },\n  { onClick: () => %s }\n];",
            "export const View = () => <>\n  <a onClick={() => %s}/>\n  <a onClick={() => %s}/>\n</>;",
        ):
            for body in ("setPage(state.page %s)", "setPage(Math.max(0, page %s))", "Math.max(0, page %s)"):
                for left, right, rule in (("- 1", "+ 1", "likely-inverse"),
                                          ("- 1", "+ 3", "inconsistent-duplicate"),
                                          ("+ 1", "+ 2", "inconsistent-duplicate")):
                    source = template % (body % left, body % right)
                    self.write("controls.tsx", source)
                    row, = self.report("drift")["findings"]
                    self.assertEqual(row["rule"], rule, source)
                    self.assertEqual([e["location"]["line"] for e in row["evidence"]], [2, 3])

    def test_drift_groups_the_same_tokens_in_parent_and_callback(self):
        source = """export function first() { return run(() => reply({ code: 410, ok: false })); }
export function second() { return run(() => reply({ code: 409, ok: false })); }"""
        self.write("responses.ts", source)
        result = self.report("drift")
        row, = result["findings"]
        self.assertEqual(result["summary"]["findings"], 1)
        self.assertEqual((row["before"], row["after"]), ("410", "409"))
        evidence = " ".join(e["detail"] for e in row["evidence"])
        for name in ("first", "second", "<anonymous>"):
            self.assertIn(name, evidence)
        self.assertIn("<anonymous>", self.run_cmd(APP, "drift", "--explain").decode())
        # A line pair alone cannot identify two different changed literals.
        extra = source.replace("first", "left").replace("second", "right").replace("reply", "send")
        self.write("responses.ts", "\n".join(a + " " + b for a, b in zip(source.splitlines(), extra.splitlines())))
        self.assertEqual(len(self.report("drift")["findings"]), 2)

    def test_lost_input_and_redistribution(self):
        self.write("v1/calc.ts","export function f(x){ if(x) use(x); if(x) use(x); }")
        self.write("v2/calc.ts","export function f(x){ if(x) use(x); g(x); } function g(x){ if(x) use(x); }")
        delta=self.report("review","v1","v2")["effectiveness"]
        self.assertEqual((delta["before"]["decisions"],delta["after"]["decisions"]),(2,2))
        self.assertTrue(delta["redistributed"])
        self.write("v1/calc.ts","export function f(x){return send(x)}")
        self.write("v2/calc.ts","export function f(x){log(x); return send(0)}")
        r=self.report("review","v1","v2","--fail-on-findings",code=1)
        self.assertEqual(r["findings"][0]["rule"],"lost-parameter")

    def test_history_counts_each_matching_commit_once_with_spaces_and_moves(self):
        self.run_cmd("git","init","-q")
        f="lib/x name.ts"
        a="export function f(x){\n if (!x) return 1;\n return x+2;\n}\n"
        b="export function g(x){ return x ?? 0; }\n"
        self.write(f,a+b)
        self.write("temp/skip.ts","export function skip(x){return x}")
        self.write("jeny.json",'{"ignore":["temp"]}')
        self.commit()
        self.write(f,"// header\n"+a+b)
        self.commit()
        changed="// header\n"+a.replace("1","3").replace("+2","+4")+b
        self.write(f,changed)
        self.commit()
        self.write(f,changed.replace("return 3","return 7"))
        self.write("new.js","export function draft(){return 3}")
        data = self.report("hotspots","--days=30")
        self.assertEqual(data["days"],30)
        self.assertEqual([(x["symbol"],x["changes"],x["dirty"]) for x in data["hotspots"]],
                         [("f",2,True),("g",1,False)])
        self.assertEqual(data["hotspots"][1]["score"],1)
        self.assertEqual(self.report("hotspots","lib","--limit=1")["hotspots"][0]["location"]["path"],"x name.ts")
        self.assertEqual(self.report("hotspots","new.js")["hotspots"],[])

if __name__ == "__main__":
    unittest.main()
