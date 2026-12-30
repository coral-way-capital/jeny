"""Offline review regressions for moves, extracted code, clones and scope."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
JENY = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()
LIMITS = ["--max-complexity=1", "--max-depth=0", "--max-cognitive=1",
          "--max-lines=4", "--max-params=1", "--max-live=0"]
HANDLER = """export function handle(items, fallback) {
  if (items.length === 0) return fallback;
  try {
    const decoded = parse(items);
    if (decoded > 15) { return decoded; }
  } catch { return null; }
  return fallback;
}
"""


def clone(offset=1, name="value"):
    return "".join(f"emit({name}, {n + offset});\n" for n in range(12))


class ReviewMoves(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-qb", "main")

    def git(self, *args):
        subprocess.run(["git", *args], env=self.env, cwd=self.repo, check=True, timeout=10)

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=Tests", "-c", "user.email=test@example.org", "commit", "-qm", "snapshot")

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def review(self, *args, code=0):
        p = subprocess.run([JENY, "review", "--json", *args], cwd=self.repo,
                           env=self.env, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, code, (args, p.stderr, p.stdout[:900]))
        out = json.loads(p.stdout)
        self.assertFalse(out["warnings"])
        self.assertEqual(out["summary"]["findings"], len(out["findings"]))
        if "git" in out:
            changed = {item["path"] for item in out["git"]["changes"]}
            for row in out["findings"] + out.get("unmatched", []):
                self.assertIs(row["changed_file"], row["location"]["path"] in changed)
        return out

    def test_assertions_follow_called_helpers_and_still_detect_deletions(self):
        checks = [f"expect(row[{n}]).toEqual({n});" for n in range(102)]
        path = self.write("payments.test.ts",
                          "test('records', async () => {\n" + "\n".join(checks) + "\n});")
        self.commit()
        split = ("test('records', async () => { await first(); second(); });\n"
                 "async function first() { verify(); }\n"
                 "const verify = () => {\n" + "\n".join(checks[:53]) + "\n};\n"
                 "function second() {\n" + "\n".join(checks[53:]) + "\n}")
        path.write_text(split)
        args = ["--since", "main", "--no-duplicates"]
        self.assertFalse([f for f in self.review(*args)["findings"] if "assertion" in f["rule"]])
        path.write_text(split.replace(checks[-1], "").replace("toEqual(0)", "toBeTruthy()"))
        rows = {r["rule"]: r for r in self.review(*args)["findings"]}
        self.assertIn("102 to 101", rows["fewer-assertions"]["reason"])
        self.assertEqual(rows["assertion-changed"]["location"]["line"], 4)

    def test_assertion_calls_respect_scope_recursion_and_multiplicity(self):
        path = self.write("suite.js", "it('numbers', () => { assert(1); assert(2); });")
        self.commit()
        body = ("describe('group', () => { const check = n => assert.ok(n);\n"
                "it('numbers', () => { check(1); check(2); }); });")
        path.write_text(body)
        self.assertFalse([r for r in self.review()["findings"] if "assertion" in r["rule"]])
        for changed in [body.replace("check(2);", ""),
                        "it('numbers', () => { function uncalled() { assert(1); assert(2); } });",
                        "it('numbers', () => { obj.check(); }); function check(){ assert(1); assert(2); }",
                        "it('numbers', check); function check(){ assert(1); check(); }",
                        "it('numbers', (check) => check()); function check(){ assert(1); assert(2); }"]:
            path.write_text(changed)
            self.assertIn("fewer-assertions", {r["rule"] for r in self.review()["findings"]}, changed)

    def test_assertions_in_an_awaited_returned_callback_count_per_invocation(self):
        callback = "async (n: number) => { expect(n).toEqual(1); }"
        case = """test("items", async () => {
  const check = %s;
  await check(first);
  await check(second);
  assert(done);
});"""
        path = self.write("items.test.ts", case % callback)
        self.commit()
        args = ("--rule=fewer-assertions", "--fail-on-findings")
        for definition in (f"const verify = {callback}; return verify;",
                           "async function verify(n) { expect(n).toEqual(1); } return verify;",
                           f"return {callback};"):
            helper = "async function prepare() { " + definition + " }\n"
            moved = helper + case % "await prepare()"
            path.write_text(moved)
            self.assertFalse(self.review(*args)["findings"])
            once = moved.replace("await check(first);", "")
            path.write_text(once)
            row, = self.review(*args, code=1)["findings"]
            self.assertIn("3 to 2", row["reason"])
            path.write_text(once.replace("await check(second);", ""))
            row, = self.review(*args, code=1)["findings"]
            self.assertIn("3 to 1", row["reason"])
        for ambiguous in (f"const one = {callback}; if (ok) return one; return other;",
                          f"if (ok) return {callback}; return other;"):
            path.write_text(f"async function prepare() {{ {ambiguous} }}\n" + case % "await prepare()")
            report = self.review()
            row, = [r for r in report["findings"] if r["rule"] == "fewer-assertions"]
            self.assertIn("3 to 1", row["reason"])
            note, = [r for r in report["uncertain"] if r["rule"] == "unresolved-callback"]
            self.assertEqual([e["location"]["line"] for e in note["evidence"]], [4, 5])
        typed = "async function prepare<T>() { return async function verify<U>(n: U) { expect(n).toEqual(1); }; }\n"
        path.write_text(typed + case.replace("check(", "check<number>(") % "await prepare<number>()")
        self.assertFalse(self.review(*args)["findings"])
        helper = f"async function prepare() {{ return {callback}; }}\n"
        direct = case.replace("const check = %s;", "").replace("await check(", "await (await prepare())(")
        path.write_text(helper + direct)
        self.assertFalse(self.review(*args)["findings"])
        shadow = case.replace("await check(first);", "{ const check = other; await check(first); }")
        path.write_text(helper + shadow % "await prepare()")
        self.assertIn("3 to 2", self.review(*args, code=1)["findings"][0]["reason"])

    def test_destructured_callback_from_async_helper_counts_each_invocation(self):
        path = self.write("items.test.ts", """test('items', async () => {
  expect(first).toBe(1);
  expect(second).toBe(1);
  assert(done);
});""")
        self.commit()
        helper = """async function prepare() {
  const verify = async (n: number) => { expect(n).toBe(1); };
  return { verify, ready: true };
}
"""
        case = """test('items', async () => {
  const { verify } = await prepare();
  await verify(first);
  await verify(second);
  assert(done);
});"""
        local = case.replace("const { verify } = await prepare();", "const tools = await prepare(); const { verify } = tools;")
        renamed = case.replace("{ verify }", "{ ready, verify: check }").replace("await verify", "await check")
        for source in (helper + case, helper + local, helper + renamed, helper + case.replace("{ verify } =", "{ verify }: Tools ="),
                       helper.replace("ready: true };", "ready: true } as const;") + case):
            path.write_text(source)
            result = self.review("--rule", "fewer-assertions", "--fail-on-findings")
            self.assertEqual(result["findings"], [])
            self.assertFalse(result.get("uncertain"))
            path.write_text(source.replace("  await verify(first);", "").replace("  await check(first);", ""))
            row, = self.review("--rule", "fewer-assertions", "--fail-on-findings", code=1)["findings"]
            self.assertIn("3 to 2", row["reason"])
        path.write_text(helper + case.replace("await verify(first);", "{ const verify = other; await verify(first); }"))
        row, = self.review("--rule", "fewer-assertions")["findings"]
        self.assertIn("3 to 2", row["reason"])
        for source in (helper.replace("return", "if (skip) return other; return") + case,
                       helper.replace("ready: true", "...extra") + case,
                       helper.replace("ready: true", "verify: other") + case,
                       helper + case.replace("await prepare()", "prepare()"),
                       helper + local.replace("const { verify }", "tools.verify = other; const { verify }"),
                       helper + case.replace("const { verify }", "let { verify }").replace("await verify(first)", "verify = other; await verify(first)")):
            path.write_text(source)
            result = self.review()
            note, = [r for r in result["uncertain"] if r["rule"] == "unresolved-callback"]
            self.assertEqual([e["location"]["line"] for e in note["evidence"]], [7, 8])
            row, = [r for r in result["findings"] if r["rule"] == "fewer-assertions"]
            self.assertIn("3 to 1", row["reason"])

    def test_imported_assertions_retain_matcher_location_and_changed_scope(self):
        path = self.write("tests/count.test.ts", "it('counts', () => expect(count).toBe(2));")
        self.commit()
        path.write_text("import { verify as check } from '../checks';\nit('counts', check);")
        helper = self.write("checks.ts", "export function verify() {\n expect(count).toBe(2);\n}")
        self.assertFalse([r for r in self.review()["findings"] if "assertion" in r["rule"]])
        self.commit()
        helper.write_text("export function verify() {\n expect(count).toBeDefined();\n}")
        row, = [r for r in self.review()["findings"] if r["rule"] == "assertion-changed"]
        self.assertEqual((row["location"]["path"], row["location"]["line"]), ("checks.ts", 2))
        helper.write_text("export function verify() {}")
        row, = [r for r in self.review()["findings"] if r["rule"] == "fewer-assertions"]
        self.assertEqual(row["location"]["path"], "checks.ts")

    def test_named_test_callbacks_and_direct_generic_calls(self):
        path = self.write("suite.test.ts", "test('size', () => expect(items.length).toEqual(2))")
        self.commit()
        helper = "function check<T>() { expect(items.length).toEqual(2) }\n"
        for args in ("check, 5000", "check,", "{ timeout: 5000 }, check",
                     "() => check<Item>()", "() => check<Array<Item>>()"):
            path.write_text(helper + f"test('size', {args})")
            result = self.review("--rule", "fewer-assertions")
            self.assertEqual(result["findings"], [], args)
        for args in ("() => defer(check,)", "() => defer(1, check)", "() => obj.check<Item>()",
                     "() => { const check = stub; check<Item>() }", "() => work(), check"):
            path.write_text(helper + f"test('size', {args})")
            row, = self.review("--rule", "fewer-assertions")["findings"]
            self.assertIn("1 to 0", row["reason"], args)

    def test_repeated_assertion_helpers_keep_counts_and_matcher_ambiguity(self):
        body = "function check(x) { expect(x).toBe(1); }\ntest('many', () => { %s })"
        path = self.write("suite.test.ts", body % ("check(1);" * 30))
        self.commit()
        path.write_text((body % ("check(1);" * 29)).replace("toBe(1)", "toBeTruthy()"))
        rows = self.review("--no-duplicates", "--rule", "assertion-changed", "--rule", "fewer-assertions")
        row, = rows["findings"]
        self.assertEqual(row["rule"], "fewer-assertions")
        self.assertIn("30 to 29", row["reason"])

    def test_imported_test_helpers_use_the_exported_binding(self):
        case = self.write("suite.test.ts", "test('count', () => expect(value).toBe(42))")
        self.commit()
        body = "function verify(){ expect(value).toBe(42); }"
        helper = self.write("checks.ts", "")
        for names, code in (("check", "export default " + body),
                            ("{ check }", body + " export { verify as check };"),
                            ("{ verify as check }", body + " export { verify };")):
            case.write_text(f"import {names} from './checks'; test('count', check)")
            helper.write_text(code)
            self.assertFalse(self.review("--rule", "fewer-assertions")["findings"])
            helper.write_text(body + " export function other(){}")
            self.assertTrue(self.review("--rule", "fewer-assertions")["findings"])

    def test_typed_and_named_function_expressions_count_only_when_called(self):
        path = self.write("sizes.test.ts", "test('size', () => expect(n).toEqual(2))")
        self.commit()
        for head in ("const check: Checker = () =>", "const check: () => void = () =>",
                     "const check = function inner()"):
            helper = head + " { expect(n).toEqual(2) };"
            for source in (helper + " test('size', () => check())",
                           "test('size', () => { " + helper + " check(); })"):
                path.write_text(source)
                self.assertFalse(self.review("--rule", "fewer-assertions")["findings"], head)
            path.write_text("test('size', () => { " + helper + " })")
            self.assertTrue(self.review("--rule", "fewer-assertions")["findings"], head)

    def test_parameter_object_preserves_reads_and_exposes_exported_calling_convention(self):
        path = self.write("price.ts", """export function cost(input, rate, size) {
  if (size > 12) return 0;
  return calculate(input, rate, size);
}""")
        self.commit()
        forms = [("input: Options", "", "input.base", "input.rate", "input.size"),
                 ("{input, rate: value, size}: Options", "", "input", "value", "size"),
                 ("options: Options", "const {input, rate, size: n} = options;", "input", "rate", "n")]
        for params, setup, base, rate, size in forms:
            source = (f"export function cost({params}) {{ {setup} if ({size} > 12) return 0; "
                      f"return calculate({base}, {rate}, {size}); }}")
            path.write_text(source)
            row, = self.review("--fail-on-findings", code=1)["findings"]
            self.assertEqual(row["rule"], "signature-move", source)
            self.assertIn("positional callers", row["reason"])
            path.write_text(source.replace("> 12", ">= 12"))
            self.assertIn("boundary-change", {r["rule"] for r in self.review()["findings"]})

    def test_parameter_object_does_not_credit_an_unread_or_shadowed_field(self):
        path = self.write("access.ts", "export function check(id, flag){ return allow(id, flag) }")
        self.commit()
        for replacement in ("input: Options){ return allow(input.id, false) }",
                            "input){ input.flag = true; return allow(input.id, other.flag) }",
                            "input){ log(input.flag); return allow(input.id, false) }",
                            "input){ return allow(input.id, values.map(input => input.flag)) }",
                            "{id,flag}){ return allow(id, false) }",
                            "input){ const {id, flag} = input; return allow(id, false) }"):
            path.write_text("export function check(" + replacement)
            rows = {r["rule"]: r for r in self.review()["findings"]}
            self.assertIn("public-signature", rows)
            self.assertNotIn("signature-move", rows)
            self.assertEqual(rows["lost-parameter"]["before"], "reads flag")
        path.write_text("export async function check(input){ return allow(input.id, input.flag) }")
        row, = self.review()["findings"]
        self.assertEqual(row["rule"], "public-signature")

    def test_private_grouping_retains_only_read_fields(self):
        path = self.write("cost.js", "function cost(ctx, rate, tax){return charge(ctx, rate, tax)}")
        self.commit()
        path.write_text("function cost(ctx){return charge(ctx, ctx.rate, ctx.tax)}")
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        path.write_text("function cost(ctx){return charge(ctx, ctx.rate, 0)}")
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertEqual((row["rule"], row["before"]), ("lost-parameter", "reads tax"))

    def test_unchanged_and_shifted_fallback_returns(self):
        text = "export function value(input) { if (ok) return input; return null; }\n"
        self.write("stable.js", text)
        self.write("edited.js", text)
        self.commit()
        self.write("edited.js", "import 'setup';\n" + text.replace("ok", "ready"))
        for args in [(), ("--since", "main"), ("--all-files",)]:
            self.assertFalse(self.review(*args, "--fail-on-findings")["findings"])

    def test_adding_an_early_return_and_default(self):
        self.write("calc.js", "export function amount(x){ return x; }")
        self.commit()
        self.write("calc.js", "export function amount(x){ if (ready) { return x; } return null; }")
        self.assertFalse(self.review()["findings"])
        self.write("calc.js", "export function amount(x){ log(x); return null; }")
        row, = self.review()["findings"]
        self.assertEqual(row["rule"], "lost-parameter")

    def test_path_scope_all_files_and_unchanged_hunks(self):
        helper = "function helper(n) { return n + 1; }\n"
        self.write("helper.js", helper)
        self.write("call.js", "helper(1);\n")
        self.commit()
        self.write("call.js", "run();\n")
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        row, = self.review("--all-files", "--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["rule"], "new-dead-code")
        self.assertIs(row["changed_file"], False)
        self.write("helper.js", "run();\n" + helper + "run();\n")
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        row, = self.review("--all-files")["findings"]
        self.assertIs(row["changed_file"], True)

    def test_renamed_function_and_file_keep_existing_violations(self):
        original = self.write("route.ts", HANDLER)
        self.commit()
        original.unlink()
        self.write("lib/handler.ts", "// note\n" + HANDLER.replace("handle(", "accept("))
        for args in [(), ("--all-files",)]:
            result = self.review(*args, *LIMITS)
            self.assertFalse([r for r in result["findings"] if r["rule"].startswith("new-")])
            self.assertFalse(result.get("unmatched"))

    def test_moved_function_still_reports_changed_boundary_and_growth(self):
        path = self.write("action.ts", HANDLER)
        self.commit()
        path.unlink()
        changed = HANDLER.replace("decoded > 15", "decoded >= 15").replace(
            "return decoded;", "if (ok) return decoded;")
        self.write("lib/action.ts", changed)
        result = self.review(*LIMITS, "--fail-on-findings", code=1)
        rules = {r["rule"] for r in result["findings"]}
        self.assertIn("boundary-change", rules)
        self.assertIn("increased-complexity", rules)
        self.assertNotIn("new-silent-failure", rules)
        self.assertNotIn("new-complexity", rules)

    def test_extracted_helper_preserves_guard_and_catch(self):
        self.write("route.ts", HANDLER)
        self.commit()
        self.write("route.ts", "import { parseItems } from './parse';\n"
                   "export function handle(items, fallback) { return parseItems(items, fallback); }")
        helper = HANDLER.replace("handle(", "parseItems(").replace("items", "input")
        self.write("parse.ts", helper)
        for args in [(), ("--all-files",)]:
            rows = self.review(*args, "--max-complexity=1")["findings"]
            self.assertFalse(rows, rows)
        self.write("parse.ts", helper.replace("length === 0", "length === 1"))
        rows = self.review()["findings"]
        self.assertIn("threshold-change", {r["rule"] for r in rows})
        self.write("parse.ts", helper.replace("if (input.length === 0) return fallback;", ""))
        rows = self.review()["findings"]
        self.assertIn("guard-removed", {r["rule"] for r in rows})

    def test_unrelated_helper_does_not_excuse_a_removed_guard(self):
        self.write("route.ts", "export function handle(x) { if (x === 0) return false; return f(x); }")
        self.commit()
        self.write("route.ts", "export function handle(x) { return f(x); }\n"
                   "export function unrelated(x) { if (x === 0) return false; return g(x); }")
        self.assertIn("guard-removed", {r["rule"] for r in self.review()["findings"]})

    def test_duplicate_handlers_moved_into_a_shared_helper(self):
        for name in ["run", "send"]:
            self.write(name + ".ts", HANDLER.replace("handle(", name + "("))
        self.commit()
        for name in ["run", "send"]:
            self.write(name + ".ts", f"export function {name}(items, fallback) {{ return shared(items, fallback); }}")
        self.write("shared.ts", HANDLER.replace("handle(", "shared("))
        self.assertFalse(self.review("--max-complexity=1")["findings"])

    def test_unrelated_new_helper_does_not_inherit_complexity(self):
        self.write("work.js", "export function run(x) { if (x) return f(x); return g(x); }")
        self.commit()
        self.write("work.js", "export function run(x) { record(x); return g(x); }")
        self.write("log.js", "export function record(x) { for (const row of x) write(row); }")
        rows = self.review("--max-complexity=1")["findings"]
        self.assertIn("new-complexity", {r["rule"] for r in rows})

    def test_moved_catches_preserve_attempts_across_setup_and_binding_changes(self):
        self.write("handler.ts", """export function load(store, raw) {
  try { return store.read(raw); } catch { /* absent */ return null; }
  try { prepare(); return parse(raw); } catch { return []; }
  try { return save(raw); } catch { return true; }
}""")
        self.commit()
        self.write("handler.ts", "export function load(store, raw) { return process(raw); }")
        moved = """export function process(raw) {
  try { return store.read(raw); } catch { /* absent */ return null; }
  try { return parse(raw); } catch { return fallback(); }
  try { return persist(raw); } catch { return true; }
}
const fallback = () => [];
function persist(input) { return save(input); }
"""
        path = self.write("actions.ts", moved)
        args = ("--since", "main", "--rule", "new-silent-failure")
        for flags in ((), ("--all-files",)):
            path.write_text(moved)
            self.assertFalse(self.review(*args, *flags)["findings"])
            extra = "try { return store.read(raw); } catch { return null; }"
            path.write_text(moved.replace("save(input)", "erase(input)")
                            .replace("return parse(raw)", "prepare(); return remove(raw)")
                            .replace("return null", "return false") +
                            "export function another(raw) { " + extra + " }")
            rows = self.review(*args, *flags)["findings"]
            self.assertEqual([r["location"]["line"] for r in rows], [2, 3, 4])

    def test_moved_parse_failure_still_continues_without_widening_the_catch(self):
        path = self.write("events.ts", """export function read(lines) {
  for (const line of lines) {
    let event;
    try { event = JSON.parse(line); }
    catch { continue; }
    emit(event);
  }
}""")
        self.commit()
        moved = """function decode(text) {
  try { return JSON.parse(text); }
  catch { return null; }
}
export function read(lines) {
  for (const line of lines) {
    const event = decode(line);
    if (event === null) continue;
    emit(event);
  }
}"""
        args = ("--rule=new-silent-failure", "--fail-on-findings")
        path.write_text(moved.replace("function decode(text)", "const decode = text =>"))
        self.assertFalse(self.review(*args)["findings"])
        for check in ("if (event === null) continue;", "if (!event) { continue; }",
                      "if (null == event) continue;"):
            path.write_text(moved.replace("if (event === null) continue;", check))
            self.assertFalse(self.review(*args)["findings"])
            scan = subprocess.check_output([JENY, "scan", path, "--rule=silent-failure", "--json"], cwd=self.repo)
            row, = json.loads(scan)["findings"]
            branch, = row["evidence"]
            self.assertEqual((branch["role"], branch["location"]["line"]), ("caller branch", 8))
            self.assertIn("continue", branch["detail"])
        helper, = self.review()["unmatched"]
        self.assertEqual({(e["role"], e["location"]["line"]) for e in helper["evidence"]},
                         {("before", 5), ("caller branch", 8)})
        for source in (moved.replace("return JSON.parse(text);", "prepare(); return JSON.parse(text);"),
                       moved.replace("return JSON.parse(text);", "const e = JSON.parse(text); emit(e); return e;")):
            path.write_text(source)
            row, = self.review(*args, code=1)["findings"]
            self.assertIn("scope", row["reason"])
            self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
        for source in (moved.replace("continue;", "break;"), moved.replace("=== null", "!== null"),
                       moved.replace("decode(line)", "decode(other)"), moved.replace("return null", "return false"),
                       moved.replace("JSON.parse", "other.parse"), moved.replace("if (event", "log(); if (event"),
                       moved.replace("if (event", "event = null; if (event"), moved + "\ndecode(raw);",
                       moved.replace("of lines", "of others"), moved.replace("emit(event);",
                           "try { JSON.parse(line); } catch { continue; } emit(event);")):
            path.write_text(source)
            self.assertEqual(len(self.review(*args, code=1)["findings"]), 1)

    def test_parse_catch_expansion_reports_the_newly_protected_transform(self):
        loop = """export function read(lines, transform) {
  const result = [];
  for (const line of lines) {
    %s
  }
  return result;
}"""
        original = """let value;
    try { value = JSON.parse(line); } catch { continue; }
    result.push(transform(value));"""
        path = self.write("rows.ts", loop % original)
        self.commit()
        helper = """function decode(text) {
  try { return JSON.parse(text); } catch { return null; }
}
"""
        caller = loop % """const value = decode(line);
    if (value === null) continue;
    result.push(transform(value));"""
        gate = ("--fail-on-findings",)
        path.write_text(helper + caller)
        self.assertFalse(self.review(*gate)["findings"])
        for work in ("return transform(JSON.parse(text));",
                     "return transform(JSON.parse(text) as Row | null);",
                     "const parsed = JSON.parse(text); return transform(parsed);"):
            path.write_text(helper.replace("return JSON.parse(text);", work).replace("decode(text)", "decode(text, transform)") +
                            caller.replace("decode(line)", "decode(line, transform)").replace("push(transform(value))", "push(value)"))
            row, = self.review(*gate, code=1)["findings"]
            self.assertEqual(row["rule"], "new-silent-failure")
            self.assertIn("scope", row["reason"])
            self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
        # A bare continue still swallows a newly protected call even though
        # scan has no sentinel fallback to report.
        path.write_text(loop % original.replace("= JSON.parse(line)", "= transform(JSON.parse(line))")
                        .replace("push(transform(value))", "push(value)"))
        row, = self.review(*gate, code=1)["findings"]
        self.assertEqual(row["rule"], "new-silent-failure")
        self.assertIn("transform", row["reason"])

    def test_parse_catch_widened_to_cover_accumulation(self):
        loop = """export function collect(rows) {
  const out = [];
  for (const row of rows) {
    %s
  }
  return out;
}"""
        outside = "let event; try { event = JSON.parse(row); } catch { continue; } out.push(event);"
        inside = "try { out.push(JSON.parse(row)); } catch { continue; }"
        split = "try { const event = JSON.parse(row); out.push(event); } catch { continue; }"
        before = self.write("before.ts", loop % outside)
        after = self.write("after.ts", loop % inside)
        args = (before, after, "--fail-on-findings")
        for target in (inside, split):
            after.write_text(loop % target)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "new-silent-failure")
            self.assertIn("push", row["reason"])
            self.assertIn("scope", row["reason"])
        after.write_text(loop % outside.replace("event", "value"))
        self.assertFalse(self.review(*args)["findings"])
        before.write_text(loop % split)
        after.write_text(loop % inside)
        self.assertFalse(self.review(*args)["findings"])

    def test_parse_helper_called_inside_the_original_catch(self):
        before = """export function read(lines, transform) {
  const items = [];
  for (const line of lines) {
    let item;
    try { item = JSON.parse(line); } catch { continue; }
    items.push(transform(item));
  }
  return items;
}"""
        path = self.write("read.ts", before)
        self.commit()
        caller = before.replace("JSON.parse(line)", "decode(line)")
        helper = "function decode(input) { return JSON.parse(input); }\n"
        arrow = "const decode = input => JSON.parse(input);\n"
        for parse in (helper, arrow):
            path.write_text(parse + caller)
            self.assertFalse(self.review("--fail-on-findings")["findings"])
        changed = caller.replace("push(transform(item))", "push(item)")
        for source in (helper + changed.replace("decode(line)", "transform(decode(line))"),
                       arrow + changed.replace("decode(line)", "transform(decode(line))"),
                       "function decode(input, fn) { return fn(JSON.parse(input)); }\n" +
                       changed.replace("decode(line)", "decode(line, transform)"),
                       "function decode(input, fn) { const v = JSON.parse(input); return fn(v); }\n" +
                       changed.replace("decode(line)", "decode(line, transform)")):
            path.write_text(source)
            row, = self.review("--fail-on-findings", code=1)["findings"]
            self.assertEqual((row["rule"], row["symbol"]), ("new-silent-failure", "read"))
            self.assertIn("transform", row["reason"])

    def test_parse_null_sentinel_drops_a_valid_list_element(self):
        loop = """export function read(lines) {
  const items = [];
  for (const line of lines) {
    %s
  }
  return items;
}"""
        moved = """function parseLine(input) {
  try { return JSON.parse(input); } catch { return null; }
}
""" + loop % """const item = parseLine(line);
    if (item === null) continue;
    items.push(item);"""
        self.write("after/list.ts", moved)
        args = ("before", "after", "--fail-on-findings")
        for original in ("try { items.push(JSON.parse(line)); } catch { continue; }",
                         "try { const value = JSON.parse(line); items.push(value); } catch { continue; }",
                         "try { const value: unknown = JSON.parse(line); items.push(value); } catch {}",
                         "let value; try { value = JSON.parse(line); } catch { continue; } items.push(value);"):
            self.write("before/list.ts", loop % original)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "valid-null-skipped")
            self.assertIn("valid JSON null", row["reason"])
            self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
        for cast in ("Row | null", "Record<string, unknown>", "Row[]", "{ id: number }"):
            self.write("after/list.ts", moved.replace("JSON.parse(input)", f"JSON.parse(input) as {cast}"))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "valid-null-skipped", cast)
        self.write("after/list.ts", moved)
        self.write("before/list.ts", loop % original.replace("items.push", "if (value === null) continue; items.push"))
        self.assertFalse(self.review(*args)["findings"])
        self.write("before/list.ts", (loop % original).replace("JSON.parse", "codec.parse"))
        self.write("after/list.ts", moved.replace("JSON.parse", "codec.parse"))
        self.assertFalse(self.review(*args)["findings"])
        self.write("before/list.ts", moved)
        self.write("after/list.ts", moved.replace("parseLine", "decode"))
        self.assertFalse(self.review(*args)["findings"])

    def test_parse_null_sentinel_drops_a_valid_callback_argument(self):
        loop = """export function consume(lines, deliver) {
  for (const line of lines) {
    %s
  }
}"""
        original = """let item;
    try { item = JSON.parse(line); } catch { continue; }
    deliver(item);"""
        moved = """function decode(text) {
  try { return JSON.parse(text); } catch { return null; }
}
""" + loop % """const item = decode(line);
    if (item === null) continue;
    deliver(item);"""
        before = self.write("before.ts", loop % original)
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "valid-null-skipped")
        self.assertIn("deliver", row["reason"])
        self.assertIn("valid JSON null", row["reason"])
        self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
        for skip in ("if (item === null) continue;", "if (!item) continue;", "item = sanitize(item);"):
            before.write_text(loop % original.replace("deliver(item);", skip + " deliver(item);"))
            self.assertFalse(self.review(*args)["findings"])
        before.write_text(loop % original.replace("deliver(item);", "deliver(convert(item));"))
        self.assertFalse(self.review(*args)["findings"])
        before.write_text(loop % "try { deliver(JSON.parse(line)); } catch { continue; }")
        self.assertEqual({row["rule"] for row in self.review(*args, code=1)["findings"]},
                         {"valid-null-skipped", "catch-scope-narrowed"})
        before.write_text(loop % "try { if (JSON.parse(line)) deliver(line); } catch { continue; }")
        self.assertFalse(self.review(*args, "--rule=valid-null-skipped")["findings"])
        before.write_text(loop.replace("function", "async function") %
                          "try { await deliver(JSON.parse(line)); } catch { continue; }")
        row, = self.review(*args, "--rule=valid-null-skipped", code=1)["findings"]
        self.assertIn("deliver", row["reason"])
        before.write_text(moved.replace("null", "undefined"))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "valid-null-skipped")
        self.assertIn("deliver", row["reason"])
        before.write_text(moved.replace("null", "undefined").replace("deliver(item);", "if (item) deliver(item);"))
        self.assertFalse(self.review(*args)["findings"])

    def test_parse_only_undefined_sentinel_keeps_valid_null(self):
        loop = """export function decodeAll(lines) {
  const values = [];
  for (const line of lines) {
    %s
  }
  return values;
}"""
        original = loop % """let value;
    try { value = JSON.parse(line); } catch { continue; }
    values.push(value);"""
        moved = """function parseOne(text) {
  try { return JSON.parse(text); } catch { return undefined; }
}
""" + loop % """const value = parseOne(line);
    if (value === undefined) continue;
    values.push(value);"""
        before = self.write("before.ts", original)
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        for version in (moved, moved.replace("value === undefined", "undefined === value"),
                        moved.replace("return undefined;", "return;")):
            after.write_text(version)
            self.assertFalse(self.review(*args)["findings"])
        for check in ("value == undefined", "value == null", "!value"):
            after.write_text(moved.replace("value === undefined", check))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "valid-null-skipped")
        for edit in ("prepare(); return JSON.parse(text);", "return validate(JSON.parse(text));"):
            after.write_text(moved.replace("return JSON.parse(text);", edit))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "new-silent-failure")
            self.assertIn("scope", row["reason"])
        for change in (moved.replace("=== undefined", "=== null"), moved.replace("continue;", "break;"),
                       moved.replace("parseOne(line)", "parseOne(other)")):
            after.write_text(change)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "new-silent-failure")
        for parser in ("codec.parse(%s)", "JSON.parse(%s, revive)"):
            before.write_text(original.replace("JSON.parse(line)", parser % "line"))
            after.write_text(moved.replace("JSON.parse(text)", parser % "text"))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "new-silent-failure")

    def test_skipped_malformed_event_and_callback_leaving_the_catch_are_separate(self):
        loop = """export function read(lines, onEvent) {
  for (const line of lines) {
    const raw = line.trim();
    %s
  }
}"""
        helper = """function decode(input) {
  try { return JSON.parse(input); } catch { return null; }
}
"""
        moved = helper + loop % """const event = decode(raw);
    if (event === null) continue;
    onEvent(event);"""
        self.write("after/read.ts", moved)
        args = ("before", "after", "--fail-on-findings")
        for handler in ("continue;", "/* skip malformed input */"):
            original = loop % ("try { const event = JSON.parse(raw); onEvent(event); } catch { " + handler + " }")
            self.write("before/read.ts", original)
            lost, row = self.review(*args, code=1)["findings"]
            self.assertEqual(lost["rule"], "valid-null-skipped")
            self.assertIn("onEvent", lost["reason"])
            self.assertEqual(row["rule"], "catch-scope-narrowed")
            self.assertIn("onEvent", row["reason"])
            self.assertIn("malformed", row["reason"])
            self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
            self.assertFalse(self.review(*args, "--rule", "new-silent-failure")["findings"])
            self.write("after/read.ts", moved.replace("null", "undefined"))
            narrowed, = self.review(*args, code=1)["findings"]
            self.assertEqual(narrowed["rule"], "catch-scope-narrowed")
            self.write("after/read.ts", moved)
        self.write("after/read.ts", moved.replace("return JSON.parse(input)", "return convert(JSON.parse(input))"))
        row, = self.review(*args, "--rule", "new-silent-failure", code=1)["findings"]
        self.assertIn("convert", row["reason"])
        self.assertEqual({row["rule"] for row in self.review(*args, code=1)["findings"]},
                         {"new-silent-failure", "catch-scope-narrowed"})
        nested = loop.replace("%s", "if (raw) { %s }")
        self.write("before/read.ts", nested % "try { onEvent(JSON.parse(raw)); } catch {}")
        self.write("after/read.ts", helper + nested % "const e = decode(raw); if (e === null) continue; onEvent(e);")
        lost, row = self.review(*args, code=1)["findings"]
        self.assertEqual(lost["rule"], "valid-null-skipped")
        self.assertEqual(row["rule"], "catch-scope-narrowed")
        self.write("after/read.ts", moved)
        self.write("before/read.ts", original.replace("/* skip malformed input */", "throw error;"))
        row, = self.review(*args, "--rule", "new-silent-failure", code=1)["findings"]
        self.assertIn("fallback null", row["reason"])

    def test_undefined_parse_skip_only_reports_the_callback_leaving_the_catch(self):
        loop = """export function events(rows: string[], onEvent: (ev: unknown) => void) {
  for (const row of rows) {
    %s
  }
}"""
        before = self.write("before.ts", loop % "try { onEvent(JSON.parse(row)); } catch { continue; }")
        moved = """function parseEvent(raw: string) {
  try { return JSON.parse(raw); } catch { return undefined; }
}
""" + loop % """const ev = parseEvent(row);
    if (ev === undefined) continue;
    onEvent(ev);"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "catch-scope-narrowed")
        self.assertIn("onEvent", row["reason"])
        self.assertEqual({e["role"] for e in row["evidence"]}, {"before", "caller branch"})
        after.write_text(moved.replace("return JSON.parse(raw)", "return transform(JSON.parse(raw))"))
        rows = self.review(*args, code=1)["findings"]
        self.assertEqual({r["rule"] for r in rows}, {"catch-scope-narrowed", "new-silent-failure"})
        before.write_text(loop % "onEvent(JSON.parse(row));")
        after.write_text(moved)
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "new-silent-failure")

    def test_moved_parse_keeps_or_narrows_the_protected_operations(self):
        path = self.write("process.ts", """export async function process(lines) {
  for (const line of lines) {
    try { const event = JSON.parse(line); emit(event); } catch (err) { continue; }
  }
}""")
        self.commit()
        moved = """async function handle(input) {
  try { const e = JSON.parse(input) as Event; emit(e); return e; }
  catch { return null; }
}
export async function process(lines) {
  for (const line of lines) {
    if (await handle(line) === null) continue;
  }
}"""
        args = ("--rule=new-silent-failure", "--fail-on-findings")
        for source in (moved, moved.replace("emit(e); ", "")):
            path.write_text(source)
            self.assertFalse(self.review(*args)["findings"])
        path.write_text(moved.replace("emit(e);", "save(e);"))
        row, = self.review(*args, code=1)["findings"]
        self.assertIn("scope", row["reason"])
        path.write_text(moved)
        self.commit()
        path.write_text(moved.replace("const e", "prepare(); const e"))
        row, = self.review(*args, code=1)["findings"]
        self.assertIn("scope", row["reason"])

    def test_shared_fallback_helper_does_not_hide_a_second_swallow(self):
        self.write("load.ts", "export function load(raw){try{return JSON.parse(raw)}catch{return []}}")
        self.commit()
        self.write("load.ts", """function fallback(){ return []; }
export function load(raw){try{return JSON.parse(raw)}catch{return fallback()}}
export function next(raw){try{return JSON.parse(raw)}catch{return fallback()}}""")
        row, = self.review("--rule", "new-silent-failure", "--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["location"]["line"], 3)

    def test_relocated_catch_and_new_catch_in_same_change(self):
        self.write("a.js", "export function read(v){ try { return parse(v); } catch { return null; } }")
        self.commit()
        self.write("a.js", "export function read(v){ return load(v); }")
        self.write("b.js", "export function load(v){ try { return parse(v); } catch { return null; } }\n"
                   "export function send(v){ try { return post(v); } catch { return null; } }")
        rows = [r for r in self.review()["findings"] if r["rule"] == "new-silent-failure"]
        self.assertEqual([r["location"]["line"] for r in rows], [2])

    def test_moved_handler_keeps_its_catch_before_an_identical_new_attempt(self):
        old = """export async function apply(key) {
  try { await store.write(key); } catch {}
  await store.read(key).catch(() => null);
}"""
        moved = old.replace("key", "id")
        added = old.replace("function apply", "function retry")
        self.write("before/source.ts", old)
        after = self.write("after/actions.ts", moved)
        args = ("before", "after", "--rule=new-silent-failure", "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for version in (added + "\n" + moved, moved + "\n" + added, added + "\n" + old):
            after.write_text(version)
            rows = self.review(*args, code=1)["findings"]
            self.assertEqual([r["symbol"] for r in rows], ["retry", "retry"])
        for version in (moved.replace("store.write", "store.erase"), moved.replace("=> null", "=> false"),
                        moved.replace("catch {}", "catch {}\n  try { await store.write(id); } catch {}")):
            after.write_text(version)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["symbol"], "apply")

    def test_protected_updates_extracted_after_an_unchanged_request(self):
        updates = """setItems(items => items.filter(item => item.id !== id));
      setCount(count => count + 1);"""
        handler = """export function actions(setItems, setCount) {
  const save = async (id: string) => {
    try {
      await fetch("/items/" + id, { method: "PUT" });
      %s
    } catch { /* ignore */ }
  };
  const reset = async () => { try { await clear(); } finally { finish(); } };
  return { save, reset };
}"""
        before = self.write("before/actions.ts", handler % updates)
        moved = ("import { applySaved } from './updates';\n"
                 + handler % "applySaved(id, setItems, setCount);")
        after = self.write("after/actions.ts", moved)
        self.write("after/updates.ts", "export function applySaved(id, setItems, setCount) { " + updates + " }")
        args = ("before", "after", "--rule=new-silent-failure", "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for change, symbol in ((moved.replace("PUT", "DELETE"), "save"),
                               (moved.replace("/* ignore */", "return false;"), "save"),
                               (moved.replace("finally", "catch {} finally"), "actions.reset"),
                               (moved.replace("applySaved(id, setItems, setCount)", "archive(id)"), "save")):
            after.write_text(change)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["symbol"], symbol)
        before.write_text((handler % updates).replace("catch { /* ignore */ }", "catch (err) { throw err; }"))
        after.write_text(moved)
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["symbol"], "save")

    def test_moved_named_handler_can_leave_a_followup_outside_its_catch(self):
        before = """export function actions() {
  const commit = async (entry) => {
    try { await store.write(entry); refresh(); } catch {}
  };
  return commit;
}"""
        moved = """export function actions() {
  setup();
  const commit = async (record) => {
    try { await store.write(record); } catch {}
    refresh();
  };
  return commit;
}"""
        self.write("before/source.ts", before)
        after = self.write("after/actions.ts", moved)
        args = ("before", "after", "--rule=new-silent-failure", "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for change in (moved.replace("write(", "remove("), moved.replace("; } catch", "; archive(); } catch"),
                       moved.replace("catch {}", "catch { return false; }")):
            after.write_text(change)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["symbol"], "commit")

    def test_moved_try_and_promise_catches_keep_their_fallback_and_operation(self):
        self.write("route.ts", """export async function run(input) {
  await fetch(input.url).catch(() => {});
  await input.job.catch(() => false);
  try { const data = JSON.parse(input.text); return data; } catch (err) { return null; }
}""")
        self.commit()
        self.write("route.ts", """import { load, expire, finish } from './worker';
export async function run(input) {
  await expire(input.url);
  await finish(input.job);
  return load(input.text);
}""")
        worker = """export function load(text) {
  try { return JSON.parse(text); } catch { return null }
}
export function expire(url) { return fetch(url).catch(() => { /* already gone */ }); }
export function finish(job) { return job.catch(() => false); }
"""
        for extra in ([], ["--all-files"]):
            self.write("worker.ts", worker)
            self.assertFalse(self.review(*extra, "--rule", "new-silent-failure")["findings"])
            self.write("worker.ts", worker.replace("return null", "return []") +
                       "export function send(url){ return post(url).catch(() => {}); }\n"
                       "export function again(url){ return fetch(url).catch(() => {}); }\n")
            rows = self.review(*extra, "--rule", "new-silent-failure")["findings"]
            self.assertEqual([r["location"]["line"] for r in rows], [2, 6, 7])

    def test_extracted_catch_with_a_formerly_destructured_input(self):
        self.write("a.ts", "export function f({raw}){try{return parse(raw)}catch{return []}}")
        self.commit()
        self.write("a.ts", "export function f({raw}){return read(raw)}\n"
                   "function read(raw){try{return parse(raw)}catch{return []}}")
        self.assertFalse(self.review("--rule", "new-silent-failure")["findings"])
        self.write("a.ts", "export function f({raw}){return read(raw)}\n"
                   "function read(raw){try{return parse('constant')}catch{return []}}")
        self.assertEqual(len(self.review("--rule", "new-silent-failure")["findings"]), 1)

    def test_reformatted_promise_catch_extracted_from_a_loop(self):
        path = self.write("jobs.ts", """export async function finish(rows, {store}) {
  for (const row of rows) {
    const ready = await check(
      row.id,
      (key) =>
        store.read(key, row.state),
    ).catch(() => true);
    if (ready) send(row);
  }
}""")
        self.commit()
        moved = """export async function finish(rows, {store}) {
  for (const row of rows) if (await safe(row, store)) send(row);
}
async function safe(row, store) {
  return await check(row.id, (key) => store.read(key, row.state)).catch(() => true);
}"""
        args = ("--since", "main", "--rule", "new-silent-failure", "--fail-on-findings")
        path.write_text(moved)
        self.assertFalse(self.review(*args)["findings"])
        for edit in (moved.replace("true", "false"), moved.replace("check(", "refresh("),
                     moved.replace("store.read", "store.write")):
            path.write_text(edit)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["symbol"], row["location"]["line"]), ("safe", 5))

    def test_trailing_comma_after_catch_callback_keeps_the_fallback(self):
        path = self.write("load.ts", """export async function load(job) {
  return await fetch(job).catch(
    () => true,
  );
}""")
        self.commit()
        moved = """export async function load(job) { return read(job); }
async function read(job) { return await fetch(job).catch(() => true); }"""
        path.write_text(moved)
        self.assertFalse(self.review("--rule=new-silent-failure")["findings"])
        path.write_text(moved.replace("true", "false,"))
        row, = self.review("--rule=new-silent-failure")["findings"]
        self.assertIn("fallback false", row["reason"])

    def test_promise_move_keeps_the_chain_and_distinguishes_new_operations(self):
        self.write("a.ts", """export function run(input) {
  return fetch(input.url, {method: 'GET', headers: input.headers}).then(parse).catch(() => {});
}""")
        self.commit()
        self.write("a.ts", "export function run(input) { return read(input.url, input.headers); }")
        body = """export function read(url, headers) {
  return fetch(url, {method: 'GET', headers}).then(parse).catch(() => {});
}"""
        self.write("b.ts", body)
        self.assertFalse(self.review("--rule=new-silent-failure")["findings"])
        for text in (body.replace("fetch(", "post("), body.replace("GET", "PUT"),
                     body.replace("headers}", "body: headers}"), body.replace("then(parse)", "then(show)")):
            self.write("b.ts", text)
            row, = self.review("--rule=new-silent-failure", "--fail-on-findings", code=1)["findings"]
            self.assertEqual(row["location"]["path"], "b.ts")

    def test_two_same_line_catches_are_consumed_individually_after_extraction(self):
        self.write("a.ts", "export function f(v){try{const x=parse(v)}catch{return null} "
                   "try{const y=send(v)}catch{return null}}")
        self.commit()
        self.write("a.ts", "export function f(v){return g(v)}")
        self.write("b.ts", "export function g(z){try{send(z)}catch{return null} "
                   "try{parse(z)}catch{return null} try{post(z)}catch{return null}}")
        row, = self.review("--rule", "new-silent-failure")["findings"]
        self.assertEqual(row["location"]["path"], "b.ts")

    def test_inverted_early_render_retains_the_same_boundary(self):
        path = self.write("view.tsx", "export function view(items) { return items.length > 1 && <Panel />; }")
        self.commit()
        args = ("--since", "main", "--rule", "boundary-change", "--rule", "threshold-change")
        for guard in ("if (items.length <= 1) return null;", "if (1 >= items.length) { return null; }"):
            path.write_text("export function view(items) { " + guard + " return (<Panel/>); }")
            self.assertFalse(self.review(*args)["findings"])
        for op, value, tag in (("<", 1, "Panel"), (">", 1, "Panel"),
                               ("<=", 2, "Panel"), ("<=", 1, "Other")):
            path.write_text(f"export function view(items) {{ if (items.length {op} {value}) "
                            f"return null; return <{tag} />; }}")
            row, = self.review(*args, "--fail-on-findings", code=1)["findings"]
            self.assertEqual(row["rule"], "threshold-change" if value == 2 else "boundary-change")
            self.assertIn("1", row["examples"])
        path.write_text("export function view(items) { return items.length <= 1 && <Panel />; }")
        self.assertEqual(self.review(*args)["findings"][0]["rule"], "boundary-change")

    def test_inverted_guard_requires_the_same_result_and_an_early_exit(self):
        path = self.write("work.js", "export function run(n){ return n >= 5 && send(n) }")
        self.commit()
        good = "export function run(n){ if(n < 5) return false; return send(n) }"
        path.write_text(good)
        self.assertFalse(self.review("--rule=boundary-change")["findings"])
        for changed in (good.replace("send", "stop"), good.replace("false", "true"),
                        good.replace("return false", "throw failure()")):
            path.write_text(changed)
            self.assertTrue(self.review("--rule=boundary-change")["findings"])

    def test_early_return_preserves_when_the_same_work_runs(self):
        path = self.write("wait.ts", """export async function drain(remaining, job) {
  if (remaining > 0) {
    await Promise.race([job, delay(remaining)]);
  }
  finish();
}""")
        self.commit()
        moved = """export async function drain(remaining, job) {
  await wait(remaining, job);
  finish();
}
async function wait(remaining, job) {
  if (remaining <= 0) return;
  await Promise.race([job, delay(remaining)]);
}"""
        args = ("--since", "main", "--rule=boundary-change", "--rule=threshold-change",
                "--fail-on-findings")
        for code in (moved, moved.replace("return;", "{ return; }"),
                     moved.replace("return;", "return"), moved.replace("remaining <= 0", "0 >= remaining")):
            path.write_text(code)
            self.assertFalse(self.review(*args)["findings"])
        for op in ("< 0", "> 0", "<= 1"):
            path.write_text(moved.replace("<= 0", op))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "threshold-change" if op == "<= 1" else "boundary-change")
            self.assertIn("1" if op == "<= 1" else "0", row["examples"])
            self.assertIn("guarded", row["reason"])
        for changed in (moved.replace("delay(", "timeout("), moved.replace("job, delay", "other, delay"),
                        moved.replace("return;", "throw error;"), moved.replace("return;", "return retry();"),
                        moved.replace("return;", "{ log(); return; }"), moved.replace("return;", "return; else")):
            path.write_text(changed)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_early_return_after_the_same_finite_number_check(self):
        prefix = """export function process(remaining: number) {
  if (!Number.isFinite(remaining)) return 0;
"""
        path = self.write("process.ts", prefix + """  if (remaining > 0) {
    work(remaining);
    return 1;
  }
  return 0;
}""")
        self.commit()
        moved = prefix + """  if (remaining <= 0) return 0;
  work(remaining);
  return 1;
}"""
        args = ("--rule=boundary-change", "--rule=threshold-change", "--fail-on-findings")
        combined = moved.replace(")) return 0;\n  if (remaining", ") || remaining")
        for code in (moved, moved.replace("<= 0) return 0;", "<= 0) { return 0; }"), combined):
            path.write_text(code)
            self.assertFalse(self.review(*args)["findings"])
        for op, value, rule in (("< 0", "0", "boundary-change"), ("<= 1", "1", "threshold-change")):
            path.write_text(moved.replace("<= 0", op))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], rule)
            self.assertIn(f"remaining = {value}", row["reason"])
            self.assertIn("guarded", row["reason"])
        for code in (moved.replace("<= 0) return 0", "<= 0) return 2"), combined.replace("Finite(remaining)", "Finite(other)"),
                     moved.replace("Finite(remaining)", "Finite(other)"),
                     moved.replace("  if (!Number.isFinite(remaining)) return 0;\n", ""),
                     moved.replace("work(remaining)", "work(other)"), moved.replace("return 1", "return 2")):
            path.write_text(code)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_finite_guard_and_explicit_else_preserve_both_results(self):
        head = "export function step(n) { if (!Number.isFinite(n)) return false; "
        path = self.write("step.ts", head + "if (n > 0) { work(n); return true; } else { return false; } }")
        self.commit()
        moved = head + "if (n <= 0) return false; work(n); return true; }"
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        for code in (moved.replace("<= 0", "<= 1"), moved.replace("<= 0) return false", "<= 0) return true"),
                     moved.replace("work(n)", "work(other)")):
            path.write_text(code)
            self.assertTrue(self.review("--fail-on-findings", code=1)["findings"])

    def test_finite_guard_preserves_a_shared_trailing_result(self):
        header = "export function process(n) { if (!Number.isFinite(n)) return 0; let count = 0; "
        path = self.write("process.ts", header + "if (n > 0) { count += work(n); } return count; }")
        self.commit()
        moved = header + "if (n <= 0) return count; count += work(n); return count; }"
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        path.write_text(moved.replace("work(n); return count", "work(n); return 0"))
        self.assertTrue(self.review("--rule=boundary-change", "--fail-on-findings", code=1)["findings"])

    def test_early_continue_and_empty_update_retain_their_boundaries(self):
        original = """export function parse(lines) {
  for (const parts of lines) {
    if (parts.length >= 2) { const key = parts[0]; store(key, parts[1]); }
  }
}
export function lookup(index) {
  if (index >= 0) return search(index);
  return null;
}
export function refresh(missing) {
  if (missing.length > 0) { changes.push(...missing); }
}"""
        path = self.write("parse.ts", original)
        self.commit()
        moved = """export function parse(lines) {
  for (const parts of lines) {
    if (parts.length < 2) continue;
    const key = parts[0];
    store(key, parts[1]);
  }
}
export function lookup(index) {
  if (index < 0) return null;
  return search(index);
}
export function refresh(missing) {
  if (missing.length === 0) return;
  changes.push(...missing);
}"""
        args = ("--since", "main", "--rule=boundary-change", "--fail-on-findings")
        for code in (moved, moved.replace("continue;", "{ continue; }")):
            path.write_text(code)
            self.assertFalse(self.review(*args)["findings"])
        for source, replacement, value in (("< 2", "<= 2", 2), ("< 0", "<= 0", 0), ("=== 0", "< 0", 0)):
            path.write_text(moved.replace(source, replacement))
            row, = self.review(*args, code=1)["findings"]
            self.assertIn(f"= {value},", row["reason"])
        for changed in (moved.replace("store(key", "log(); store(key"), moved.replace("null", "false"),
                        moved.replace("continue;", "break;"), moved.replace("...missing", "missing")):
            path.write_text(changed)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_early_exits_in_nested_loops_and_helper_bodies(self):
        before = """export async function process(rows, state, index) {
  for await (const cells of rows) {
    if (ready(cells)) {
      if (cells.length >= 2) {
        const key = cells[0];
        save(key, cells[1]);
      }
    }
  }
  try {
    if (state.missing.length > 0) { selection.remove(state.missing); }
  } catch (error) { report(error); }
  if (index >= 0) {
    const item = find(index);
    if (item) return item;
  }
  return null;
}"""
        path = self.write("process.ts", before)
        self.commit()
        moved = """export async function process(rows, state, index) {
  for await (const cells of rows) {
    if (ready(cells)) {
      if (cells.length < 2) continue;
      const id = cells[0];
      save(id, cells[1]);
    }
  }
  refresh(state);
  return lookup(index);
}
function refresh(state) {
  try {
    if (state.missing.length === 0) return;
    selection.remove(state.missing);
  } catch (error) { report(error); }
}
function lookup(position) {
  if (position < 0) return null;
  const item = find(position);
  if (item) return item;
  return null;
}"""
        args = ("--rule=guard-removed", "--rule=boundary-change", "--rule=threshold-change",
                "--fail-on-findings")
        path.write_text(moved)
        self.assertFalse(self.review(*args)["findings"])
        for source, replacement, value in (("< 2", "<= 2", 2), ("< 0", "<= 0", 0),
                                           ("=== 0", "< 0", 0), ("< 2", "< 3", 2)):
            path.write_text(moved.replace(source, replacement))
            row, = self.review(*args, code=1)["findings"]
            self.assertIn(f"= {value},", row["reason"])
            self.assertIn("guarded", row["reason"])
        for source, replacement in (("continue;", "return;"), ("continue;", "break;"),
                                    ("save(id", "save(other"), ("find(position)", "find(other)"),
                                    ("remove(", "add("), ("report(error); }", "report(error); } audit();")):
            path.write_text(moved.replace(source, replacement))
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_nested_parser_continues_preserve_all_work_at_two(self):
        path = self.write("table.ts", """export function parse(rows) {
  for (const parts of rows) {
    if (parts.length >= 2) {
      const amount = read(parts[1]);
      if (amount > 0) { save(parts[0], amount); }
    }
  }
}""")
        self.commit()
        moved = """export function parse(rows) {
  for (const parts of rows) {
    if (parts.length < 2) continue;
    const value = read(parts[1]);
    if (value <= 0) continue;
    save(parts[0], value);
  }
}"""
        args = ("--rule=boundary-change", "--rule=threshold-change", "--rule=guard-removed",
                "--fail-on-findings")
        for after in (moved, moved.replace("continue;", "{ continue; }")):
            path.write_text(after)
            self.assertFalse(self.review(*args)["findings"])
        for op, rule in (("<= 2", "boundary-change"), ("< 3", "threshold-change")):
            path.write_text(moved.replace("< 2", op))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], rule)
            self.assertIn("parts.length = 2", row["reason"])
            self.assertIn("guarded", row["reason"])
        for edit in (moved.replace("save(", "discard("), moved.replace("parts[0]", "parts[1]"),
                     moved.replace("<= 0", "< 0"), moved.replace("<= 0) continue;", "<= 0) break;")):
            path.write_text(edit)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_inner_index_change_does_not_duplicate_the_outer_continue(self):
        before = self.write("before.ts", """export function parse(lines) {
  for (const line of lines) {
    const parts = line.split(",");
    if (parts.length >= 2) {
      const index = parts[0].indexOf(":");
      if (index >= 0) { save(parts[1], index); }
    }
  }
}""")
        moved = """export function parse(lines) {
  for (const line of lines) {
    const parts = line.split(",");
    if (parts.length < 2) continue;
    const offset = parts[0].indexOf(":");
    if (offset < 0) continue;
    save(parts[1], offset);
  }
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for edit, rule in (("<= 0", "boundary-change"), ("< 1", "threshold-change")):
            changed = moved.replace("< 0", edit)
            after.write_text(changed)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["before"]), (rule, "index >= 0"))
            self.assertIn("index = 0", row["reason"])
            after.write_text(changed.replace("< 2", "< 3"))
            rows = self.review(*args, code=1)["findings"]
            self.assertEqual({r["before"] for r in rows}, {"parts.length >= 2", "index >= 0"})
        for change in (moved.replace("< 2", "<= 2"), moved.replace("save(", "erase("),
                       moved.replace("parts[1]", "parts[0]"), moved.replace("< 0) continue", "< 0) break")):
            after.write_text(change)
            rows = self.review(*args, code=1)["findings"]
            self.assertIn("parts.length >= 2", {r["before"] for r in rows})
        before.write_text(before.read_text().replace("{ save(parts[1], index); }", "save(parts[1], index);"))
        after.write_text(moved.replace("< 0", "<= 0"))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["before"], "index >= 0")

    def test_zero_index_still_reaches_the_extracted_search(self):
        path = self.write("search.ts", """export function find(lines, index) {
  if (index >= 0) {
    for (const line of lines.slice(index)) {
      if (valid(line)) return read(line);
    }
  }
  return undefined;
}""")
        self.commit()
        moved = """export function find(lines, index) {
  if (index < 0) return undefined;
  return nearby(lines, index);
}
function nearby(rows, start) {
  for (const row of rows.slice(start)) {
    if (valid(row)) return read(row);
  }
  return undefined;
}"""
        for source in (moved, moved.replace("return undefined;", "return;"),
                       moved.replace("return undefined;\n}", "}")):
            path.write_text(source)
            self.assertFalse(self.review("--fail-on-findings")["findings"])
        path.write_text(moved.replace("< 0", "<= 0"))
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertIn("index = 0", row["reason"])
        self.assertIn("guarded", row["reason"])
        for change in (moved.replace("read(row)", "other(row)"), moved.replace(".slice(start)", ".slice(start + 1)"),
                       moved.replace("return undefined", "return null", 1),
                       moved.replace("nearby(lines, index)", "nearby(lines, other)")):
            path.write_text(change)
            self.assertTrue(self.review("--rule=boundary-change", "--fail-on-findings", code=1)["findings"])
        caller, helper = moved.split("function nearby")
        path.write_text("import { nearby } from './nearby';\n" + caller)
        self.write("nearby.ts", "export function nearby" + helper)
        self.assertFalse(self.review("--fail-on-findings")["findings"])

    def test_renamed_polling_inputs_keep_the_update_and_shared_return(self):
        path = self.write("state.ts", """export function poll(result, store) {
  if (result.missing.length > 0) {
    const stale = new Set(result.missing);
    store.update(current => current.filter(row => !stale.has(row.id)));
  }
  return result;
}""")
        self.commit()
        moved = """export function poll(result, store) {
  update(result.missing, store);
  return result;
}
function update(ids, target) {
  if (ids.length === 0) return;
  const gone = new Set(ids);
  target.update(current => current.filter(row => !gone.has(row.id)));
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        path.write_text(moved.replace("=== 0", "< 0"))
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertIn("result.missing.length = 0", row["reason"])
        for edit in (moved.replace("missing, store", "missing, other"),
                     moved.replace("target.update", "target.clear"),
                     moved.replace("!gone", "gone"), moved.replace("return result", "return null")):
            path.write_text(edit)
            self.assertTrue(self.review("--rule=boundary-change", "--fail-on-findings", code=1)["findings"])

    def test_extracted_update_follows_the_unmodified_list_alias(self):
        before = self.write("before.ts", """export function poll(result) {
  if (result.pending.length > 0) { save(result.pending); }
  return result;
}""")
        moved = """export function poll(result) {
  update(result.pending);
  return result;
}
function update(rows) {
  const items = rows;
  if (items.length === 0) return;
  save(items);
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        for version in (moved, moved.replace("save(items)", "save(rows)")):
            after.write_text(version)
            self.assertFalse(self.review(*args)["findings"])
            after.write_text(version.replace("=== 0", "<= 1"))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["after"]), ("threshold-change", "items.length <= 1"))
            self.assertIn("result.pending.length = 1", row["reason"])
            self.assertIn("guarded", row["reason"])
        after.write_text(moved.replace("save(items)", "save(other)"))
        self.assertEqual(self.review(*args, code=1)["findings"][0]["rule"], "boundary-change")
        for alias in ("let items = rows; items = other;", "const items = other;",
                      "const items = rows; items.pop();", "const items = rows; rows.length = 0;"):
            after.write_text(moved.replace("const items = rows;", alias).replace("=== 0", "<= 1"))
            self.assertFalse(self.review(before, after, "--rule=threshold-change")["findings"])

    def test_polling_guard_follows_assertions_and_two_unmodified_aliases(self):
        before = self.write("before.ts", """export function poll(result) {
  if (result.pending.length > 0) save(result.pending);
  return result;
}""")
        template = """export function poll(result) {
  %s
  return result;
}
function update(rows: string[]) {
  %s
  if (%s.length === 0) return;
  save(%s);
}"""
        after = self.write("after.ts", "")
        args = (before, after, "--fail-on-findings")
        for local in ("const items = rows as string[];",
                      "const first = rows; const items = first;",
                      "const first = rows as string[]; const items = first as string[];"):
            for moved in (template % ("update(result.pending);", local, "items", "items"),
                          template % (local.replace("rows", "result.pending") + " update(items);",
                                      "", "rows", "rows")):
                with self.subTest(source=moved):
                    after.write_text(moved)
                    self.assertFalse(self.review(*args)["findings"])
                    after.write_text(moved.replace("=== 0", "<= 1"))
                    row, = self.review(*args, code=1)["findings"]
                    self.assertEqual(row["rule"], "threshold-change")
                    self.assertIn("result.pending.length = 1", row["reason"])
        local = "const first = rows; const items = first;"
        after.write_text(template % ("update(result.pending);", local, "items", "first"))
        self.assertFalse(self.review(*args)["findings"])
        for mutation in ("rows.pop();", "first.length = 0;", "items.push('a');", "change(first);"):
            local = "const first = rows; const items = first; " + mutation
            moved = template % ("update(result.pending);", local, "items", "items")
            after.write_text(moved.replace("=== 0", "<= 1"))
            self.assertFalse(self.review(*args, "--rule=threshold-change")["findings"])

    def test_update_guard_follows_a_list_alias_at_the_call_site(self):
        before = self.write("before.ts", """export function poll(result) {
  if (result.pending.length > 0) { save(result.pending); }
  return result;
}""")
        moved = """export function poll(result) {
  const selected: Row[] = result.pending;
  update(selected);
  return result;
}
function update(rows) {
  if (rows.length === 0) return;
  save(rows);
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        changed = moved.replace("=== 0", "<= 1")
        after.write_text(changed)
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "threshold-change")
        self.assertIn("result.pending.length = 1", row["reason"])
        for mutation in ("selected.pop();", "result.pending.length = 0;", "consume(selected);"):
            after.write_text(changed.replace("update(selected)", mutation + " update(selected)"))
            self.assertFalse(self.review(*args, "--rule=threshold-change")["findings"])

    def test_empty_collection_skips_the_same_extracted_mutation(self):
        path = self.write("sync.ts", """export function sync(result) {
  if (result.missing.length > 0) {
    update(prev => prev.filter(item => !result.missing.includes(item)));
  }
}""")
        self.commit()
        moved = """export function sync(result) { refresh(result.missing); }
function refresh(ids) {
  if (ids.length === 0) return;
  update(prev => prev.filter(item => !ids.includes(item)));
}"""
        args = ("--rule=guard-removed", "--rule=boundary-change", "--fail-on-findings")
        path.write_text(moved)
        self.assertFalse(self.review(*args)["findings"])
        for edit in (moved.replace("=== 0", "< 0"), moved.replace("!ids", "ids"),
                     moved.replace("ids.includes", "other.includes")):
            path.write_text(edit)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_extracted_list_renderer_preserves_the_guarded_output(self):
        path = self.write("display.ts", """export function display(rows, columns) {
  const lines = ["Page"];
  if (rows.length > 0 && columns.length > 0) {
    lines.push("Rows");
    lines.push(...rows.map(row => format(row, columns)));
  }
  return lines;
}""")
        self.commit()
        moved = """export function display(rows, columns) {
  const lines = ["Page"];
  lines.push(...samples(rows, columns));
  return lines;
}
function samples(rows, columns): string[] {
  if (columns.length === 0 || rows.length === 0) return [];
  return ["Rows", ...rows.map(row => format(row, columns))];
}"""
        args = ("--since", "main", "--rule=boundary-change", "--rule=threshold-change",
                "--fail-on-findings")
        for code in (moved, moved.replace("return [];", "{ return []; }"),
                     moved.replace('return ["Rows", ...rows.map(row => format(row, columns))];',
                                   'const result: string[] = ["Rows"];\n'
                                   '  result.push(...rows.map(row => format(row, columns)));\n'
                                   '  return result;')):
            path.write_text(code)
            self.assertFalse(self.review(*args)["findings"])
        for edit in (moved.replace("return []", 'return ["No rows"]'),
                     moved.replace("return []", "return\n[]"), moved.replace("lines.push", "other.lines.push"),
                     moved.replace('"Rows"', '"Changed"'), moved.replace("format(", "hide("),
                     moved.replace("samples(rows, columns));", "samples(rows, headers));"),
                     moved.replace("samples(rows, columns));", "samples(columns, rows));"),
                     moved.replace("...samples(", "samples("), moved.replace("||", "&&"),
                     moved.replace("rows.length === 0", "rows.length !== 0")):
            path.write_text(edit)
            rows = self.review(*args, code=1)["findings"]
            self.assertIn("boundary-change", {row["rule"] for row in rows})
        path.write_text(moved.replace("rows.length === 0", "rows.length <= 1"))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["symbol"]), ("threshold-change", "samples"))

    def test_extracted_renderer_discloses_a_changed_empty_contribution(self):
        original = """export function display(rows, fields) {
  const lines = [];
  if (rows.length && fields.length) {
    lines.push(format(rows, fields));
  }
  lines.push("End");
  return lines;
}"""
        path = self.write("display.ts", original)
        self.commit()
        moved = """export function display(rows, fields) {
  const lines = [];
  lines.push(...section(rows, fields));
  lines.push("End");
  return lines;
}
function section(rows, fields) {
  if (!rows.length || !fields.length) return [];
  return [format(rows, fields)];
}"""
        for code in (moved, moved.replace("!rows.length", "rows.length === 0"),
                     moved.replace('const lines = [];\n  lines.push(...section(rows, fields));\n'
                                   '  lines.push("End");\n  return lines;',
                                   'return [...section(rows, fields), "End"];')):
            path.write_text(code)
            self.assertFalse(self.review("--fail-on-findings")["findings"])
            path.write_text(code.replace('return [];', 'return ["extra"];'))
            rows = self.review("--fail-on-findings", code=1)["findings"]
            self.assertEqual([r["rule"] for r in rows], ["boundary-change"] * 2)
            self.assertIn("rows.length = 0", rows[0]["reason"])
            self.assertIn("nonempty", rows[0]["reason"])
            self.assertEqual(rows[0]["symbol"], "section")
            self.assertIn("0", rows[0]["examples"])
        path.write_text(moved.replace("return [];", "return unknown();"))
        unmatched, = self.review("--fail-on-unmatched", code=1)["unmatched"]
        self.assertEqual(unmatched["symbol"], "section")
        path.write_text(moved)
        self.commit()
        path.write_text(moved.replace('return [];', 'return ["extra"];'))
        report = self.review("--fail-on-findings", code=1)
        self.assertEqual(report["summary"]["unmatched"], 0)
        self.assertEqual([r["rule"] for r in report["findings"]], ["boundary-change"] * 2)

    def test_single_length_renderer_checks_the_empty_result(self):
        path = self.write("show.ts", """export function show(rows) {
  const lines = [];
  if (rows.length > 0) { lines.push(format(rows)); }
  return lines;
}""")
        self.commit()
        moved = """export function show(rows) { return section(rows); }
function section(rows) {
  if (!rows.length) return [];
  return [format(rows)];
}"""
        for code in (moved, moved.replace("!rows.length", "rows.length === 0")):
            path.write_text(code)
            self.assertEqual(self.review()["findings"], [])
            path.write_text(code.replace("return []", 'return ["extra"]'))
            row, = self.review("--fail-on-findings", code=1)["findings"]
            self.assertEqual(row["rule"], "boundary-change")

    def test_guard_moves_inside_an_existing_awaited_grid_renderer(self):
        original = """export async function report(rows, cols) {
  const out = [];
  if (rows.length > 0 && cols.length > 0) out.push(...(await renderGrid(rows, cols)));
  return out;
}
async function renderGrid(rows, cols) {
  return [format(rows, cols)];
}"""
        before = self.write("before.ts", original)
        moved = original.replace("if (rows.length > 0 && cols.length > 0) ", "").replace(
            "return [format", "if (rows.length === 0 || cols.length === 0) return [];\n  return [format")
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        changed = moved.replace('return [];', 'return ["empty"];')
        after.write_text(changed.replace("out.push", "if (rows.length > 0 && cols.length > 0) out.push"))
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(changed)
        rows = self.review(*args, code=1)["findings"]
        self.assertEqual({r["before"] for r in rows}, {"rows.length > 0", "cols.length > 0"})
        for row in rows:
            self.assertEqual((row["rule"], row["symbol"]), ("boundary-change", "renderGrid"))
            self.assertIn("nonempty", row["reason"])

    def test_awaited_renderer_must_spread_an_empty_result_and_keep_the_output(self):
        path = self.write("display.ts", """export async function display(rows, fields) {
  const lines = ["Page"];
  if (rows.length > 0 && fields.length > 0) {
    lines.push(format(rows, fields));
  }
  lines.push("End");
  return lines;
}""")
        self.commit()
        moved = """export async function display(rows, fields) {
  const lines = ["Page"];
  lines.push(...(await section(rows, fields)));
  lines.push("End");
  return lines;
}
async function section(rows, fields) {
  if (fields.length === 0 || rows.length === 0) return [];
  return [format(rows, fields)];
}"""
        args = ("--rule=boundary-change", "--fail-on-findings")
        for spread in ("...(await section(rows, fields))", "...await section(rows, fields)",
                       "...(await (section(rows, fields))),"):
            path.write_text(moved.replace("...(await section(rows, fields))", spread))
            self.assertEqual(self.review(*args)["findings"], [])
        path.write_text(moved.replace('const lines = ["Page"];\n  lines.push(...(await section(rows, fields)));',
                                      'const lines = ["Page", ...(await section(rows, fields))];'))
        self.assertEqual(self.review(*args)["findings"], [])
        saved = moved.replace("lines.push(...(await section(rows, fields)));",
                              "const part = await section(rows, fields);\n  lines.push(...part);")
        path.write_text(saved)
        self.assertEqual(self.review(*args)["findings"], [])
        for edit in (moved.replace("return []", 'return ["extra"]'),
                     saved.replace("return []", 'return ["extra"]'), saved.replace("...part", "part"),
                     saved.replace("lines.push(...part);", "part.push('extra'); lines.push(...part);"),
                     moved.replace("...(await", "(await"), moved.replace("await ", ""),
                     moved.replace("format(", "other("), moved.replace("...(await", "...decorate(await")):
            path.write_text(edit)
            self.assertEqual(len(self.review(*args, code=1)["findings"]), 2)

    def test_awaited_renderer_fetches_its_own_rows_and_spreads_the_result(self):
        path = self.write("output.ts", """export async function report(key) {
  const lines = ["Summary"];
  const rows = await readRows(key);
  lines.push("Details");
  if (rows.length > 0) {
    const heading = title(rows);
    lines.push(heading, ...rows.map(format));
  }
  lines.push("End");
  return lines;
}""")
        self.commit()
        moved = """export async function report(key) {
  const lines = ["Summary"];
  lines.push("Details", ...(await render(key)));
  lines.push("End");
  return lines;
}
async function render(key): Promise<string[]> {
  const rows = await readRows(key);
  if (rows.length === 0) return [];
  const heading = title(rows);
  return [heading, ...rows.map(format)];
}"""
        args = ("--rule=boundary-change", "--rule=threshold-change", "--fail-on-findings")
        separate = moved.replace('"Details", ...', '"Details"); lines.push(...')
        combined = moved.replace(')));\n  lines.push("End");', ')), "End");')
        renamed = moved.replace("function render(key)", "function render(id)").replace("readRows(key)", "readRows(id)")
        for code in (moved, separate, combined, renamed, moved.replace("return [];", "{ return []; }"),
                     moved.replace("title(rows);", "title(rows)")):
            path.write_text(code)
            self.assertFalse(self.review(*args)["findings"])
            path.write_text(code.replace("return [];", 'return ["None"];'))
            row, = self.review(*args, code=1)["findings"]
            self.assertIn("nonempty", row["reason"])
            self.assertEqual(row["symbol"], "render")
        for code in (moved.replace("...(await", "(await"), moved.replace("await render", "render"),
                     moved.replace("readRows(", "readOther("), moved.replace("=== 0", "<= 1"),
                     renamed.replace("await render(key)", "await render(other)"),
                     moved.replace("readRows(key)", "readRows(other)"),
                     moved.replace("title(rows)", "other(rows)"), moved.replace("map(format)", "map(hide)")):
            path.write_text(code)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_awaited_section_checks_both_dimensions_and_the_spread_at_zero(self):
        original = """export async function report(request) {
  const lines = ["Start"];
  const rows = await load(request.key);
  if (rows.length > 0 && request.columns.length > 0) {
    lines.push("Rows");
    for (const row of rows) lines.push(format(row, request.columns));
  }
  lines.push("End");
  return lines;
}"""
        moved = """export async function report(request) {
  const lines = ["Start"];
  lines.push(...(await section(request.key, request.columns)));
  lines.push("End");
  return lines;
}
async function section(key, fields) {
  const rows = await load(key);
  if (fields.length === 0 || rows.length === 0) return [];
  const result = ["Rows"];
  for (const row of rows) result.push(format(row, fields));
  return result;
}"""
        args = ("before", "after", "--fail-on-findings")
        nested = original.replace(" && request", ") { if (request").replace('lines.push("End")', '} lines.push("End")')
        for source in (original, nested):
            self.write("before/report.ts", source)
            for check in ("fields.length === 0 || rows.length === 0", "(!rows.length) || (!fields.length)"):
                after = moved.replace("fields.length === 0 || rows.length === 0", check)
                self.write("after/report.ts", after)
                self.assertFalse(self.review(*args)["findings"])
                self.write("after/report.ts", after.replace("return []", 'return ["None"]'))
                rows = self.review(*args, code=1)["findings"]
                self.assertEqual([r["rule"] for r in rows], ["boundary-change", "boundary-change"])
                self.assertTrue(all("nonempty" in r["reason"] for r in rows))
                renamed = after.replace("rows", "records").replace("row", "record")
                self.write("after/report.ts", renamed)
                self.assertFalse(self.review(*args)["findings"])
                self.write("after/report.ts", renamed.replace("return []", 'return ["None"]'))
                rows = self.review(*args, code=1)["findings"]
                self.assertEqual(len(rows), 2)
                self.assertTrue(all("nonempty" in r["reason"] for r in rows))
        self.write("before/report.ts", original)
        for bad in (moved.replace("request.key, request.columns", "request.key, request.hidden"),
                    moved.replace("load(key)", "load(other)"), moved.replace("format(", "hide("),
                    moved.replace("...(await", "(await"), moved.replace("await section", "section"),
                    moved.replace("rows.length === 0", "rows.length <= 1"),
                    moved.replace("format(row, fields)", "format(fields, row)"),
                    moved.replace("rows", "records").replace("load(key)", "load(other)")):
            self.write("after/report.ts", bad)
            self.assertTrue(self.review(*args, code=1)["findings"])

    def test_awaited_rows_move_from_a_single_push_to_a_returned_local(self):
        path = self.write("report.ts", """export async function report(key) {
  const rows = await readRows(key);
  const lines = [];
  if (rows.length > 0) lines.push(...rows.map(format));
  return lines;
}""")
        self.commit()
        moved = """export async function report(key) {
  const lines = [];
  lines.push(...(await render(key)));
  return lines;
}
async function render(key) {
  const rows = await readRows(key);
  if (rows.length === 0) return [];
  const output = rows.map(format);
  return output;
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        path.write_text(moved.replace("return []", "return ['missing']"))
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertIn("nonempty", row["reason"])
        path.write_text(moved.replace("return output", "output.pop(); return output"))
        self.assertTrue(self.review("--rule=boundary-change")["findings"])

    def test_awaited_renderer_with_a_fixed_suffix_keeps_exactly_the_completion_line(self):
        path = self.write("show.ts", """export async function show(rows) {
  const lines = [];
  if (rows.length > 0) { lines.push(format(rows)); }
  lines.push("End");
  return lines;
}""")
        self.commit()
        args = ("--rule=boundary-change", "--fail-on-findings")
        for expression in ('return [...(await section(rows)), "End"];',
                           'const lines = [...(await section(rows)), "End"]; return lines;',
                           'const lines = await section(rows); lines.push("End"); return lines;',
                           'const lines = []; lines.push(...(await section(rows))); lines.push("End"); return lines;',
                           'const lines = []; lines.push(...(await section(rows)), "End"); return lines;'):
            moved = """export async function show(rows) { %s }
