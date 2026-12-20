"""End-to-end tests in the real engine, with no Studio and no client.

The game's client and server modules are bundled into one script, each module
a function in a `SRC` table, followed by the project's harness. The harness
fakes the parts only a real client has (the local player, input, remotes
joined back to back, an in-memory DataStore) and drives the game with scripted
keys and mouse. Open Cloud's Luau execution runs that script inside a server
of the saved place, so instances, terrain, physics, raycasts and UI are real.
"""
from __future__ import annotations

import re
from pathlib import Path

from .config import Project


def module_key(project: Project, side: str, name: str) -> str:
    r = project.e2e.rename
    return r.get(f"{side}/{name}", r.get(name, name))


def remotes(project: Project) -> list[tuple[str, str]]:
    """Remote names from the Net module: quoted names in its EVENTS, FUNCS,
    UNRELIABLE or NAMES tables (kind: event, function, unreliable)."""
    if not project.e2e.net:
        return []
    p = project.root / project.e2e.net
    if not p.exists():
        return []
    src = re.sub(r"--[^\n]*", "", p.read_text())
    out: list[tuple[str, str]] = []
    for table, kind in (("EVENTS", "event"), ("NAMES", "event"), ("FUNCS", "function"), ("FUNCTIONS", "function"), ("UNRELIABLE", "unreliable")):
        m = re.search(rf"\b{table}\s*=\s*\{{(.*?)\}}", src, re.S)
        if m:
            out += [(n, kind) for n in re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', m.group(1))]
    return out


def bundle(project: Project, mode: str | None = None) -> str:
    e = project.e2e
    out: list[str] = []
    for d in e.sources:
        side = Path(d).name
        for f in sorted((project.root / d).glob("*.luau")):
            n = f.name[: -len(".luau")]
            if n in e.skip:
                continue
            src = f.read_text()
            for s in e.strip:
                src = src.replace(s, "")
            for a, b in e.replace:
                src = src.replace(a, b)
            out.append(f"SRC[{module_key(project, side, n)!r}] = function(script, game, require)\n{src}\nend")
    harness = (project.root / e.harness).read_text()
    if mode:
        m = e.modes.get(mode)
        if not m:
            raise SystemExit(f"no e2e mode {mode!r} (have: {', '.join(e.modes) or 'none'})")
        if m.get("cut"):
            harness = harness[: harness.index(m["cut"])]
        if m.get("append"):
            harness += (project.root / m["append"]).read_text()
    head = ""
    if "RBXSHIP" in harness:
        server = sorted(module_key(project, Path(e.server).name, f.name[:-5]) for f in (project.root / e.server).glob("*.luau"))
        rem = ", ".join(f'{{ name = "{n}", kind = "{k}" }}' for n, k in remotes(project))
        head = "local RBXSHIP = { server = { " + ", ".join(f'["{s}"] = true' for s in server) + " }, remotes = { " + rem + " } }\n"
    return head + "local SRC = {}\n" + "\n".join(out) + "\n" + harness


def verdict(project: Project, result: dict) -> tuple[bool, str]:
    """Pass only when the task completed, the pass line is there and no fail line is."""
    logs = "\n".join(result.get("logs", []))
    if result.get("state") != "COMPLETE":
        return False, f"Luau task {result.get('state')}: {str(result.get('error'))[:500]}"
    if project.e2e.fail and re.search(project.e2e.fail, logs, re.M):
        line = re.search(rf".*(?:{project.e2e.fail}).*", logs, re.M)
        return False, f"fail line: {line.group(0)[:300] if line else project.e2e.fail}"
    if project.e2e.pass_ and not re.search(project.e2e.pass_, logs, re.M):
        return False, f"no line matching /{project.e2e.pass_}/ in the log"
    return True, "passed"
