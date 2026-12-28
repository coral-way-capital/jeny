"""Offline adapter and end-to-end task verification tests. No provider credentials needed."""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()
GOOD = "\n".join((ROOT / "demo-after/cart.ts").read_text().splitlines()[2:5])
BAD = GOOD.replace("prices, discount", "prices, 0")
CHECK = """from pathlib import Path
import os
assert Path.cwd().name.startswith('jeny-check-')
assert not Path('.git').exists() and not Path('.env').exists()
assert not Path('hidden/ignored.js').exists()
assert 'SECRET_FOR_AGENT_TEST' not in os.environ
text = Path('cart.ts').read_text()
assert 'let subtotal' in text or 'oldTotal(prices, discount)' in text
"""
ADAPTER = r"""#!/usr/bin/env python3
import json,os,sys,time
from pathlib import Path
name=Path(sys.argv[0]).name
line=sys.stdin.read()
prompt=json.loads(line)
assert Path.cwd().name.startswith('jeny-check-')
assert 'SECRET_FOR_AGENT_TEST' not in json.dumps(prompt)
assert 'cartTotal' not in str(sys.argv)
if name == 'agy':
    assert line.endswith('\n') and line.count('\n')==1
    assert prompt['event']=='user' and set(prompt)=={'event','message'}
    assert set(prompt['message'])=={'content'}
    content=prompt['message']['content']
    assert '<' not in content
    prompt=json.loads(content)
    assert 'built-in finish' in prompt['instruction']
    for key in ('--input-format','--output-format'):
        assert sys.argv[sys.argv.index(key)+1]=='stream-json'
    for key in ('--no-server','--disable-slash-commands','--sandbox'): assert key in sys.argv
    for key in ('--dangerously-skip-permissions','--remote-agent','--continue','-p'): assert key not in sys.argv
    settings=json.loads(sys.argv[sys.argv.index('--settings')+1])
    assert settings['toolPermission']=='strict' and settings['agentMode']==''
    assert not settings['allowNonWorkspaceAccess'] and not settings['useG1Credits']
    assert {'read_file(*)','write_file(*)','command(*)','read_url(*)','mcp(*)'}<=set(settings['permissions']['deny'])
    assert sys.argv[sys.argv.index('--print-timeout')+1]==os.environ.get('MOCK_TIMEOUT','240s')
    schema=json.loads(sys.argv[sys.argv.index('--json-schema')+1])
elif name == 'claude':
    assert '-p' in sys.argv and sys.argv[sys.argv.index('--tools')+1]==''
    assert '--safe-mode' in sys.argv and '--no-session-persistence' in sys.argv
    schema=json.loads(sys.argv[sys.argv.index('--json-schema')+1])
else:
    assert sys.argv[1]=='exec' and sys.argv[-1]=='-'
    assert '--ephemeral' in sys.argv and '--ignore-user-config' in sys.argv
    assert sys.argv[sys.argv.index('--sandbox')+1]=='read-only'
    schema=json.load(open(sys.argv[sys.argv.index('--output-schema')+1]))
assert schema['required']==['replacement'] and schema['additionalProperties']==False
dest=Path(os.environ['JENY_MOCK'])
with (dest/'events').open("a") as log:
    print(json.dumps(dict(input=prompt,cwd=os.getcwd(),name=name)),file=log)
mode=os.environ['MOCK_MODE']
if mode=='sleep': time.sleep(20)
if mode=='failure': sys.exit(9)
if mode=='oversized': print('x'*300000); sys.exit(0)
if mode=='invalid': print("garbage"); sys.exit(0)
if mode=='stale': (dest/'source/receipt.js').write_text('export const a = 1;')
if mode=='extra': print('{"replacement":"","path":"broken"}'); sys.exit(0)
output=json.load(open(dest/'response'))
if mode=='unchanged': output['replacement']=prompt['source']
if prompt['task']['rule']=='unused-import' and mode!='custom':
    output={'replacement':'import "./module.js";'}
    if mode=='partial' and prompt['task']['location']['path']=='b.ts':
        output={'replacement':'import "./other.js";'}

if name=='agy':
    start=dict(event='init',conversation_id='abc',init=dict(permission_mode='strict'))
    step=dict(conversation_id='abc',step_type='agent_response',state='DONE',text_delta='never use streamed text')
    result=dict(conversation_id='abc',status='SUCCESS',response=json.dumps(output),structured_output=output)
    if mode=='plain': print(json.dumps(output)); sys.exit(0)
    if mode=='no-output': del result['structured_output']
    if mode=='wrong-session': result['conversation_id']='def'
    if mode=='mixed-session': step['conversation_id']='def'
    if mode=='unrestricted': start['init']['permission_mode']='always-proceed'
    if mode=='tool': step.update(step_type='tool',tool_name='run_command')
    if mode=='hidden-tool': step['tool_info']={'name':'run_command'}
    if mode=='subagent': step['subagent_info']={'subagents':[]}
    if mode=='status': result['status']='ERROR'
    if mode=='aborted': result['finished_reason']='error'
    if mode=='error': result['error']='PRIVATE_ERROR_DETAIL'
    if mode=='path': output['path']='../other.ts'
    if mode=='nested': output['replacement']={'text':'unsafe'}
    if mode=='too-long': output['replacement']='x'*65537
    if mode=='control': output['replacement']+='\x1b'
    if mode!='no-init': print(json.dumps(start))
    print(json.dumps(dict(event='step_update', step_update=step)))
    if mode=='truncated': sys.exit(0)
    output=dict(event='result',result=result)
    if mode=='duplicate': print(json.dumps(output))
if name=='claude': output={'is_error':False,'structured_output':output}
print(json.dumps(output))
"""


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "source"
        self.other = self.root / "after"
        shutil.copytree(ROOT / "demo", self.src)
        (self.src / ".env").write_text("SECRET_FOR_AGENT_TEST=example")
        (self.src / "hidden").mkdir()
        (self.src / "hidden/ignored.js").write_text('const SECRET_FOR_AGENT_TEST = 1')
        (self.src / "jeny.json").write_text('{"ignore":["hidden"]}')
        shutil.copytree(self.src, self.other)
        shutil.copy(ROOT / "demo-after/cart.ts", self.other)
        self.env = dict(os.environ, JENY_MOCK=str(self.root), MOCK_MODE="success",
                        SECRET_FOR_AGENT_TEST="dummy", PATH=str(self.root)+":"+os.environ["PATH"])
        for binary in ("claude", "codex", "agy"):
            file = self.root / binary
            file.write_text(ADAPTER)
            file.chmod(0o700)
        self.output(GOOD)
        self.task = self.json("next")["tasks"][0]

    def output(self, replacement):
        (self.root / "response").write_text(json.dumps(dict(replacement=replacement)))

    def call(self, *args, code=0, cwd=None, env=None):
        result = subprocess.run([APP, *args], env=env or self.env, cwd=cwd or self.src,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, (args, result.stderr, result.stdout[:1000]))
        return result.stdout

    def json(self, *args, **opts):
        return json.loads(self.call(*args, "--json", **opts))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], check=True, cwd=cwd or self.src,
                              env=self.env, capture_output=True).stdout

    def verify(self, *args, **kw):
        return self.json("verify", self.task["id"], self.src, self.other, *args, **kw)

    def test_preview_and_id_are_stable(self):
        self.assertEqual(self.task["rule"], "reuse-import")
        self.assertEqual(self.task["id"], self.json("next", "--explain")["tasks"][0]["id"])
        self.assertEqual(self.task["id"], self.json("next", ROOT/"demo")["tasks"][0]["id"])
        data = self.json("fix", "--preview", "--agent", "codex")
        self.assertEqual(data["status"], "preview")
        self.assertEqual(data["results"][0]["preview"]["task"]["id"], self.task["id"])
        self.assertNotIn("SECRET_FOR_AGENT_TEST", str(data))
        self.assertFalse((self.root/"events").exists())

    def test_automatic_selection_skips_oversize_but_never_changes_a_pinned_id(self):
        src=self.src/'cart.ts'
        src.write_text(src.read_text().replace('let subtotal', '/*'+'x'*12000+'*/\n  let subtotal'))
        first=self.json("next")["tasks"][0]
        self.assertEqual(first["rule"],"reuse-import")
        self.assertEqual(first["id"],self.json("next","--agent","codex")["tasks"][0]["id"])
        plan=self.json("next","--agent","inkling")
        preview=self.json("fix","--agent","inkling","--preview")
        self.assertEqual(plan["skipped"],1)
        self.assertEqual(preview["skipped"],1)
        self.assertEqual(plan["tasks"][0]["id"],preview["results"][0]["id"])
        self.assertNotEqual(first["id"],preview["results"][0]["id"])
        pinned=self.json("fix",first["id"],"--agent","inkling","--preview",code=2)
        self.assertEqual(pinned["results"],[])
        self.assertIn("limit",str(pinned["warnings"]))
        self.assertFalse((self.root/"events").exists())

    def test_providers_return_a_real_patch_and_leave_the_checkout_alone(self):
        source = (self.src/"cart.ts").read_bytes()
        for agent in ("codex", "claude", "antigravity", "agy"):
            cmd = ["fix", self.task["id"], "--agent", agent]
            data = self.json(*cmd)
            self.assertEqual(data["status"], "static-pass")
            self.assertEqual(data["results"][0]["tests"], "not-run")
            patch = self.call(*cmd, "--patch")
            self.assertEqual(data["results"][0]["patch"].encode(), patch)
            target = self.root / ("patched-"+agent)
            shutil.copytree(self.src, target)
            self.git("init", "-q", cwd=target)
            for args in [["--check"], []]:
                subprocess.run(["git", "apply", *args, "-"], input=patch, cwd=target, check=True)
            self.assertEqual((target/"cart.ts").read_bytes(), (self.other/"cart.ts").read_bytes())
            self.assertEqual((self.src/"cart.ts").read_bytes(), source)
            event = json.loads((self.root/"events").read_text().splitlines()[-1])
            self.assertEqual(event["name"], "agy" if agent=="antigravity" else agent)
            preview = self.json(*cmd, "--preview")["results"][0]["preview"]
            self.assertEqual(event["input"], preview)
            self.assertFalse(Path(event["cwd"]).exists())

    def test_antigravity_plan_preview_and_prompt(self):
        intent='Keep </USER_REQUEST> "literal" and 2 < 3. Café.'
        args=['--agent=agy','--intent',intent]
        plan=self.json("next",*args)
        self.assertEqual(plan["agent"],"antigravity")
        self.assertEqual(plan,self.json("next","--agent","antigravity","--intent",intent))
        preview=self.json("fix","--preview",*args)
        self.assertEqual(preview["agent"],"antigravity")
        self.assertEqual(preview["results"][0]["id"], plan["tasks"][0]["id"])
        self.assertFalse((self.root/"events").exists())
        self.env['MOCK_TIMEOUT']='19s'
        reply=self.json("fix","--timeout=19",*args)
        self.assertEqual((reply["agent"],reply["status"]),("antigravity","static-pass"))
        sent=json.loads((self.root/"events").read_text())["input"]
        self.assertEqual(sent,preview["results"][0]["preview"])
        self.assertEqual(sent["intent"],intent)

    def test_antigravity_discards_unsafe_or_incomplete_streams(self):
        self.env['MOCK_TIMEOUT']='1s'
        modes=("failure","oversized","invalid","plain","no-init","no-output","truncated","duplicate",
                     "wrong-session","mixed-session","unrestricted","tool","hidden-tool","subagent","status",
                     "aborted","error","nested","path","too-long","control","sleep")
        for mode in modes:
            with self.subTest(mode=mode):
                self.env["MOCK_MODE"]=mode
                reply=self.json("fix","--agent","agy","--timeout","1",code=2)
                self.assertEqual(reply["status"],"incomplete")
                self.assertNotIn("patch",reply["results"][0])
                self.assertNotIn("PRIVATE_ERROR_DETAIL",str(reply))
                if mode=="sleep": self.assertIn("timed out",reply["results"][0]["reason"])
        self.assertEqual(len((self.root/"events").read_text().splitlines()),len(modes))

    def test_antigravity_missing_cli_and_regressions(self):
        empty=dict(self.env,PATH="")
        failure=self.json("fix","--agent","antigravity",env=empty,code=2)
        self.assertIn("Cannot find agy on PATH",failure["results"][0]["reason"])
        self.assertFalse((self.root/"events").exists())
        self.output(BAD)
        result=self.json("fix","--agent","agy",code=1)["results"][0]
        self.assertEqual(result["findings"][0]["rule"],"lost-parameter")
        self.assertNotIn("patch",result)
        self.assertFalse(self.call("fix","--agent","agy","--patch",code=1))

    def test_reject_lost_argument_and_noop(self):
        self.output(BAD)
        result = self.json("fix", "--agent", "claude", code=1)["results"][0]
        self.assertEqual(result["findings"][0]["rule"], "lost-parameter")
        self.assertNotIn("patch", result)
        self.assertFalse(self.call("fix", "--agent", "codex", "--patch", code=1))
        self.env["MOCK_MODE"]="unchanged"
        self.assertEqual(self.json("fix","--agent","codex",code=1)["rejected"],1)

    def test_malformed_stale_and_unavailable(self):
        for name in ("failure", "invalid", "extra", "oversized", "sleep", "stale"):
            with self.subTest(name=name):
                self.env["MOCK_MODE"]=name
                result = self.json("fix","--agent","codex","--timeout","1",code=2)
                self.assertEqual(result["status"],"incomplete")
                self.assertNotIn("patch", result["results"][0])

    def test_test_program_uses_separate_source_copies(self):
        args=["--test","python3","--test-arg=-c","--test-arg",CHECK]
        self.assertEqual(self.verify(*args)["status"], "verified")
        self.assertEqual(self.json("fix", "--agent","codex",*args)["status"], "verified")
        args[-1] = CHECK + "assert 'let subtotal' in text\n"
        failure = self.json("fix","--agent","codex",*args,code=1)["results"][0]
        self.assertEqual(failure["tests"],"failed")
        self.assertNotIn("patch",failure)
        args[-1] = "raise SystemExit(3)"
        self.assertEqual(self.verify(*args,code=2)["results"][0]["tests"],"baseline-failed")

    def test_stale_and_unrelated_edits(self):
        self.assertEqual(self.verify()["status"], "static-pass")
        self.assertEqual(self.json("verify","JNY-missing",self.src,self.other,code=2)["status"], "incomplete")
        (self.other/"cart.ts").write_text("// unrelated\n"+(self.other/"cart.ts").read_text())
        self.assertIn("outside",self.verify(code=1)["results"][0]["reason"])
        (self.other/"file.js").write_text("export const x = 1")
        self.assertEqual(self.verify(code=1)["status"],"rejected")

    def test_git_head_staged_and_last(self):
        self.git("init","-q")
        self.git("add",".")
        self.git("-c","user.email=demo@example.org","-c","user.name=D","commit","-qm","first")
        shutil.copy(self.other/"cart.ts",self.src/"cart.ts")
        cmd = ["verify",self.task["id"]]
        self.assertEqual(self.json(*cmd)["status"],"static-pass")
        self.git("add","cart.ts")
        shutil.copy(ROOT/"demo-ai/cart.ts",self.src/"cart.ts")
        self.assertEqual(self.json(*cmd,"--staged")["status"],"static-pass")
        self.assertEqual(self.json(*cmd,code=1)["status"],"rejected")
        self.git("-c","user.email=demo@example.org","-c","user.name=D","commit","-qm","second")
        self.assertEqual(self.json(*cmd,"--last")["status"],"static-pass")
        self.assertEqual(self.json(*cmd,"--since","HEAD^",code=1)["status"],"rejected")

    def test_opts_and_missing_agents(self):
        for cmd in (["fix"], ["verify"], ["fix","--agent","unknown"], ["next","--days","10"],
                    ["fix","--patch","--preview"], ["fix","--preview","--test","true"],
                    ["scan","--agent","codex"], ["fix","--agent","claude","--limit","26"],
                    ["fix","--test-arg","x","--agent","inkling"]):
            self.call(*cmd, code=2)
        env=dict(self.env,PATH="")
        self.assertEqual(self.json("fix","--agent","codex",env=env,code=2)["status"], "incomplete")

    def test_distinct_ids_and_empty_arrays(self):
        path=self.root/"example"
        path.mkdir()
        file=path/"handler.js"
        file.write_text("try { a() } catch {} try { b() } catch {}")
        tasks=self.json("next",path,"--limit=3")["tasks"]
        self.assertEqual(len({task["id"] for task in tasks}),2)
        self.assertTrue(all("manual_reason" in task for task in tasks))
        self.assertEqual(self.json("fix",path,"--preview")["results"],[])
        self.json("fix",tasks[0]["id"],path,"--agent","codex",code=2)
        file.write_text("export const value = 1")
        self.assertEqual(self.json("next",path)["tasks"],[])
        self.assertFalse((self.root/"events").exists())

    def test_batch_is_bounded_and_patch_stream_is_all_or_nothing(self):
        sample=self.root/"packages"
        sample.mkdir()
        for name in ["a file.ts","b.ts","c.ts"]:
            (sample/name).write_text('import { extra } from "./module.js";\nexport const value = 1;\n')
        spec=["fix",sample,"--agent","codex","--limit=2"]
        data=self.json(*spec)
        self.assertEqual((data["available"],data["accepted"],len(data["results"])),(3,2,2))
        patch=self.call(*spec,"--patch")
        self.assertEqual(patch.count(b"diff --git"),2)
        subprocess.run(["git","apply","--check","-"],input=patch,cwd=sample,check=True)
        self.env["MOCK_MODE"]="partial"
        self.assertEqual(self.call(*spec,"--patch",code=1),b"")
        self.assertEqual(self.json(*spec,code=1)["rejected"],1)

    def test_reject_extra_statements_and_import_side_effect_changes(self):
        for text in [GOOD+'\nsend();', 'update();\n'+GOOD, GOOD.replace('prices, discount','discount, prices')]:
            self.output(text)
            self.assertFalse(self.call("fix","--agent","codex","--patch",code=1))
        sample=self.root/"misc"
        sample.mkdir()
        (sample/"a.ts").write_text('import { extra, keep } from "./module.js";\nexport const value = keep()')
        self.env["MOCK_MODE"]="custom"
        for proposal in ['', 'send()', 'import "./module.js";','import { keep } from "./other.js";']:
            self.output(proposal)
            self.call("fix",sample,"--agent","claude","--patch",code=1)
        self.output('import { keep } from "./module.js";')
        self.assertEqual(self.json("fix",sample,"--agent","codex")["accepted"],1)

    def test_lf_git_baseline_and_crlf_worktree_share_an_id(self):
        self.git("init","-q")
        self.git("add",".")
        self.git("-c","user.email=demo@example.org","-c","user.name=D","commit","-qm","lf")
        for path in [self.src/"cart.ts",self.src/"receipt.js"]:
            path.write_bytes(path.read_bytes().replace(b"\n",b"\r\n"))
        self.assertEqual(self.json("next")["tasks"][0]["id"],self.task["id"])
        patch=self.call("fix",self.task["id"],"--agent","claude","--patch")
        subprocess.run(["git","apply","-"],input=patch,cwd=self.src,check=True)
        self.assertEqual((self.src/"cart.ts").read_bytes(),(self.other/"cart.ts").read_bytes().replace(b"\n",b"\r\n"))
        self.assertEqual(self.json("verify",self.task["id"])["status"],"static-pass")

    def test_local_inkling_adapter(self):
        events=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                events.append(req)
                content=json.dumps({"replacement":GOOD})
                data=json.dumps({"choices":[{"finish_reason":"stop","message":{"content":content}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        with HTTPServer(("127.0.0.1",0),Handler) as server:
            thread=threading.Thread(target=server.handle_request,daemon=True)
            thread.start()
            result=self.json("fix","--agent","inkling","--ai-port",str(server.server_port))
            thread.join(2)
        self.assertEqual(result["status"],"static-pass")
        self.assertEqual(events[0]["response_format"]["json_schema"]["schema"]["required"],["replacement"])

if __name__ == "__main__":
    unittest.main()