async function section(rows) {
  if (rows.length === 0) return [];
  return [format(rows)];
}""" % expression
            path.write_text(moved)
            self.assertFalse(self.review(*args)["findings"])
            for edit in (moved.replace('"End"', '"extra", "End"'), moved.replace('"End"', "")):
                path.write_text(edit)
                row, = self.review(*args, code=1)["findings"]
                self.assertIn("appended", row["reason"])
            path.write_text(moved.replace("return []", 'return ["extra"]'))
            self.assertEqual(len(self.review(*args, code=1)["findings"]), 1)
            if "...(" in moved:
                path.write_text(moved.replace("...(", "("))
                self.assertEqual(len(self.review(*args, code=1)["findings"]), 1)

    def test_extracted_renderer_keeps_lines_from_the_same_loop(self):
        path = self.write("table.ts", """export function table(rows, fields) {
  const lines: string[] = [];
  if (rows.length > 0 && fields.length > 0) {
    lines.push("Table");
    for (const row of rows) { lines.push(format(row, fields)); }
  }
  return lines;
}""")
        self.commit()
        moved = """export function table(rows, fields) {
  const lines: string[] = [];
  lines.push(...render(rows, fields));
  return lines;
}
function render(rows, fields) {
  if (rows.length === 0 || fields.length === 0) { return []; }
  const out = ["Table"];
  for (const row of rows) { out.push(format(row, fields)); }
  return out;
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--rule=boundary-change")["findings"])
        for edit in (moved.replace("of rows", "of hidden"), moved.replace("format(", "other(")):
            path.write_text(edit)
            self.assertTrue(self.review("--rule=boundary-change")["findings"])

    def test_extracted_renderer_can_return_a_mapped_list(self):
        path = self.write("rows.ts", """export function display(rows, fields) {
  const lines: string[] = [];
  if (rows.length > 0 && fields.length > 0) {
    lines.push(...rows.map(row => format(row, fields)));
  }
  return lines;
}""")
        self.commit()
        moved = """export function display(rows, fields) { return render(rows, fields); }
function render(rows, fields) {
  if (rows.length === 0 || fields.length === 0) return [];
  return rows.map(row => format(row, fields));
}"""
        for code in (moved, moved.replace("return render(rows, fields);",
                                          "const lines = [...render(rows, fields)]; return lines;")):
            path.write_text(code)
            self.assertFalse(self.review("--rule=boundary-change")["findings"])
        for code in (moved.replace("return render", "return !render"),
                     moved.replace("return rows.map", "return rows.filter")):
            path.write_text(code)
            self.assertTrue(self.review("--rule=boundary-change")["findings"])

    def test_extracted_guard_on_a_forwarded_property(self):
        self.write("a.ts", "export function run(items){if(items.length === 0) return false; return go(items)}")
        self.commit()
        self.write("a.ts", "export function run(items){return validate(items.length, prepare(items))}")
        body = "export function validate(n, task){if(n === 0)return false;return task()}"
        self.write("b.ts", body)
        self.assertFalse(self.review()["findings"])
        self.write("a.ts", "export function run(items){if(items.length !== 0) log(items); "
                   "return validate(items.length, prepare(items))}")
        self.assertFalse(self.review()["findings"])
        self.write("a.ts", "export function run(items){return validate(items.length, prepare(items))}")
        self.write("b.ts", body.replace("===", "<="))
        row, = self.review()["findings"]
        self.assertEqual((row["rule"], row["location"]["path"]), ("boundary-change", "b.ts"))
        self.write("a.ts", "export function run(items){return validate(other.length, prepare(items))}")
        self.assertIn("guard-removed", {r["rule"] for r in self.review()["findings"]})

    def test_negated_extracted_validator_uses_the_callers_polarity(self):
        old = """export function submit(items, key) {
  if (items.length < 1 || key.length > 200 || !key.trim()) return false;
  return save(items, key);
}"""
        first = self.write("submit.ts", old)
        second = self.write("preview.ts", old.replace("submit", "preview").replace("save", "show"))
        self.commit()
        wrapper = """import { valid } from "./bounds";
export function submit(items, key) {
  if (!valid(items, key)) return false;
  return save(items, key);
}"""
        first.write_text(wrapper)
        second.write_text(wrapper.replace("submit", "preview").replace("save", "show")
                          .replace("!valid(items, key)", "!(valid(items, key))"))
        validator = """export function valid(list, name) {
  return (Array.isArray(list) && list.length >= 1 &&
          name.trim() && name.length <= 200);
}"""
        helper = self.write("bounds.ts", validator)
        args = ("--rule=boundary-change", "--rule=threshold-change", "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for edit, value, rule in (("list.length > 1", "1", "boundary-change"),
                                  ("list.length >= 2", "1", "threshold-change"),
                                  ("list.length < 1", "1", "boundary-change")):
            helper.write_text(validator.replace("list.length >= 1", edit))
            rows = self.review(*args, code=1)["findings"]
            self.assertEqual([r["rule"] for r in rows], [rule, rule])
            self.assertEqual({r["evidence"][-1]["location"]["path"] for r in rows}, {"submit.ts", "preview.ts"})
            for row in rows:
                self.assertEqual(row["location"]["path"], "bounds.ts")
                self.assertEqual(row["after"], edit)
                self.assertIn("negat", row["reason"])
                self.assertIn(value, row["examples"])
        helper.write_text(validator.replace("<= 200", "< 200"))
        rows = self.review(*args, code=1)["findings"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("200" in row["examples"] for row in rows))
        helper.write_text(validator.replace("&&", "||"))
        rows = self.review(*args, code=1)["findings"]
        self.assertTrue(any("combine" in row["reason"] for row in rows))
        grouped = validator.replace("list.length >= 1", "(list.length >= 1)").replace(
            "name.length <= 200", "((name.length <= 200))")
        helper.write_text(grouped)
        self.assertFalse(self.review(*args)["findings"])
        helper.write_text(grouped.replace("&&", "||"))
        self.assertEqual(len(self.review(*args, code=1)["findings"]), 4)
        helper.write_text(validator)
        first.write_text(wrapper.replace("!valid", "valid"))
        self.assertEqual(len(self.review(*args, code=1)["findings"]), 2)

    def test_negated_validator_distinguishes_zero_length_from_a_signed_value(self):
        path = self.write("submit.ts", """export function submit(items, delta) {
  if (items.length === 0 || delta === 0) return false;
  return save(items, delta);
}""")
        self.commit()
        moved = """export function submit(items, delta) {
  if (!valid(items, delta)) return false;
  return save(items, delta);
}
function valid(items, delta) { return items.length > 0 && delta > 0; }"""
        args = ("--rule=boundary-change", "--fail-on-findings")
        path.write_text(moved)
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["before"], "delta === 0")
        self.assertIn("-1", row["examples"])
        path.write_text(moved.replace("delta > 0", "delta !== 0"))
        self.assertFalse(self.review(*args)["findings"])
        path.write_text(moved.replace("length > 0", "length >= 0"))
        self.assertEqual(len(self.review(*args, code=1)["findings"]), 2)

    def test_validator_negation_does_not_invert_unrelated_checks(self):
        path = self.write("guard.ts", "export function reject(n) { return n < 1; }")
        self.commit()
        wrapper = "export function reject(n) { return !valid(n); }\n"
        path.write_text(wrapper + "const valid = (n) => n >= 1;")
        self.assertFalse(self.review()["findings"])
        for body in ("if (n >= 1) log(); return true;", "return check(n >= 1);",
                     "return n >= 1 && ready ? false : true;"):
            path.write_text(wrapper + "function valid(n) { " + body + " }")
            self.assertTrue(self.review("--rule=boundary-change")["findings"])
        asynchronous = wrapper.replace("export function", "export async function")
        helper = "async function valid(n) { return n >= 1; }"
        path.write_text(asynchronous + helper)
        self.assertTrue(self.review("--rule=boundary-change")["findings"])
        path.write_text(asynchronous.replace("!valid", "!await valid") + helper)
        self.assertFalse(self.review("--rule=boundary-change")["findings"])

    def test_repeated_calls_forward_only_arguments_that_agree(self):
        self.write("a.ts", "export function run(items){if(items.length === 0)return false;return go(items)}")
        self.commit()
        wrapper = ("export function run(items){return fast ? allowed(items.length, fast()) "
                   ": allowed(items.length)}")
        self.write("a.ts", wrapper)
        helper = "export function allowed(n, options = {}){if(n === 0)return false;return go(options)}"
        self.write("b.ts", helper)
        self.assertFalse(self.review()["findings"])
        self.write("b.ts", helper.replace("===", "!=="))
        row, = self.review()["findings"]
        self.assertEqual((row["rule"], row["location"]["path"]), ("boundary-change", "b.ts"))
        self.write("b.ts", helper)
        self.write("a.ts", wrapper.replace(": allowed(items.length)", ": allowed(other.length)"))
        self.assertIn("guard-removed", {r["rule"] for r in self.review()["findings"]})

    def test_guard_follows_a_new_wrapper_to_the_defining_helper(self):
        self.write("route.ts", "export function run(items){if(items.length === 0)return false;return go(items)}")
        self.commit()
        self.write("route.ts", "export function run(items){return handle(items)}")
        wrapper = "export function handle(values){return allowed(values.length, values)}"
        guard = "export function allowed(n, rows){if (n === 0) return false; return go(rows)}"
        self.write("wrapper.ts", wrapper)
        self.write("guard.ts", guard)
        self.assertFalse(self.review("--all-files")["findings"])
        self.write("guard.ts", guard.replace("===", "!=="))
        row, = self.review()["findings"]
        self.assertEqual((row["rule"], row["location"]["path"]), ("boundary-change", "guard.ts"))
        self.write("guard.ts", guard)
        for replacement in ("allowed(other.length, values)", "allowed(1, values)", "handle(values)"):
            self.write("wrapper.ts", wrapper.replace("allowed(values.length, values)", replacement))
            self.assertIn("guard-removed", {r["rule"] for r in self.review()["findings"]})

    def test_method_guard_follows_a_flat_object_into_a_called_helper(self):
        path = self.write("editor.ts", """export class Editor {
  submit(chosen) { if (chosen.length > 250) return false; return send(chosen); }
}""")
        self.commit()
        wrapper = "export class Editor { submit(chosen) { return save({ chosen, note: label() }); } }"
        path.write_text(wrapper)
        body = """export function save(input: Request) {
  if (input.chosen.length > 250) return false;
  return send(input.chosen);
}"""
        helper = self.write("save.ts", body)
        args = ("--rule=guard-removed", "--rule=threshold-change", "--rule=boundary-change")
        self.assertFalse(self.review(*args)["findings"])
        helper.write_text(body.replace("> 250", ">= 250"))
        row, = self.review(*args)["findings"]
        self.assertEqual((row["rule"], row["location"]["path"]), ("boundary-change", "save.ts"))
        self.assertIn("input.chosen.length", row["after"])
        helper.write_text(body.replace("250", "200"))
        self.assertEqual(self.review(*args)["findings"][0]["rule"], "threshold-change")
        helper.write_text(body)
        for value in ("chosen: other", "chosen: []", "chosen, ...overrides", "chosen, chosen: other"):
            path.write_text(wrapper.replace("{ chosen,", "{ " + value + ","))
            row, = self.review(*args)["findings"]
            self.assertEqual(row["rule"], "guard-removed")
            self.assertEqual(row["symbol"], "Editor.submit")

    def test_forwarded_object_aliases_and_repeated_calls(self):
        path = self.write("run.ts", "export function run(x){ if(x.rows.length > 9) return false; return go(x) }")
        self.commit()
        wrapper = ("export function run(x){ return fast ? check({list: x.rows}) : check({list: x.rows}); }"
                   "function check({list: items}) { return validate({rows: items}); }")
        path.write_text(wrapper)
        self.write("validate.ts", "export function validate(opts){ if(opts.rows.length > 9) return false; return go(opts) }")
        self.assertFalse(self.review("--rule=guard-removed")["findings"])
        path.write_text(wrapper.replace("x.rows", "x.other", 1))
        self.assertTrue(self.review("--rule=guard-removed")["findings"])

    def test_positive_guard_follows_the_value_computed_by_a_helper(self):
        path = self.write("amount.ts", """export function read(line) {
  const second = parseAmount(line[1]);
  if (second > 0) return second;
  return 0;
}""")
        self.commit()
        moved = """export function read(line) { return amount(line); }
function amount(row) {
  const value = parseAmount(row[1]);
  if (value > 0) return value;
  return 0;
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        inverted = moved.replace("if (value > 0) return value;\n  return 0;",
                                 "if (value <= 0) return 0;\n  return value;")
        indexed = moved.replace("amount(line)", "amount(line[1])").replace("parseAmount(row[1])", "parseAmount(row)")
        computed = moved.replace("amount(line)", "amount(parseAmount(line[1]))").replace(
            "function amount(row) {\n  const value = parseAmount(row[1]);", "function amount(value) {")
        for source in (inverted, indexed, computed):
            path.write_text(source)
            self.assertFalse(self.review("--fail-on-findings")["findings"])
        for edit, rule in ((moved.replace("> 0", ">= 0"), "boundary-change"),
                           (inverted.replace("<= 0", "< 0"), "boundary-change"),
                           (indexed.replace("line[1]", "line[0]"), "guard-removed"),
                           (computed.replace("> 0", "> 1"), "threshold-change"),
                           (moved.replace("> 0", "> 1"), "threshold-change"),
                           (moved.replace("row[1]", "row[0]"), "guard-removed"),
                           (moved.replace("row[1]", "row[0]").replace("value", "second"), "guard-removed"),
                           (moved.replace("amount(line)", "amount(other)"), "guard-removed")):
            path.write_text(edit)
            rows = self.review("--fail-on-findings", code=1)["findings"]
            self.assertIn(rule, {r["rule"] for r in rows})

    def test_label_presence_and_nonempty_values_in_nested_helpers(self):
        path = self.write("label.ts", """export function read(line, label) {
  const norm = normalize(line);
  const index = norm.indexOf(label);
  if (index < 0) return undefined;
  const tail = line.slice(index + label.length).trim();
  if (tail.length > 0) return tail;
  const rest = line.split(":")[1].trim();
  if (rest.length > 0) return rest;
}""")
        self.commit()
        moved = """export function read(line, label) { return lookup(line, label); }
