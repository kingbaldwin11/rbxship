"""Offline tests: a fake Open Cloud server stands in for apis.roblox.com."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rbxship import cli, config, e2e, mcp  # noqa: E402
from rbxship.cloud import Client, CloudError  # noqa: E402

KEY = "test-key-" + "x" * 40


class Fake(BaseHTTPRequestHandler):
    state: dict = {}

    def log_message(self, *a):
        pass

    def reply(self, code: int, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        s = Fake.state
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        s.setdefault("calls", []).append((self.command, self.path, self.headers.get("x-api-key"), body[:200]))
        if self.headers.get("x-api-key") != KEY:
            return self.reply(401, {"message": "bad key"})
        if s.get("fail_next"):
            s["fail_next"] -= 1
            return self.reply(429, {"message": "slow down"})
        p = self.path
        if p.startswith("/universes/v1/") and "/versions?versionType=" in p:
            s["version"] = s.get("version", 0) + 1
            s["uploaded"] = body
            return self.reply(200, {"versionNumber": s["version"]})
        if p.endswith("/luau-execution-session-tasks") and self.command == "POST":
            s["script"] = json.loads(body)["script"]
            s["polls"] = 0
            return self.reply(200, {"path": "universes/1/places/2/versions/3/luau-execution-sessions/a/tasks/b"})
        if p.startswith("/cloud/v2/universes/1/places/2/versions/3/luau-execution-sessions/a/tasks/b/logs"):
            if "pageToken" not in p:
                return self.reply(200, {"luauExecutionSessionTaskLogs": [{"messages": s.get("logs1", ["hello"])}], "nextPageToken": "t2"})
            return self.reply(200, {"luauExecutionSessionTaskLogs": [{"messages": s.get("logs2", ["E2E PASS"])}]})
        if p.startswith("/cloud/v2/universes/1/places/2/versions/3/luau-execution-sessions/a/tasks/b"):
            s["polls"] += 1
            return self.reply(200, {"state": "PROCESSING" if s["polls"] < 2 else s.get("final", "COMPLETE"), "output": {"results": []}})
        if p == "/assets/v1/assets":
            s["asset_body"] = body
            return self.reply(200, {"path": "operations/op1"})
        if p == "/assets/v1/operations/op1":
            return self.reply(200, {"done": True, "response": {"assetId": "555", "moderationResult": {"moderationState": "Approved"}}})
        return self.reply(404, {"message": "no " + p})

    do_GET = do_POST = handle_any


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Fake.state = {}
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        r = self.root
        (r / "src/shared").mkdir(parents=True)
        (r / "src/client").mkdir()
        (r / "src/server").mkdir()
        (r / "test").mkdir()
        (r / "build").mkdir()
        (r / "src/shared/Net.luau").write_text('local EVENTS = {\n "Shot", -- c->s\n "Fx",\n}\nlocal FUNCS = { "Request" }\n')
        (r / "src/shared/Config.luau").write_text("--!strict\nreturn { speed = 3 }\n")
        (r / "src/client/init.client.luau").write_text("--!native\nprint('client')\n")
        (r / "src/client/Guns.luau").write_text("return 'c'\n")
        (r / "src/server/init.server.luau").write_text("print('server')\n")
        (r / "src/server/Guns.luau").write_text("local ls = 1; ls.Parent = p\nreturn 's'\n")
        (r / "test/e2e.luau").write_text("-- harness\nprint(RBXSHIP and 'has' or 'none')\n-- cut here\nprint('tail')\n")
        (r / "test/poses.luau").write_text("print('poses')\n")
        (r / "build/game.rbxl").write_bytes(b"<roblox>v1</roblox>")
        (r / "key").write_text(KEY + "\n")
        (r / "rbxship.toml").write_text(f'''
name = "game"
output = "build/game.rbxl"
[live]
universe = 1
place = 2
key_file = "{r / 'key'}"
[e2e]
rename = {{ "init.client" = "ClientMain", "init.server" = "ServerMain", "client/Guns" = "CGuns", "server/Guns" = "SGuns" }}
replace = [["ls.Parent = p", "ls.Parent = me"]]
[e2e.modes.poses]
cut = "-- cut here"
append = "test/poses.luau"
[creator]
user = 9
[[assets]]
kind = "images"
dir = "build/tex"
''')
        os.environ["RBXSHIP_API_BASE"] = self.base
        import rbxship.cloud as c
        c.API = self.base
        self._orig_client = cli.client
        cli.client = lambda p, t: Client(config.key(p, t), base=self.base, sleep=lambda s: None)
        for k in ("RBXSHIP_NO_PUBLISH", "RBXSHIP_TARGET", "RBXSHIP_API_KEY", "RBXSHIP_LIVE_API_KEY"):
            os.environ.pop(k, None)

    def tearDown(self):
        cli.client = self._orig_client
        self.tmp.cleanup()

    def run_cli(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        old = sys.stdout
        sys.stdout = out
        try:
            code = cli.main(["-C", str(self.root), *argv])
        finally:
            sys.stdout = old
        return code, out.getvalue()


class TestBundle(Base):
    def test_bundle_order_renames_strips_and_replaces(self):
        p = config.load(self.root)
        b = e2e.bundle(p)
        self.assertTrue(b.startswith("local RBXSHIP = { server = { "))
        self.assertIn('["SGuns"] = true', b)
        self.assertIn('["ServerMain"] = true', b)
        self.assertIn('{ name = "Shot", kind = "event" }', b)
        self.assertIn('{ name = "Request", kind = "function" }', b)
        self.assertNotIn("Net.luau", b)
        self.assertNotIn("SRC['Net']", b)
        order = [b.index(k) for k in ("SRC['Config']", "SRC['CGuns']", "SRC['ClientMain']", "SRC['SGuns']", "SRC['ServerMain']")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("--!strict", b)
        self.assertNotIn("--!native", b)
        self.assertIn("ls.Parent = me", b)

    def test_modes_cut_and_append(self):
        b = e2e.bundle(config.load(self.root), "poses")
        self.assertIn("print('poses')", b)
        self.assertNotIn("print('tail')", b)

    def test_no_injection_when_the_harness_does_not_ask(self):
        (self.root / "test/e2e.luau").write_text("print('plain')\n")
        self.assertTrue(e2e.bundle(config.load(self.root)).startswith("local SRC = {}\n"))

    def test_verdict(self):
        p = config.load(self.root)
        self.assertEqual(e2e.verdict(p, {"state": "COMPLETE", "logs": ["x", "E2E PASS"]})[0], True)
        self.assertEqual(e2e.verdict(p, {"state": "COMPLETE", "logs": ["ERROR boom", "E2E PASS"]})[0], False)
        self.assertEqual(e2e.verdict(p, {"state": "COMPLETE", "logs": ["E2E FAIL: 2 errors"]})[0], False)
        self.assertEqual(e2e.verdict(p, {"state": "COMPLETE", "logs": ["no verdict"]})[0], False)
        self.assertEqual(e2e.verdict(p, {"state": "FAILED", "logs": ["E2E PASS"], "error": "x"})[0], False)


class TestConfig(Base):
    def test_key_order(self):
        p = config.load(self.root)
        t = p.target()
        self.assertEqual(config.key(p, t), KEY)
        os.environ["RBXSHIP_API_KEY"] = "env-key"
        try:
            self.assertEqual(config.key(p, t), "env-key")
            os.environ["RBXSHIP_LIVE_API_KEY"] = "live-key"
            self.assertEqual(config.key(p, t), "live-key")
        finally:
            os.environ.pop("RBXSHIP_API_KEY", None)
            os.environ.pop("RBXSHIP_LIVE_API_KEY", None)

    def test_missing_target(self):
        p = config.load(self.root)
        with self.assertRaises(config.ConfigError):
            p.target("test")

    def test_init_writes_a_loadable_config(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cli.main(["-C", d, "init", "--universe", "5", "--place", "6"]), 0)
            p = config.load(d)
            self.assertEqual(p.target().place, 6)
            self.assertEqual(p.e2e.fail, r"^E2E FAIL|^ERROR\b")
            self.assertIn("RBXSHIP.remotes", (Path(d) / "test/e2e.luau").read_text())


class TestCloud(Base):
    def test_retries_on_429_then_succeeds(self):
        Fake.state["fail_next"] = 2
        c = Client(KEY, base=self.base, sleep=lambda s: None)
        self.assertEqual(c.upload_place(1, 2, b"x", publish=False)["versionNumber"], 1)

    def test_bad_key_is_a_clear_error(self):
        c = Client("wrong", base=self.base, sleep=lambda s: None)
        with self.assertRaises(CloudError) as e:
            c.upload_place(1, 2, b"x", publish=False)
        self.assertIn("401", str(e.exception))
        self.assertIn("revoked", str(e.exception))

    def test_luau_polls_and_reads_every_log_page(self):
        Fake.state.update(logs1=["a", "b"], logs2=["c"])
        c = Client(KEY, base=self.base, sleep=lambda s: None)
        r = c.run_luau(1, 2, 3, "print(1)")
        self.assertEqual(r["state"], "COMPLETE")
        self.assertEqual(r["logs"], ["a", "b", "c"])

    def test_key_only_in_header(self):
        c = Client(KEY, base=self.base, sleep=lambda s: None)
        c.upload_place(1, 2, b"body", publish=False)
        method, path, key, body = Fake.state["calls"][-1]
        self.assertEqual(key, KEY)
        self.assertNotIn(KEY, path)


class TestFlow(Base):
    def test_publish_refused_until_this_build_passed_e2e(self):
        code, out = self.run_cli("publish")
        self.assertEqual(code, 4)
        self.assertIn("has not passed", out)
        self.assertEqual(self.run_cli("save")[0], 0)
        Fake.state["version"] = 2  # next save is v3, which the fake's task path names
        code, out = self.run_cli("e2e")
        self.assertEqual(code, 0, out)
        self.assertIn("E2E PASS", out)
        # the e2e ran against the saved version
        self.assertTrue(any("/versions/1/luau-execution-session-tasks" in c[1] for c in Fake.state["calls"]))
        code, out = self.run_cli("publish")
        self.assertEqual(code, 0, out)
        self.assertIn("versionType=Published", Fake.state["calls"][-1][1])
        # a rebuilt place is a different build: refused again
        (self.root / "build/game.rbxl").write_bytes(b"<roblox>v2</roblox>")
        self.assertEqual(self.run_cli("publish")[0], 4)

    def test_failing_e2e_exits_nonzero_and_does_not_clear_publish(self):
        self.run_cli("save")
        Fake.state["logs2"] = ["E2E FAIL: 3 errors"]
        code, out = self.run_cli("e2e")
        self.assertEqual(code, 1)
        self.assertEqual(self.run_cli("publish")[0], 4)

    def test_no_publish_env(self):
        os.environ["RBXSHIP_NO_PUBLISH"] = "1"
        try:
            code, out = self.run_cli("publish", "--force")
            self.assertEqual(code, 3)
        finally:
            os.environ.pop("RBXSHIP_NO_PUBLISH")

    def test_ship_stops_at_the_first_failure(self):
        (self.root / "rbxship.toml").write_text((self.root / "rbxship.toml").read_text().replace('output = "build/game.rbxl"', 'output = "build/game.rbxl"\nbuild = "false"'))
        code, out = self.run_cli("ship", "--no-check")
        self.assertEqual(code, 1)
        self.assertIn("stopped at build", out)
        self.assertFalse(any("versions" in c[1] for c in Fake.state.get("calls", [])))

    def test_upload_hashes_and_skips_unchanged(self):
        (self.root / "build/tex").mkdir()
        (self.root / "build/tex/wall.png").write_bytes(b"\x89PNG fake")
        self.assertEqual(self.run_cli("upload")[0], 0)
        lock = json.loads((self.root / "assets/lock.json").read_text())
        self.assertEqual(lock["Image:wall"]["id"], "555")
        self.assertIn(b'"userId": "9"', Fake.state["asset_body"])
        n = len(Fake.state["calls"])
        self.assertEqual(self.run_cli("upload")[0], 0)
        self.assertEqual(len(Fake.state["calls"]), n)


class TestMcp(Base):
    def test_lists_and_calls_tools(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {"project": str(self.root)}}},
            {"jsonrpc": "2.0", "id": 4, "method": "nope"},
        ]
        inp = io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n")
        out = io.StringIO()
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        old = os.environ.copy()
        os.environ.update(env)
        try:
            mcp.serve(None, inp, out)
        finally:
            os.environ.clear()
            os.environ.update(old)
        replies = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "rbxship")
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        self.assertTrue({"save", "e2e", "publish", "ship", "run"} <= names)
        self.assertFalse(replies[2]["result"]["isError"], replies[2])
        self.assertIn("universe 1 place 2", replies[2]["result"]["content"][0]["text"])
        self.assertIn("error", replies[3])


if __name__ == "__main__":
    unittest.main()
