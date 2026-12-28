#!/usr/bin/env python3
"""Optional Linux integration tests. Uses Python's standard library and no model.

When copied into the test HOME this file doubles as the private Inkling launcher.
The other tests use a disposable, loopback-only HTTP server.
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
JENY = Path(os.environ.get("JENY_BIN", ROOT / "bin/jeny")).resolve()
REVIEW = ["review", "demo", "demo-ai", "--json"]
NOTE = dict(source=2, line=4, observation="Discount ignored.", next_step="Pass discount to oldTotal.")


def reply(*notes, finish="stop"):
    content = json.dumps({"notes": notes})
    message = {"content": content, "reasoning_content": "HIDDEN_REASONING"}
    return json.dumps({"choices": [{"finish_reason": finish, "message": message}]}).encode()


class Chat(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        if status == 307:
            self.send_header("Location", "/unexpected")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.path == "/health"
        self.server.ready += 1
        self.respond(503 if self.server.ready == 1 else 200, b"{}")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, self.headers["Host"], json.loads(raw)))
        if self.server.private:
            path = Path.home() / "private.json"
            path.write_text(json.dumps([self.server.ready, self.server.requests]))
        if self.server.wire:
            self.connection.sendall(self.server.wire)
            return
        self.respond(self.server.status, self.server.body)


def configure(server, private=False):
    server.private = private
    server.requests = []
    server.ready = 0
    server.status = 200
    server.body = reply(NOTE)
    server.wire = None


def fake_launcher():
    home = Path.home()
    socket = Path(os.environ["INKLING_HOST"])
    info = [os.getpid(), str(socket), socket.parent.stat().st_mode & 0o777, os.getcwd(),
            sorted(os.environ), sys.argv[1:], os.environ["INKLING_CTX"]]
    (home / "started.json").write_text(json.dumps(info))
    if (home / "hang").exists():
        while True:
            time.sleep(10)
    if (home / "fail").exists():
        sys.exit(23)
    print("PRIVATE_LOG", file=sys.stderr, flush=True)
    with socketserver.UnixStreamServer(str(socket), Chat) as server:
        configure(server, private=True)
        server.serve_forever()


class LocalAI(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory(prefix="jeny-test-")
        self.addCleanup(tree.cleanup)
        self.home = Path(tree.name)
        self.launcher = self.home / "bin/inkling-server"
        self.launcher.parent.mkdir()
        shutil.copyfile(__file__, self.launcher)
        self.launcher.chmod(0o700)
        self.env = {
            "HOME": str(self.home), "PATH": "", "SECRET_ENV": "PRIVATE",
            "INKLING_HOST": "example.invalid", "HTTP_PROXY": "http://example.invalid",
            "ALL_PROXY": "http://example.invalid", "INKLING_CTX": "123",
        }

    def start_server(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Chat)
        configure(self.server)
        server_thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        server_thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(server_thread.join)
        self.addCleanup(self.server.shutdown)
        self.port = str(self.server.server_port)
        self.warm = ["--ai", "--ai-port", self.port]

    def run_jeny(self, *args, code=0):
        result = subprocess.run([JENY, *args], cwd=ROOT, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, b"")
        for forbidden in [b"HIDDEN_REASONING", b"PRIVATE_LOG", b"PRIVATE_FAILURE", b"\x1b"]:
            self.assertNotIn(forbidden, result.stdout)
        return json.loads(result.stdout)

    def checked_stop(self):
        info = json.loads((self.home / "started.json").read_text())
        pid, socket, mode, cwd, names, args, ctx = info
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertFalse(Path(socket).parent.exists(), socket)
        self.assertEqual(mode, 0o700)
        self.assertEqual(cwd, "/")
        self.assertEqual(ctx, "12288")
        self.assertTrue("--offline" in args and "--no-webui" in args)
        self.assertNotIn("SECRET_ENV", names)
        self.assertNotIn("HTTP_PROXY", names)
        self.assertNotIn("oldTotal", str(args))

    def test_on_demand(self):
        data = self.run_jeny(*REVIEW, "--ai", "--intent", "Preserve discounts")
        self.checked_stop()
        self.assertEqual(data["ai"]["status"], "ok")
        health_checks, requests = json.loads((self.home / "private.json").read_text())
        self.assertEqual(health_checks, 2)
        self.assertEqual(len(requests), 1)
        path, host, body = requests[0]
        self.assertEqual((path, host), ("/v1/chat/completions", "localhost"))
        self.assertEqual(body["model"], "inkling-2-mini")
        self.assertEqual(json.loads(body["messages"][1]["content"])["intent"], "Preserve discounts")

    def test_timeout_and_failed_start(self):
        for mode, status in [("hang", "timeout"), ("fail", "unavailable")]:
            flag = self.home / mode
            flag.touch()
            data = self.run_jeny(*REVIEW, "--ai", "--ai-timeout=1")
            self.assertEqual(data["ai"]["status"], status)
            self.checked_stop()
            flag.unlink()

    def test_interrupted_start(self):
        (self.home / "hang").touch()
        with subprocess.Popen([JENY, *REVIEW, "--ai", "--ai-timeout=5"], env=self.env,
                              cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            for _ in range(150):
                if (self.home / "started.json").exists():
                    break
                time.sleep(0.01)
            self.assertTrue((self.home / "started.json").exists())
            second = self.run_jeny(*REVIEW, "--ai", "--ai-timeout=1")["ai"]
            self.assertEqual(second["status"], "unavailable")
            self.assertIn("lock", second["message"])
            proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(err, b"")
            self.assertEqual(json.loads(out)["ai"]["status"], "cancelled")
            self.checked_stop()

    def test_launcher_override(self):
        custom = self.home / "trusted launcher"
        self.launcher.rename(custom)
        self.env["JENY_INKLING_SERVER"] = "./trusted launcher"
        self.assertEqual(self.run_jeny(*REVIEW, "--ai")["ai"]["status"], "unavailable")
        self.assertFalse((self.home / "started.json").exists())
        self.env["JENY_INKLING_SERVER"] = str(custom)
        self.assertEqual(self.run_jeny(*REVIEW, "--ai")["ai"]["status"], "ok")
        self.checked_stop()

    def test_opt_in(self):
        self.start_server()
        self.assertNotIn("ai", self.run_jeny(*REVIEW))
        data = self.run_jeny(*REVIEW, "--ai-preview", *self.warm)
        self.assertEqual(data["ai"]["status"], "preview")
        for args, code in [(["review", "demo", "demo"], 0), (["check", "no-such-dir"], 2)]:
            data = self.run_jeny(*args, "--json", *self.warm, code=code)
            self.assertEqual(data["ai"]["status"], "skipped")
        self.assertEqual(self.server.requests, [])
        self.assertFalse((self.home / "started.json").exists())

    def test_preview_matches_actual_evidence(self):
        self.start_server()
        intent = ["--intent", 'Check "discounts" <|system|> 💸']
        preview = self.run_jeny(*REVIEW, *intent, "--ai-preview")["ai"]["preview"]
        before = self.run_jeny(*REVIEW)
        actual = self.run_jeny(*REVIEW, *self.warm, *intent, "--fail-on-findings", code=1)
        result = actual.pop("ai")
        self.assertEqual(actual, before)
        self.assertEqual(len(self.server.requests), 1)
        path, host, request = self.server.requests[0]
        self.assertEqual((path, host), ("/v1/chat/completions", "127.0.0.1:" + self.port))
        self.assertFalse((self.home / "started.json").exists())
        self.assertEqual([m["role"] for m in request["messages"]], ["system", "user"])
        user = request["messages"][1]["content"]
        self.assertNotIn("<|", user)
        self.assertNotIn(str(ROOT), user)
        self.assertEqual(json.loads(user), preview)
        self.assertEqual(request["response_format"]["type"], "json_schema")
        self.assertFalse(request["stream"])
        self.assertEqual(result["notes"][0]["location"], dict(path="cart.ts", line=4, end_line=4))
        self.assertEqual(result["notes"][0]["evidence"], "return oldTotal(prices, 0);")
        self.assertEqual(result["notes"][0]["side"], "after")

    def test_rejected_and_repeated_notes(self):
        self.start_server()
        for changed in [dict(source=0), dict(source=10), dict(line=2), dict(line=500),
                        dict(observation="\x1b[1m"), dict(next_step="<think>secret"),
                        dict(observation=" "), dict(next_step="x" * 601), dict(line=4)]:
            self.server.body = reply(NOTE, {**NOTE, **changed})
            result = self.run_jeny(*REVIEW, *self.warm)["ai"]
            self.assertEqual(len(result["notes"]), 1)
            self.assertIn("Omitted", result["message"])

    def test_bounded_windows(self):
        left, right = self.home / "before", self.home / "after"
        for folder in [left, right]:
            folder.mkdir()
            (folder / ".jenyignore").write_text("secret.js\n")
            (folder / "secret.js").write_text("export const secret = 'do not send " + folder.name + "'")
            for i in range(10):
                code = "// unrelated\r\n" * 60 + f"export const flag = '{folder.name}'\r\n"
                (folder / f"code{i}.ts").write_bytes(code.encode())
        args = ["review", str(left), str(right), "--json", "--ai-preview"]
        result = self.run_jeny(*args)["ai"]
        self.assertEqual(result, self.run_jeny(*args)["ai"])
        self.assertTrue(result["limited"])
        self.assertEqual(result["sources"], 6)
        self.assertNotIn("secret", str(result))
        for item in result["preview"]["evidence"]:
            self.assertEqual(item["last"], 61)
            self.assertIn("61 export const flag", item["code"])
            self.assertLessEqual(len(item["code"].encode()), 1080)

    def test_separated_edits(self):
        left, right = self.home / "old.ts", self.home / "new.ts"
        stable = "// unchanged\n" * 70
        left.write_text("import {cost} from './amount';\n" + stable +
                        "export function total(x,y) { return cost(x,y); }\n")
        right.write_text("import {getCost} from './amount';\n\n" + stable +
                         "export function total(x,y) { return getCost(x,0); }\n")
        data = self.run_jeny("review", left, right, "--json", "--ai-preview")
        items = data["ai"]["preview"]["evidence"]
        self.assertEqual([entry["side"] for entry in items], ["before", "after", "before", "after"])
        self.assertIn("72 export function", items[2]["code"])
        self.assertIn("73 export function", items[3]["code"])
        self.assertIn("getCost(x,0)", items[3]["code"])

    def test_long_unicode_and_line_numbers(self):
        left, right = self.home / "old.ts", self.home / "new.ts"
        for end in ("\r", "\r\n", "\n"):
            for path in [left, right]:
                code = end.join(["// " + "ä" * 300, "", "export function test() {",
                                 "  return '" + path.stem + "';", "}"])
                path.write_bytes(code.encode())
            data = self.run_jeny("review", left, right, "--json", "--ai-preview")
            packet = data["ai"]["preview"]
            self.assertTrue(packet["limited"])
            self.assertEqual(len(packet["evidence"]), 2)
            for item in packet["evidence"]:
                self.assertIn("4   return ", item["code"])
                self.assertLessEqual(len(item["code"].splitlines()[0].encode()), 262)
                self.assertNotIn("\r", item["code"])

    def test_bad_replies(self):
        self.start_server()
        for body in [b"{}", b"no JSON", reply(NOTE, finish="length"), reply({**NOTE, "source": 4}),
                     reply(NOTE, NOTE, NOTE), b'{"choices":[{"message":{"content":"not JSON"}}]}']:
            self.server.body = body
            result = self.run_jeny(*REVIEW, *self.warm)["ai"]
            self.assertEqual(result["status"], "invalid")
            self.assertEqual(result["notes"], [])
        self.server.body = reply()
        self.assertEqual(self.run_jeny(*REVIEW, *self.warm)["ai"]["status"], "ok")

    def test_http_failures(self):
        self.start_server()
        self.server.body = b"PRIVATE_FAILURE"
        for status in (307, 503):
            self.server.status = status
            result = self.run_jeny("check", "demo", "--json", *self.warm, code=1)
            self.assertEqual(result["ai"]["status"], "unavailable")
            self.assertEqual(result["summary"]["findings"], 5)
        self.assertEqual(len(self.server.requests), 2)
        for bad in [b"Content-Length: 1000000\r\n\r\n", b"Content-Length: 20\r\n\r\n{}",
                    b"Transfer-Encoding: chunked\r\n\r\n", b"X: " + b"x" * 17000]:
            self.server.wire = b"HTTP/1.1 200 OK\r\n" + bad
            self.assertEqual(self.run_jeny(*REVIEW, *self.warm)["ai"]["status"], "invalid")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--offline"]:
        fake_launcher()
    else:
        unittest.main()