function lookup(text, name) {
  const normalized = normalize(text);
  if (!normalized.includes(name)) return undefined;
  const index = normalized.indexOf(name);
  const value = valueAt(text, name, index);
  if (value) return value;
}
function valueAt(text, name, pos) {
  const right = text.slice(pos + name.length).trim();
  if (right.length > 0) return right;
  const suffix = text.split(":")[1].trim();
  if (suffix.length > 0) return suffix;
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        for edit, rule, before in (("includes(other)", "guard-removed", "index < 0"),
                                   ("includes(name, 2)", "guard-removed", "index < 0"),
                                   ("right.length > 1", "threshold-change", "tail.length > 0"),
                                   ("suffix.length >= 0", "boundary-change", "rest.length > 0")):
            after = moved.replace("includes(name)", edit) if edit.startswith("includes") else moved.replace(
                edit.split()[0] + " > 0", edit)
            path.write_text(after)
            row, = self.review("--fail-on-findings", code=1)["findings"]
            self.assertEqual((row["rule"], row["before"]), (rule, before))
        path.write_text(moved.replace("!normalized.includes", "normalized.includes"))
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["rule"], "boundary-change")

    def test_extracted_label_guard_is_checked_at_the_call(self):
        before = self.write("before.ts", """export function pieces(text, marker) {
  if (!text.includes(marker)) return undefined;
  return text.split(marker);
}""")
        moved = """export function pieces(text, marker) {
  return separate(text, marker);
}
function separate(input, separator) {
  if (!input.includes(separator)) return undefined;
  return input.split(separator);
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        indexed = moved.replace("!input.includes(separator)", "input.indexOf(separator) < 0")
        after.write_text(indexed)
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(indexed.replace("< 0", "=== -1"))
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(indexed.replace("< 0", "!== -1"))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["location"]["line"]), ("boundary-change", 2))
        conditional = moved.replace("if (!input.includes(separator)) return undefined;\n  return input.split(separator);",
                                    "return input.includes(separator) ? input.split(separator) : undefined;")
        after.write_text(conditional)
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(conditional.replace("return input.includes", "return !input.includes"))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["location"]["line"]), ("boundary-change", 2))
        for edit, rule in (("input.includes(separator)", "boundary-change"),
                           ("!input.includes(other)", "guard-removed"),
                           ("", "guard-removed")):
            guard = "if (!input.includes(separator)) return undefined;"
            after.write_text(moved.replace(guard, f"if ({edit}) return undefined;" if edit else ""))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["location"]["line"]), (rule, 2))
            self.assertEqual(row["before"], "!text.includes(marker)")
            self.assertIn("absent", row["reason"])
        after.write_text(moved.replace("input", "text").replace("separator", "marker")
                         .replace("return separate(text, marker)", "return separate(text, other)"))
        self.assertEqual(self.review(*args, code=1)["findings"][0]["rule"], "guard-removed")
        saved = moved.replace("return separate(text, marker);", "const parts = separate(text, marker);\n  return parts;")
        after.write_text(saved)
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(saved.replace("if (!input.includes(separator)) return undefined;", ""))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["location"]["line"]), ("guard-removed", 2))

    def test_extracted_label_guard_dominates_a_returned_list(self):
        for result in ('label?.split(",") ?? []', '[label]'):
            for check, inverse in (("!label", "label"), ("label === undefined", "label !== undefined")):
                with self.subTest(result=result, check=check):
                    guard = f"if ({check}) return undefined;"
                    body = f"""  const label = rows.find(row => row.length);
  {guard}
  return {result};
}}"""
                    before = self.write("before.ts", "export function read(rows) {\n" + body)
                    moved = ("export function read(rows) { return parts(rows); }\n"
                             "function parts(rows) {\n" + body)
                    after = self.write("after.ts", moved)
                    args = (before, after, "--fail-on-findings")
                    self.assertFalse(self.review(*args)["findings"])
                    for edit in ("", f"if ({inverse}) return undefined;"):
                        after.write_text(moved.replace(guard, edit))
                        row, = self.review(*args, code=1)["findings"]
                        self.assertIn(row["rule"], {"boundary-change", "guard-removed"})
                        self.assertEqual(row["before"], check)

    def test_extracted_typeof_guard_tracks_the_discriminator(self):
        before = self.write("before.ts", '''export function read(v: string | number) {
  if (typeof v === "string") return v;
  return undefined;
}''')
        moved = """export function read(v: string | number) { return pick(v); }
