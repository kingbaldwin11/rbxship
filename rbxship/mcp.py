"""rbxship as an MCP server over stdio (JSON-RPC 2.0, one message per line).

Each tool runs the CLI in the project folder and answers with its output, so
the agent sees exactly what a person at the terminal would. `publish` keeps
the CLI's rule: only a build that passed e2e goes live.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from . import __version__

PROTOCOL = "2025-06-18"
TARGET = {"type": "string", "enum": ["live", "test"], "description": "Which place: live, or the private test copy. Default: $RBXSHIP_TARGET, else live."}
PROJECT = {"type": "string", "description": "Project folder holding rbxship.toml (default: the server's folder)."}

TOOLS = [
    {"name": "status", "description": "What is built, saved, tested and published for this Roblox project, and whether keys are present.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}, "args": lambda a: ["status"]},
    {"name": "build", "description": "Build the place file (the project's build command, or rojo build).",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}, "args": lambda a: ["build"]},
    {"name": "check", "description": "Type-check the Luau sources with luau-lsp and a Rojo sourcemap. Non-zero means type errors.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT, "paths": {"type": "array", "items": {"type": "string"}}}},
     "args": lambda a: ["check", *a.get("paths", [])]},
    {"name": "save", "description": "Upload the built place as a saved version nobody plays; e2e and run then test that version.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT, "target": TARGET}}, "args": lambda a: ["save", *_t(a)]},
    {"name": "e2e", "description": "Run the project's end-to-end harness inside the saved place on Roblox's servers (real engine: physics, UI, remotes). Passes only if the task completes with the pass line and no fail line. Save first.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT, "target": TARGET, "timeout": {"type": "string", "description": "e.g. 300s"}}},
     "args": lambda a: ["e2e", *_t(a), *(["--timeout", a["timeout"]] if a.get("timeout") else [])]},
    {"name": "run", "description": "Run a Luau script inside the saved place (server context) and return its log. Use it to inspect the live DataModel or try code in the engine.",
     "inputSchema": {"type": "object", "required": ["script"], "properties": {"project": PROJECT, "target": TARGET, "script": {"type": "string", "description": "Luau source"}, "timeout": {"type": "string"}}},
     "args": lambda a: ["run", "-", *_t(a), "--timeout", a.get("timeout", "120s")], "stdin": lambda a: a["script"]},
    {"name": "ship", "description": "Build, check, save to the test place (if configured, else live), run e2e, and publish live only if every step passed. Stops at the first failure.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT, "publish": {"type": "boolean", "description": "false: stop after e2e"}}},
     "args": lambda a: ["ship", *([] if a.get("publish", True) else ["--no-publish"])]},
    {"name": "publish", "description": "Publish the current build live. Refused unless this exact build passed e2e, and wherever RBXSHIP_NO_PUBLISH is set.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT}}, "args": lambda a: ["publish"]},
    {"name": "upload", "description": "Upload changed asset files (images, models, audio) listed under [[assets]]; their ids go to the lock file.",
     "inputSchema": {"type": "object", "properties": {"project": PROJECT, "groups": {"type": "array", "items": {"type": "string"}}}},
     "args": lambda a: ["upload", *a.get("groups", [])]},
]


def _t(a: dict) -> list[str]:
    return ["--target", a["target"]] if a.get("target") else []


def call(tool: dict, args: dict, root: str | None) -> dict:
    cwd = args.get("project") or root or os.getcwd()
    argv = [sys.executable, "-m", "rbxship", "-C", cwd, *tool["args"](args)]
    try:
        r = subprocess.run(argv, input=tool.get("stdin", lambda a: None)(args), capture_output=True, text=True, timeout=1800, cwd=cwd)
        text, code = (r.stdout + (("\n" + r.stderr) if r.stderr.strip() else "")).strip(), r.returncode
    except subprocess.TimeoutExpired:
        text, code = "rbxship: timed out after 30 minutes", 124
    if len(text) > 60_000:
        text = text[:20_000] + f"\n... {len(text) - 50_000} characters left out ...\n" + text[-30_000:]
    return {"content": [{"type": "text", "text": text or f"(exit {code})"}], "isError": code != 0}


def serve(root: str | None = None, inp=sys.stdin, out=sys.stdout) -> int:
    by_name = {t["name"]: t for t in TOOLS}

    def send(msg: dict):
        out.write(json.dumps(msg) + "\n")
        out.flush()

    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            continue  # notifications
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", PROTOCOL), "capabilities": {"tools": {}},
                   "serverInfo": {"name": "rbxship", "version": __version__},
                   "instructions": "Roblox build/test/publish without Studio. Usual order: build, check, save, e2e, then publish (or ship for all of it). e2e and run execute in the saved place version on Roblox servers."}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [{k: t[k] for k in ("name", "description", "inputSchema")} for t in TOOLS]}
        elif method == "tools/call":
            t = by_name.get(params.get("name"))
            if not t:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {params.get('name')}"}})
                continue
            res = call(t, params.get("arguments") or {}, root)
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}})
            continue
        send({"jsonrpc": "2.0", "id": mid, "result": res})
    return 0
