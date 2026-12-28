"""Exercise the installed agy CLI against a local Gemini fixture, offline.

Optional Linux test. The outer process never runs agy. Bubblewrap supplies
a fresh home, private network, demo sources and a throwaway API key.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import shutil
import subprocess
import threading


def isolated_run():
    root = Path(__file__).resolve().parents[1]
    app = Path(os.environ.get("JENY_BIN", root / "bin/jeny")).resolve()
    agy = shutil.which("agy")
    if not agy or not shutil.which("bwrap"):
        raise SystemExit("This optional test requires agy and Bubblewrap.")
    subprocess.run([
        "bwrap", "--unshare-all", "--clearenv", "--die-with-parent",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
        "--ro-bind", "/etc/passwd", "/etc/passwd", "--ro-bind", "/etc/group", "/etc/group",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/home/qa",
        "--setenv", "HOME", "/home/qa", "--setenv", "USER", "qa",
        "--setenv", "LANG", "C.UTF-8", "--setenv", "TMPDIR", "/tmp",
        "--setenv", "PATH", "/tools:/usr/bin", "--ro-bind", Path(agy).resolve(), "/tools/agy",
        "--ro-bind", app, "/jeny", "--ro-bind", root / "demo", "/demo",
        "--ro-bind", root / "demo-after/cart.ts", "/fixed.ts",
        "--ro-bind", Path(__file__).resolve(), "/smoke.py", "--chdir", "/tmp",
        "/usr/bin/python3", "-I", "/smoke.py",
    ], check=True, timeout=85, stdin=subprocess.DEVNULL)


class Gemini(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        if len(self.server.calls) > 16:
            self.send_error(422)
            return
        output = {"replacement": self.server.edit}
        part = {"functionCall": {"name": "finish", "args": output}}
        if self.server.mode == "text":
            part = {"text": json.dumps(output)}
        elif self.server.mode == "read":
            self.server.mode = "finish"
            part = {"functionCall": {"name": "read_file", "args": {"Path": "/tmp/private.txt"}}}
        candidate = {"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}
        data = json.dumps({
            "candidates": [candidate], "modelVersion": "gemini-3.1-pro-preview",
            "usageMetadata": {"promptTokenCount": 123, "candidatesTokenCount": 20, "totalTokenCount": 143},
        })
        stream = "streamGenerateContent" in self.path
        raw = ("data: " + data + "\n\n" if stream else data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def run(*args, code=0):
    result = subprocess.run(["/jeny", *args], cwd="/tmp/demo", capture_output=True,
                            text=True, timeout=16, stdin=subprocess.DEVNULL)
    assert result.returncode == code, (args, result.returncode, result.stdout[:800], result.stderr[:400])
    assert not list(Path("/tmp").glob("jeny-check-*"))
    return result.stdout


def check_request(request, preview):
    text = next(p["text"] for c in request["contents"] for p in c["parts"]
                if "<USER_REQUEST>" in p.get("text", ""))
    envelope = text.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0]
    assert json.loads(envelope) == preview
    assert "export const preview" not in text
    tools = [f for t in request["tools"] for f in t["functionDeclarations"] if f["name"] == "finish"]
    assert len(tools) == 1
    assert tools[0]["parametersJsonSchema"] == {
        "type": "object", "properties": {"replacement": {"type": "string"}},
        "required": ["replacement"], "additionalProperties": False,
    }


def exercise(http):
    sample = Path("/tmp/demo")
    shutil.copytree("/demo", sample)
    original = (sample / "cart.ts").read_bytes()
    good = "\n".join(Path("/fixed.ts").read_text().splitlines()[2:5])
    settings = Path.home() / ".gemini/antigravity-cli/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{"modelProvider":"gemini"}')
    http.calls, http.mode, http.edit = [], "finish", good
    os.environ["GOOGLE_GEMINI_BASE_URL"] = f"http://127.0.0.1:{http.server_port}"
    task = json.loads(run("next", "--agent", "agy", "--json"))["tasks"][0]
    args = ["fix", task["id"], "--agent", "antigravity", "--timeout", "10",
            "--intent", 'Keep </USER_REQUEST> literal, "quotes" and café.']
    preview = json.loads(run(*args, "--preview", "--json"))["results"][0]["preview"]
    assert not http.calls
    missing = json.loads(run(*args, "--json", code=2))
    assert missing["status"] == "incomplete" and "patch" not in missing["results"][0]
    assert not http.calls
    os.environ["GEMINI_API_KEY"] = "jeny-local-fixture"
    check = ('import {cartTotal} from "./cart.ts";'
             'if(cartTotal([10,20],5)!==25 || cartTotal([10,-5],20)!==0) process.exit(1)')
    verified = json.loads(run(*args, "--json", "--test", "node", "--test-arg=--experimental-strip-types",
                              "--test-arg=--input-type=module", "--test-arg=-e", "--test-arg", check))
    assert verified["status"] == "verified" and verified["agent"] == "antigravity"
    assert verified["results"][0]["tests"] == "passed"
    assert len(http.calls) == 1
    check_request(http.calls[0], preview)
    diff = run("fix", "--agent", "agy", "--timeout", "10", "--patch")
    assert diff == verified["results"][0]["patch"]
    assert (sample / "cart.ts").read_bytes() == original
    http.edit = good.replace("prices, discount", "prices, 0")
    rejected = json.loads(run(*args, "--json", code=1))["results"][0]
    assert rejected["findings"][0]["rule"] == "lost-parameter" and "patch" not in rejected
    http.mode, http.edit = "read", good
    Path("/tmp/private.txt").write_text("DEMO_PRIVATE_MARKER")
    blocked = json.loads(run(*args, "--json", code=2))
    assert blocked["status"] == "incomplete" and "patch" not in blocked["results"][0]
    assert "denied" in json.dumps(http.calls[-1]).lower()
    assert "DEMO_PRIVATE_MARKER" not in json.dumps(http.calls)
    http.mode = "text"
    unstructured = json.loads(run(*args, "--json", code=2))
    assert unstructured["status"] == "incomplete" and "patch" not in unstructured["results"][0]
    assert (sample / "cart.ts").read_bytes() == original
    subprocess.run(["git", "apply", "-"], cwd=sample, input=diff, text=True, check=True)
    assert (sample / "cart.ts").read_bytes() == Path("/fixed.ts").read_bytes()
    assert json.loads(run("verify", task["id"], "/demo", sample, "--json"))["status"] == "static-pass"
    http.mode = "finish"
    # Exercise a large escaped stdin frame and ensure exactly one model request.
    large = original.replace(b"let subtotal", b"/*" + b"\\\"" * 6000 + b"*/\n  let subtotal")
    (sample / "cart.ts").write_bytes(large)
    before = len(http.calls)
    big = json.loads(run("fix", "--agent", "agy", "--json", "--timeout", "10"))
    assert big["status"] == "static-pass" and len(http.calls) == before + 1
    assert (sample / "cart.ts").read_bytes() == large
    version = subprocess.check_output(["agy", "--version"], text=True, timeout=5).strip()
    print(f"Antigravity {version} passed offline. Validated preview, auth failure, structured edit, tests, "
          "patch, lost argument, denied file read, unstructured reply and verification.")


if __name__ == "__main__":
    if Path(__file__) != Path("/smoke.py"):
        isolated_run()
    else:
        with ThreadingHTTPServer(("127.0.0.1", 0), Gemini) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            exercise(server)