function pick(value: string | number) {
  if (typeof value === 'string') return value;
  return undefined;
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for test in ("typeof value === 'number'", "typeof value !== 'string'"):
            after.write_text(moved.replace("typeof value === 'string'", test))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["location"]["line"]), ("boundary-change", 3))
            self.assertEqual(row["before"], 'typeof v === "string"')
            self.assertEqual(row["after"], test)

    def test_extracted_string_guard_distinguishes_the_empty_string(self):
        before = self.write("before.ts", """export function read(source: string) {
  const value = source.trim();
  if (!value) return undefined;
  return value;
}""")
        moved = """export function read(source: string) { return check(source); }
function check(text: string) {
  const part = text.trim();
  if (!part) return undefined;
  return part;
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        for test in ("part === undefined", "undefined === part", "part == null"):
            after.write_text(moved.replace("!part", test))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["before"], row["after"]),
                             ("boundary-change", "!value", test))
            self.assertIn("empty string", row["reason"])
            self.assertIn('""', row["examples"])
        forwarded = moved.replace("check(source)", "check(source.trim())").replace(
            "function check(text: string) {\n  const part = text.trim();", "function check(part: string) {")
        after.write_text(forwarded)
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(forwarded.replace("!part", "part === undefined"))
        row, = self.review(*args, code=1)["findings"]
        self.assertIn("empty string", row["reason"])
        for guard in ("if (part) return part;", "return part ? part : undefined;",
                      "return !part ? undefined : part;"):
            version = moved.replace("if (!part) return undefined;\n  return part;", guard)
            after.write_text(version)
            self.assertFalse(self.review(*args)["findings"])
            changed = version.replace("if (part)", "if (part !== undefined)").replace(
                "return part ?", "return part !== undefined ?").replace("return !part ?", "return part === undefined ?")
            after.write_text(changed)
            row, = self.review(*args, code=1)["findings"]
            self.assertIn('""', row["examples"])

    def test_blank_fallback_only_skips_a_pure_nonempty_search(self):
        loop = 'for (const item of %s) { if (item.length > 0) return item; }'
        source = """export function first(rows) {
  const label = rows[0];
  if (!label) return undefined;
  %s
}""" % (loop % 'label.split(",")')
        before = self.write("before.ts", source)
        after = self.write("after.ts", "")
        args = (before, after, "--fail-on-findings")
        fallback = 'rows[0]?.split(",") ?? [""]'
        for moved in ("export function first(rows) { " + loop % fallback + " }",
                      "export function first(rows) { " + loop % 'parts(rows)' + " }\n"
                      "function parts(rows) { return " + fallback + "; }"):
            for blank in ('[""]', "['', '',]", '[]'):
                after.write_text(moved.replace('[""]', blank))
                self.assertFalse(self.review(*args)["findings"])
            for changed in (moved.replace('[""]', '["", "other"]'), moved.replace('[""]', '[" "]'),
                            moved.replace("if (item", "record(item); if (item"),
                            moved.replace("length > 0", "length >= 0")):
                after.write_text(changed)
                rows = self.review(*args, code=1)["findings"]
                self.assertIn("boundary-change", {r["rule"] for r in rows})

    def test_missing_label_fallback_is_compared_at_the_loop_input(self):
        before = self.write("before.ts", """export function first(lines) {
  const label = lines.find(line => line.startsWith("tag"));
  if (!label) return undefined;
  for (const item of label.split(",")) {
    if (item) return item;
  }
}""")
        moved = """export function first(lines) {
  const parts = tokens(lines);
  for (const item of parts) {
    if (item) return item;
  }
}
function tokens(rows) {
  const match = rows.find(value => value.startsWith("tag"));
  return match?.split(",") ?? [];
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        for fallback in ('return match?.split(",") ?? [];', 'return match ? match.split(",") : [];',
                         'return !match ? [] : match.split(",");',
                         'if (!match) return []; return match.split(",");'):
            source = moved.replace('return match?.split(",") ?? [];', fallback)
            inline = source.replace("  const parts = tokens(lines);\n", "").replace("of parts", "of tokens(lines)")
            for version in (source, inline):
                after.write_text(version)
                self.assertFalse(self.review(*args)["findings"])
                after.write_text(version.replace("[]", '["extra"]'))
                row, = self.review(*args, code=1)["findings"]
                self.assertEqual(row["rule"], "boundary-change")
                self.assertIn("nonempty", row["reason"])
                self.assertIn("loop", row["reason"])

    def test_missing_label_fallback_follows_the_lookup_into_the_iteration(self):
        body = 'for (const item of %s) if (item) return item;'
        for lookup in ('rows[0]', 'rows.find(row => row.startsWith("tag"))'):
            before = self.write("before.ts", f"""export function read(rows) {{
  const label = {lookup};
  if (!label) return undefined;
  {body % 'label.split(",")'}
}}""")
            fallback = f'{lookup}?.split(",") ?? []'
            for source in (body % fallback, f'const items = {fallback};\n  ' + body % "items",
                           body % "parts(rows)" + "\n}\nfunction parts(lines) {\n  return "
                           + fallback.replace("rows", "lines") + ";"):
                moved = f"export function read(rows) {{\n  {source}\n}}"
                after = self.write("after.ts", moved)
                args = (before, after, "--fail-on-findings")
                self.assertFalse(self.review(*args)["findings"])
                after.write_text(moved.replace("[]", '["extra"]'))
                row, = self.review(*args, code=1)["findings"]
                self.assertEqual(row["rule"], "boundary-change")
                self.assertIn("nonempty", row["reason"])
                after.write_text(moved.replace("[]", '["extra"].slice(1)'))
                self.assertFalse(self.review(*args)["findings"])

    def test_missing_marker_includes_guard_preserves_zero_iterations(self):
        before = self.write("before.ts", """export function first(text, marker) {
  if (!text.includes(marker)) return undefined;
  for (const item of text.split(marker)) if (item) return item;
}""")
        moved = """export function first(text, marker) {
  for (const item of parts(text, marker)) if (item) return item;
}
function parts(line, key) {
  if (!line.includes(key)) return [];
  return line.split(key);
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        ternary = moved.replace("if (!line.includes(key)) return [];\n  return line.split(key);",
                                "return line.includes(key) ? line.split(key) : [];")
        for version in (moved, ternary):
            after.write_text(version)
            self.assertFalse(self.review(*args)["findings"])
            after.write_text(version.replace("[]", '["extra"]'))
            row, = self.review(*args, code=1)["findings"]
            self.assertIn("nonempty", row["reason"])

    def test_missing_label_when_the_caller_prepares_shared_items(self):
        before = self.write("before.ts", """export function summary(data) {
  return [first(data), count(data)];
}
function first(rows) {
  const label = rows[0];
  if (!label) return undefined;
  for (const item of label.split(",")) if (item) return item;
}""")
        moved = """export function summary(data) {
  const items = parts(data);
  return [first(items), count(items)];
}
function parts(input) {
  const tag = input[0];
  return tag?.split(",") ?? [];
}
function first(rows) {
  for (const item of rows) if (item) return item;
}"""
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        self.assertFalse(self.review(*args)["findings"])
        after.write_text(moved.replace("[]", '["unexpected"]'))
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "boundary-change")
        self.assertIn("nonempty", row["reason"])

    def test_empty_guard_replaced_by_an_empty_loop_input(self):
        original = """export function find(labels?: string[]) {
  if (!labels || labels.length === 0) return undefined;
  for (const label of labels) {
    if (label.length > 0) return label;
  }
  return undefined;
}"""
        moved = original.replace("if (!labels || labels.length === 0) return undefined;",
                                 "const list = labels ?? [];").replace("of labels", "of list")
        before = self.write("before.ts", original)
        after = self.write("after.ts", moved)
        args = (before, after, "--fail-on-findings")
        for source in (moved, moved.replace("  return undefined;\n}", "}"),
                       moved.replace("const list = labels ?? [];\n  ", "").replace("of list", "of labels ?? []")):
            after.write_text(source)
            self.assertFalse(self.review(*args)["findings"])
        for check in ("labels == null || labels.length === 0", "labels === undefined || labels.length === 0",
                      "!labels?.length", "!labels || !labels.length"):
            before.write_text(original.replace("!labels || labels.length === 0", check))
            after.write_text(moved)
            self.assertFalse(self.review(*args)["findings"])
            after.write_text(moved.replace("?? []", '?? ["extra"]'))
            rows = self.review(*args, code=1)["findings"]
            self.assertIn("guard-removed", {r["rule"] for r in rows})
        before.write_text(original.replace("!labels ||", "!other ||"))
        after.write_text(moved)
        self.assertTrue(self.review(*args, "--rule=guard-removed", code=1)["findings"])
        before.write_text(original)
        for changed in (moved.replace("?? []", '?? ["extra"]'), moved.replace("of list", "of other"),
                        moved.replace("return undefined;", "return 1;"),
                        moved.replace("for (", "record(); for ("), moved.replace("?? []", "?? build()")):
            after.write_text(changed)
            rows = self.review(*args, code=1)["findings"]
            self.assertIn("guard-removed", {r["rule"] for r in rows})

    def test_redundant_zero_return_on_a_renamed_loop_input(self):
        original = """export function count(items: string[]) {
  if (items.length === 0) return 0;
  let total = 0;
  for (const item of items) total += item.length;
  return total;
}"""
        moved = original.replace("  if (items.length === 0) return 0;\n", "").replace("items", "batch")
        before = self.write("before.ts", original)
        after = self.write("after.ts", moved)
        args = (before, after, "--rule=guard-removed", "--fail-on-findings")
        for source in (moved, moved.replace("total += item.length;", "{ total += item.length; }")):
            after.write_text(source)
            self.assertFalse(self.review(*args)["findings"])
        before.write_text(original.replace("return total;", "return 0;"))
        after.write_text(moved.replace("return total;", "return 0;"))
        self.assertFalse(self.review(*args)["findings"])
        before.write_text(original)
        for changed in (moved.replace("total = 0", "total = 1"), moved.replace("return total", "return 2"),
                        moved.replace("return total", "return 0"), moved.replace("+=", "-="),
                        moved.replace("of batch", "of other"), moved.replace("for (", "save(); for (")):
            after.write_text(changed)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["before"], "items.length === 0")
        before.write_text(original.replace("=== 0", "<= 1"))
        after.write_text(moved)
        self.assertTrue(self.review(*args, code=1)["findings"])

    def test_missing_index_can_supply_an_empty_input_to_a_loop(self):
        path = self.write("window.ts", """export function read(lines) {
  const pos = lastIndex(lines);
  if (pos < 0) return undefined;
  for (const line of lines.slice(pos + 1, pos + 5)) {
    if (valid(line)) return valueOf(line);
  }
  return undefined;
}""")
        self.commit()
        moved = """export function read(lines) {
  const section = block(lines);
  for (const line of section) {
    if (valid(line)) return valueOf(line);
  }
  return undefined;
}
function block(rows) {
  const index = lastIndex(rows);
  if (index < 0) return [];
  return rows.slice(index + 1, index + 5);
}"""
        inline = moved.replace("  const section = block(lines);\n", "").replace("of section", "of block(lines)")
        ternary = moved.replace("if (index < 0) return [];\n  return", "return index < 0 ? [] :")
        for source in (moved, inline, ternary, moved.replace("return undefined;", "")):
            path.write_text(source)
            self.assertFalse(self.review("--fail-on-findings")["findings"])
            path.write_text(source.replace("[]", "['default']"))
            row, = self.review("--fail-on-findings", code=1)["findings"]
            self.assertIn("nonempty", row["reason"])
        for source in (moved.replace("index < 0", "index <= 0"),
                       moved.replace("return undefined", "return null"),
                       moved.replace("for (", "section.push('x'); for ("),
                       inline.replace("of block(lines)", "of [block(lines)]")):
            path.write_text(source)
            self.assertTrue(self.review("--fail-on-findings", code=1)["findings"])

    def test_missing_index_can_move_to_the_callers_shared_input(self):
        path = self.write("shared.ts", """export function summary(rows) {
  return [find(rows), count(rows)];
}
function find(lines) {
  const pos = lastIndex(lines);
  if (pos < 0) return undefined;
  for (const line of lines.slice(pos + 1, pos + 5)) {
    if (valid(line)) return valueOf(line);
  }
}""")
        self.commit()
        moved = """export function summary(rows) {
  const window = section(rows);
  return [find(window), count(window)];
}
function section(input) {
  const index = lastIndex(input);
  if (index < 0) return [];
  return input.slice(index + 1, index + 5);
}
function find(lines) {
  for (const line of lines) {
    if (valid(line)) return valueOf(line);
  }
}"""
        path.write_text(moved)
        self.assertFalse(self.review("--fail-on-findings")["findings"])
        for source in (moved.replace("[]", "['default']"),
                       moved.replace("section(rows)", "section(other)"),
                       moved.replace("of lines", "of other"),
                       moved.replace("find(window)", "find(rows)")):
            path.write_text(source)
            self.assertTrue(self.review("--fail-on-findings", code=1)["findings"])

    def test_guard_limit_can_move_to_a_module_constant(self):
        original = """export function accept(chunk) {
  if (chunk.length > 8192) return false;
  return store(chunk);
}"""
        path = self.write("limit.ts", original)
        self.commit()
        args = ("--fail-on-findings",)
        moved = original.replace("8192", "LIMIT")
        for declaration in ("const LIMIT = 8_192;", "export const LIMIT: number = 8192;", "const LIMIT = (8192);",
                            "const LIMIT = 8192 as const"):
            path.write_text(declaration + "\n" + moved)
            self.assertFalse(self.review(*args)["findings"])
        path.write_text("const LIMIT = 8192;\n" + moved.replace("chunk.length > LIMIT", "LIMIT < chunk.length"))
        self.assertFalse(self.review(*args)["findings"])
        for uses in ("report({ LIMIT });", "export function log({ LIMIT }) { report(LIMIT); }",
                     "export function unpack(options) { const [LIMIT] = options; return LIMIT; }"):
            path.write_text("const LIMIT = 8192;\n" + uses + "\n" + moved)
            self.assertFalse(self.review(*args)["findings"])
        path.write_text("const LIMIT = 8193;\n" + moved)
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "threshold-change")
        self.assertIn("8193", row["examples"])
        for source in ("let LIMIT = 8192; " + moved, "const LIMIT = 8192 + 1; " + moved,
                       "const LIMIT = 8192; " + moved.replace("if (", "const LIMIT = read(); if ("),
                       "const LIMIT = 8192; " + moved.replace("if (", "const { LIMIT } = opts; if ("),
                       "const LIMIT = 8192; " + moved.replace("if (", "const [LIMIT] = opts; if ("),
                       "export const LIMIT = 8192; LIMIT = read(); " + moved,
                       "const LIMIT = 8192; " + moved.replace("if (", "try { get(); } catch (LIMIT) { if (") + "}",
                       "const LIMIT = 8192; " + moved.replace("chunk)", "chunk, { LIMIT })", 1),
                       "const LIMIT = 8192; " + moved.replace("chunk)", "chunk, LIMIT)", 1)):
            path.write_text(source)
            row, = self.review("--rule=guard-removed", *args, code=1)["findings"]
            self.assertEqual(row["before"], "chunk.length > 8192")

    def test_directly_imported_guard_limit_is_resolved_in_each_snapshot(self):
        original = """export function accept(text) {
  if (text.length > 500) return false;
  return store(text);
}"""
        path = self.write("src/accept.ts", original)
        self.commit()
        moved = "import { MAX as LIMIT } from './limits';\n" + original.replace("500", "LIMIT")
        args = ("--rule=threshold-change", "--rule=guard-removed", "--fail-on-findings")
        limits = self.write("src/limits.ts", "export const MAX: number = 500 as const;")
        for source in (moved, moved.replace("MAX as LIMIT", "MAX").replace("> LIMIT", "> MAX"),
                       moved.replace("text.length > LIMIT", "LIMIT < text.length"),
                       moved.replace("./limits", "@/limits"), moved.replace("./limits", "./limits.js")):
            path.write_text(source)
            self.assertFalse(self.review(*args)["findings"])
        path.write_text(moved)
        limits.write_text("const CAP = 500; export { CAP as MAX };")
        self.assertFalse(self.review(*args)["findings"])
        limits.write_text("export const MAX = 501;")
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["after"]), ("threshold-change", "text.length > 501"))
        self.assertIn("501", row["examples"])
        self.assertIn("src/limits.ts", {e["location"]["path"] for e in row["evidence"]})
        for definition in ("const MAX = 500;", "export let MAX = 500;", "export const MAX = 250 * 2;",
                           "export const MAX = 500; MAX = get();", "export const MAX = 500; export const MAX = 502;"):
            limits.write_text(definition)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "guard-removed", definition)
        limits.write_text("export const MAX = 500;")
        for source in (moved.replace("if (", "const LIMIT = get(); if ("),
                       moved.replace("if (", "const { LIMIT } = opts; if ("),
                       moved.replace("import {", "import type {"), moved.replace("{ MAX", "{ type MAX")):
            path.write_text(source)
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual(row["rule"], "guard-removed", source)
        path.write_text(moved)
        other = self.write("src/limits.js", "export const MAX = 500;")
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual(row["rule"], "guard-removed")
        other.unlink()
        self.commit()
        limits.write_text("export const MAX = 501;")
        row, = self.review(*args, code=1)["findings"]
        self.assertEqual((row["rule"], row["location"]["path"]), ("threshold-change", "src/limits.ts"))
        self.assertEqual((row["before"], row["after"]), ("text.length > 500", "text.length > 501"))

    def test_range_guards_match_each_limit_once_and_report_either_removed_bound(self):
        template = """import { Input } from './types';
export function read(input: Input) {
  const { size } = input;
  %s
  return size;
}"""
        checks = (
            "if (!Number.isInteger(size)) throw bad(); if (size < 1) throw bad(); if (size > 99) throw bad();",
            "if (size < 1 || size > 99) throw bad();",
            "if (!Number.isInteger(size) || size < 1 || size > 99) throw bad();",
        )
        args = ("before", "after", "--fail-on-findings")
        for check in checks:
            source = template % check
            self.write("before/read.ts", source)
            edited = source.replace("import {", "import type {")
            self.write("after/read.ts", edited)
            self.assertFalse(self.review(*args)["findings"])
            for comparison, replacement, value in (("size > 99", "size > 100", "100"),
                                                   ("size < 1", "size < 2", "1")):
                self.write("after/read.ts", edited.replace(comparison, replacement))
                row, = self.review(*args, code=1)["findings"]
                self.assertEqual((row["rule"], row["before"], row["after"]), ("threshold-change", comparison, replacement))
                self.assertIn(value, row["examples"])
                removed = edited.replace(f"if ({comparison}) throw bad();", "")
                if removed == edited:
                    removed = edited.replace(comparison + " || ", "").replace(" || " + comparison, "")
                self.write("after/read.ts", removed)
                row, = self.review(*args, code=1)["findings"]
                self.assertEqual((row["rule"], row["before"]), ("guard-removed", comparison))
        self.write("after/read.ts", edited.replace("< 1", "< 2").replace("> 99", "> 100"))
        rows = self.review(*args, code=1)["findings"]
        self.assertEqual([r["rule"] for r in rows], ["threshold-change", "threshold-change"])

    def test_import_edit_preserves_integer_guards_on_unpacked_fields(self):
        original = """import { Packet } from "./types";
export function read(packet: Packet) {
  const { size, index: offset } = packet;
  if (!Number.isInteger(size) || size < 1) return false;
  if (!Number.isSafeInteger(offset) || offset < 0) return false;
  return true;
}"""
        path = self.write("input.ts", original)
        self.commit()
        edited = original.replace("import {", "import type {")
        args = ("--rule=guard-removed", "--rule=threshold-change", "--rule=boundary-change",
                "--fail-on-findings")
        path.write_text(edited)
        self.assertEqual(self.review(*args)["findings"], [])
        for change, rule in ((" || offset < 1", "threshold-change"), (" || offset <= 0", "boundary-change"),
                             ("", "guard-removed")):
            path.write_text(edited.replace(" || offset < 0", change))
            row, = self.review(*args, code=1)["findings"]
            self.assertEqual((row["rule"], row["before"]), (rule, "offset < 0"))
        path.write_text(edited.replace("index: offset", "count: offset"))
        self.assertEqual(self.review(*args, code=1)["findings"][0]["rule"], "guard-removed")

    def test_guard_in_a_flat_destructured_parameter_keeps_its_input_path(self):
        self.write("a.ts", """export function run(items) {
  if (items.limit === 0) return false;
  if (items.batch.length > 10) return false;
  return go(items);
}""")
        self.commit()
        self.write("a.ts", "export function run(items){return allowed(prepare(), items)}")
        helper = """export function allowed(task, {limit, batch: rows}: Options) {
  if (limit === 0) return false;
  if (rows.length > 10) return false;
  return task();
}"""
        self.write("b.ts", helper)
        self.assertFalse(self.review()["findings"])
        self.write("b.ts", helper.replace("> 10", ">= 10"))
        row, = self.review()["findings"]
        self.assertEqual((row["rule"], row["location"]["line"]), ("boundary-change", 3))
        self.write("b.ts", helper.replace("batch:", "other:"))
        row, = self.review()["findings"]
        self.assertEqual(row["rule"], "guard-removed")
        self.assertEqual(row["before"], "items.batch.length > 10")

    def test_duplicates_with_moving_imports_and_different_origins(self):
        self.write("d.ts", clone())
        self.write("z.ts", clone())
        self.commit()
        self.write("d.ts", "import 'setup';\n" + clone())
        self.assertFalse(self.review("--all-files")["findings"])
        (self.repo / "d.ts").rename(self.repo / "zz.ts")
        self.assertFalse(self.review("--all-files")["findings"])
        self.commit()
        self.write("a.ts", clone())
        report = self.review("--fail-on-findings", code=1)
        row, = report["findings"]
        self.assertEqual(row["rule"], "new-duplicate")
        self.assertEqual(row["location"]["path"], "a.ts")

    def test_different_clone_replacing_old_pair_is_new(self):
        for path in ["a.ts", "b.ts"]:
            self.write(path, clone())
        self.commit()
        for path in ["a.ts", "b.ts"]:
            self.write(path, clone(50))
        row, = self.review("--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["rule"], "new-duplicate")

    def test_shared_helper_preserves_split_exact_and_renamed_clone_families(self):
        for renamed in (False, True):
            with self.subTest(renamed=renamed):
                def source(name, extracted):
                    arg = name + "Input" if renamed else "input"
                    middle = f"shared({arg});\n" if extracted else clone(101, arg)
                    return (f"export function {name}({arg}) {{\n" + clone(1, arg)
                            + middle + clone(201, arg) + "}\n")

                for name in ("a", "b", "c"):
                    self.write(name + ".ts", source(name, False))
                self.commit()
                for name in ("a", "b"):
                    self.write(name + ".ts", source(name, True))
                helper = ("export function shared(input) {\n" + clone(101, "input") + "}\n")
                path = self.write("shared.ts", helper)
                rules = ("--rule", "new-duplicate", "--rule", "new-renamed-duplicate")
                for flags in ((), ("--all-files",)):
                    self.assertFalse(self.review(*rules, *flags)["findings"])
                self.write("z.ts", source("z", True))
                row, = self.review(*rules, "--fail-on-findings", code=1)["findings"]
                self.assertEqual(row["location"]["path"], "z.ts")
                path.unlink()
                (self.repo / "z.ts").unlink()

    def test_imported_shared_session_and_result_guards_preserve_clone_counts(self):
        original = """  const user = await fetchUser(ARG);
  if (!user) return denied();
  const rights = await readRights(user);
  if (!rights.active) return denied();
  const session = await openSession(user, rights);
  if (!session.ready) return denied();
"""
        call = """  const auth = await sessionFor(ARG);
  if (!auth.ok) return auth.response;
  const { user, session } = auth;
"""

        def route(name, extracted, renamed):
            arg = name + "Input" if renamed else "request"
            imports = "import { sessionFor } from './shared';\n" if extracted else ""
            return self.write(name + ".ts", imports + f"export async function GET({arg}: Request) {{\n"
                              + (call if extracted else original).replace("ARG", arg)
                              + f"  const output = await read{name}(user, session);\n  return output;\n}}\n")

        args = ("--rule=new-duplicate", "--rule=new-renamed-duplicate", "--all-files")
        for renamed in (False, True):
            for name in "mno":
                route(name, False, renamed)
            self.commit()
            for name in "mn":
                route(name, True, renamed)
            helper = self.write("shared.ts", "export async function sessionFor(req: Request) {\n"
                                + original.replace("ARG", "req") + "  return { ok: true, user, session };\n}")
            self.assertFalse(self.review(*args)["findings"])
            for name in "az":
                extra = route(name, True, renamed)
                row, = self.review(*args, "--fail-on-findings", code=1)["findings"]
                self.assertEqual(row["location"]["path"], name + ".ts")
                self.assertEqual(row["rule"], "new-renamed-duplicate" if renamed else "new-duplicate")
                extra.unlink()
            helper.unlink()

    def test_splitting_and_reformatting_a_clone_preserves_binding_windows(self):
        def source(name, middle):
            return (f"export function {name}({name}) {{\n" + clone(1, name) + middle
                    + clone(201, name) + "}\n")

        for name in "mno":
            self.write(name + ".ts", source(name, clone(101, name)))
        self.commit()
        for name in "mn":
            self.write(name + ".ts", source(name, f"shared({name});\n").replace(";", ""))
        self.write("o.ts", source("o", clone(101, "o")).replace(";", ""))
        self.write("shared.ts", "export function shared(value) {\n" + clone(101).replace(";", "") + "}")
        args = ("--rule=new-duplicate", "--rule=new-renamed-duplicate")
        self.assertFalse(self.review(*args)["findings"])
        for name in "mn":
            self.write(name + ".ts", source(name, f"shared({name});\n" + clone(500, name)).replace(";", ""))
        row, = self.review(*args, "--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["rule"], "new-renamed-duplicate")

    def test_trimmed_copy_survives_a_shift_but_a_new_tail_is_still_reported(self):
        whole = "export function run(value) {\n" + clone() + "}\n"
        for name in ("a", "b"):
            self.write(name + ".ts", whole)
        self.commit()
        shifted = whole.replace("{\n", "{\n  trace();\n")
        self.write("b.ts", shifted)
        self.assertFalse(self.review("--all-files")["findings"])
        for name, text in (("a", whole), ("b", shifted)):
            self.write(name + ".ts", text.replace("}\n", clone(500) + "}\n"))
        row, = self.review("--all-files", "--fail-on-findings", code=1)["findings"]
        self.assertEqual(row["rule"], "new-duplicate")

    def test_short_delegations_back_to_the_original_body(self):
        args = ("--min-tokens=8", "--min-lines=1", "--rule", "new-renamed-duplicate",
                "--rule", "new-duplicate", "--all-files")
        for name in ("a", "b"):
            self.write(name + ".ts", f"export function {name}({name}) {{\n"
                       + clone(1, name) + "}\n")
        self.commit()

        def delegate(name):
            self.write(name + ".ts", f"export function {name}({name}) {{\n  return shared({name});\n}}\n")

        delegate("a")
        delegate("b")
        self.write("lib.ts", "export function shared(value) {\n" + clone() + "}\n")
        self.assertFalse(self.review(*args)["findings"])
        delegate("z")
        row, = self.review(*args)["findings"]
        self.assertEqual(row["location"]["path"], "z.ts")

    def test_partial_extraction_and_an_independent_new_copy_in_either_order(self):
        def prefix(name, call):
            return "".join(f"  {call}({name}, {i});\n" for i in range(10))

        def route(name, body):
            tail = "".join(f"  finish({name}, {i});\n" for i in range(5))
            self.write(name + ".ts", f"export async function {name}({name}) {{\n"
                       + body + tail + "}\n")

        for name in ("m", "n"):
            route(name, prefix(name, "load"))
        self.commit()
        for name in ("m", "n"):
            route(name, f"  const result = await go({name});\n  if (!result) return null;\n")
        helper = "export async function go(y) {\n" + prefix("y", "load") + "  return true;\n}\n"
        self.write("go.ts", helper)
        flags = ("--since=main", "--rule=new-renamed-duplicate", "--rule=new-duplicate")
        self.assertFalse(self.review(*flags)["findings"])
        for pair in ("ab", "xy"):
            for name in pair:
                route(name, prefix(name, "other"))
            for extra in ((), ("--all-files",)):
                row, = self.review(*flags, *extra, "--fail-on-findings", code=1)["findings"]
                self.assertEqual(row["location"]["path"], pair[1] + ".ts")
            for name in pair:
                (self.repo / (name + ".ts")).unlink()
        self.write("go.ts", helper.replace("load(", "unrelated("))
        row, = self.review(*flags)["findings"]
        self.assertEqual(row["location"]["path"], "n.ts")

    def test_renamed_binding_clone_survives_file_rename_and_offsets(self):
        self.write("p.ts", "export function f(x) {\n" + clone(1, "x") + "}\n")
        self.write("q.ts", "export function g(y) {\n" + clone(1, "y") + "}\n")
        self.commit()
        (self.repo / "q.ts").unlink()
        self.write("moved.ts", "import 'log';\nexport function g(z) {\n" + clone(1, "z") + "}\n")
        rows = self.review("--all-files")["findings"]
        self.assertFalse([r for r in rows if "duplicate" in r["rule"]])

    def test_deleted_test_behavioral_changes_and_unmatched_markers(self):
        self.write("old.test.js", "it('one', () => expect(1).toBe(1));\n")
        self.write("calc.js", "export function fee(n) { return n > 10; }")
        self.commit()
        (self.repo / "old.test.js").unlink()
        self.write("calc.js", "export function fee(n) { return n >= 10; }\nexport function extra() { return 2; }")
        self.git("add", "-A")
        for args in [(), ("--staged",), ("--since", "main")]:
            result = self.review(*args)
            self.assertIn("missing-test", {r["rule"] for r in result["findings"]})
            self.assertIn("boundary-change", {r["rule"] for r in result["findings"]})
            self.assertTrue(any(r["symbol"] == "extra" for r in result["unmatched"]))

    def test_moved_renamed_function_compares_even_with_added_statement(self):
        path = self.write("old.ts", HANDLER)
        self.commit()
        path.unlink()
        changed = HANDLER.replace("handle(", "decode(").replace("items", "input")
        changed = changed.replace(" > 15", " >= 15").replace("  try {", "  trace(input);\n  try {")
        self.write("new.ts", changed)
        rows = self.review("--max-complexity=1")["findings"]
        rules = {r["rule"] for r in rows}
        self.assertIn("boundary-change", rules)
        self.assertNotIn("new-complexity", rules)
        self.assertNotIn("guard-removed", rules)

    def test_helper_arguments_forwarded_in_a_statement(self):
        self.write("old.js", "export function decode(items) { if(items.length === 0) return 0; return parse(items); }")
        self.commit()
        self.write("old.js", "export function decode(items) { const val = process(items); return val; }")
        self.write("helper.js", "export function process(input) { if(input.length === 0) return 0; return parse(input); }")
        self.assertFalse(self.review()["findings"])
        self.write("helper.js", "export function process(input) { if(input.length === 1) return 0; return parse(input); }")
        row, = self.review()["findings"]
        self.assertEqual(row["rule"], "threshold-change")
        self.assertEqual(row["location"]["path"], "helper.js")
        self.assertIn("input.length", row["after"])

    def test_identical_guard_on_a_different_argument_does_not_excuse_removal(self):
        self.write("old.js", "export function decode(x) { if (x === 0) return false; return parse(x); }")
        self.commit()
        for arg in ("y", "1", "getOther(x)"):
            self.write("old.js", "export function decode(x) { validate(" + arg + "); return parse(x); }\n"
                       "function validate(x) { if (x === 0) return false; return true; }")
            self.assertIn("guard-removed", {r["rule"] for r in self.review()["findings"]})

    def test_moved_dead_function_and_its_unreachable_statement(self):
        path = self.write("old.js", "function old(x){ return x; log(x); }")
        self.commit()
        path.unlink()
        self.write("next.js", "// moved\nfunction next(v){ return v; log(v); }")
        self.assertFalse(self.review("--all-files")["findings"])

    def test_import_only_changes_do_not_introduce_a_clone(self):
        for name in ["a.ts", "b.ts"]:
            self.write(name, "import 'init';\n" + clone())
        self.commit()
        self.write("a.ts", "import 'other';\n" + clone())
        self.assertFalse(self.review("--all-files")["findings"])

    def test_directory_comparison_detects_changed_read_and_same_name_moves(self):
        self.write("before/old.ts", "export function fee(value){ return calculate(value); }")
        self.write("after/new.ts", "export function fee(value){ return calculate(0); }")
        result = self.review("before", "after", "--fail-on-findings", code=1)
        row, = result["findings"]
        self.assertEqual(row["rule"], "lost-parameter")
        self.assertIs(row["changed_file"], True)
        self.assertEqual(row["evidence"][0]["location"]["path"], "old.ts")


if __name__ == "__main__":
    unittest.main()
