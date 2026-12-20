"""rbxship: build, test and publish Roblox places from the command line, no Studio."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from importlib import resources
from pathlib import Path

from . import __version__, assets, config, e2e
from .cloud import Client, CloudError
from .config import ConfigError, Project, Target


def say(*a):
    print(*a, flush=True)


def client(p: Project, t: Target) -> Client:
    return Client(config.key(p, t))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1))


def tested_file(p: Project) -> Path:
    return p.root / "build" / ".rbxship-tested.json"


# ---- commands ----

def cmd_build(p: Project, a) -> int:
    if p.build:
        say(f"$ {p.build}")
        return subprocess.call(p.build, shell=True, cwd=p.root)
    p.rbxl.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.call([p.tool("rojo"), "build", p.project_file, "-o", p.output], cwd=p.root)


def cmd_check(p: Project, a) -> int:
    rojo, lsp = p.tool("rojo"), p.tool("luau-lsp")
    (p.root / "build").mkdir(exist_ok=True)
    r = subprocess.call([rojo, "sourcemap", p.project_file, "-o", "build/sourcemap.json"], cwd=p.root, stdout=subprocess.DEVNULL)
    if r:
        return r
    argv = [lsp, "analyze", "--sourcemap=build/sourcemap.json", "--no-strict-dm-types", "--flag:LuauSolverV2=false"]
    types = Path(lsp).parent / "globalTypes.d.luau"
    if types.exists():
        argv.append(f"--definitions={types}")
    return subprocess.call(argv + (a.paths or ["src"]), cwd=p.root)


def cmd_save(p: Project, a, publish: bool = False) -> int:
    t = p.target(a.target)
    if not p.rbxl.exists():
        raise ConfigError(f"{p.output} is missing: run `rbxship build` first")
    data = p.rbxl.read_bytes()
    r = client(p, t).upload_place(t.universe, t.place, data, publish=publish)
    v = r.get("versionNumber")
    say(f"{'published' if publish else 'saved'} {p.output} to [{t.name}] place {t.place} as version {v}")
    st = {"version": v, "sha": hashlib.sha256(data).hexdigest(), "published": publish, "t": time.time()}
    write_json(p.state_file(t), st)
    return 0


def cmd_publish(p: Project, a) -> int:
    t = p.target(a.target or "live")
    if os.environ.get("RBXSHIP_NO_PUBLISH"):
        say("rbxship: publishing is switched off here (RBXSHIP_NO_PUBLISH). Open a pull request; a person publishes.")
        return 3
    if not t.can_publish:
        say(f"rbxship: [{t.name}] has publish = false in {config.CONFIG}.")
        return 3
    if not p.rbxl.exists():
        raise ConfigError(f"{p.output} is missing: run `rbxship build` first")
    h = sha(p.rbxl)
    rec = read_json(tested_file(p)).get(h)
    if not rec and not a.force:
        say(f"rbxship: {p.output} as it is now has not passed `rbxship e2e`. Run `rbxship save && rbxship e2e`, "
            "or `rbxship ship` to do it all in order. (--force skips this check.)")
        return 4
    if rec:
        say(f"e2e passed on this build ({time.strftime('%H:%M', time.localtime(rec['t']))}, [{rec['target']}] v{rec['version']})")
    return cmd_save(p, a, publish=True)


def run_script(p: Project, t: Target, script: str, timeout: str, published: bool = False) -> dict:
    st = read_json(p.state_file(t))
    version = None if published else st.get("version")
    if not published and version is None:
        say(f"note: nothing saved to [{t.name}] by rbxship yet; running against the published place")
    seen = []

    def on_state(s):
        if s and (not seen or seen[-1] != s):
            seen.append(s)
            say(f"[{t.name}] task {s.lower()}")

    return client(p, t).run_luau(t.universe, t.place, version, script, timeout, on_state=on_state)


def print_result(r: dict):
    for line in r["logs"]:
        say(line)
    say(r["state"], json.dumps(r.get("output") or r.get("error"))[:3000])


def cmd_run(p: Project, a) -> int:
    t = p.target(a.target)
    src = sys.stdin.read() if a.script == "-" else Path(a.script).read_text()
    r = run_script(p, t, src, a.timeout, a.published)
    print_result(r)
    return 0 if r["state"] == "COMPLETE" else 1


def cmd_e2e(p: Project, a) -> int:
    t = p.target(a.target)
    body = e2e.bundle(p, a.mode)
    out = p.root / "build" / "e2e_bundle.luau"
    out.parent.mkdir(exist_ok=True)
    out.write_text(body)
    st = read_json(p.state_file(t))
    r = run_script(p, t, body, a.timeout or p.e2e.timeout)
    print_result(r)
    ok, why = e2e.verdict(p, r)
    if a.mode:
        say(f"rbxship: e2e mode {a.mode} {'ran' if r['state'] == 'COMPLETE' else 'failed'} (modes are not a release check)")
        return 0 if r["state"] == "COMPLETE" else 1
    if ok and st.get("sha") and p.rbxl.exists() and sha(p.rbxl) == st["sha"]:
        rec = read_json(tested_file(p))
        rec[st["sha"]] = {"target": t.name, "version": st.get("version"), "t": time.time()}
        write_json(tested_file(p), dict(list(rec.items())[-20:]))
    elif ok:
        say(f"note: {p.output} differs from what was saved to [{t.name}]; this pass does not clear it for publish")
    say(f"rbxship: E2E {'PASS' if ok else 'FAIL'} ({why})")
    return 0 if ok else 1


def cmd_ship(p: Project, a) -> int:
    """build, check, save to the test target (else live), e2e, then publish live."""
    test_target = a.target or ("test" if "test" in p.targets else "live")
    steps = [("build", lambda: cmd_build(p, a))]
    if not a.no_check:
        steps.append(("check", lambda: cmd_check(p, argparse.Namespace(paths=None))))
    ns = argparse.Namespace(**{**vars(a), "target": test_target, "mode": None, "timeout": None})
    steps += [(f"save [{test_target}]", lambda: cmd_save(p, ns)), ("e2e", lambda: cmd_e2e(p, ns))]
    if not a.no_publish:
        steps.append(("publish [live]", lambda: cmd_publish(p, argparse.Namespace(target="live", force=False))))
    for name, f in steps:
        say(f"== {name}")
        r = f()
        if r:
            say(f"rbxship: stopped at {name} (exit {r}); nothing after it ran")
            return r
    return 0


def cmd_upload(p: Project, a) -> int:
    t = p.target(a.target)
    return 1 if assets.upload(p, client(p, t), a.groups, a.only or [], log=say) else 0


def cmd_status(p: Project, a) -> int:
    say(f"{p.name}: {p.root}")
    h = sha(p.rbxl) if p.rbxl.exists() else None
    say(f"  build    {p.output}{'' if h else ' (missing)'}")
    for t in p.targets.values():
        st = read_json(p.state_file(t))
        k = "found" if _has_key(p, t) else "MISSING"
        last = f"v{st['version']} {'published' if st.get('published') else 'saved'} {time.strftime('%Y-%m-%d %H:%M', time.localtime(st['t']))}" if st else "nothing yet"
        same = "" if not st or not h else (" (= current build)" if st.get("sha") == h else " (older build)")
        say(f"  [{t.name}]  universe {t.universe} place {t.place}, key {k}, last {last}{same}")
    rec = read_json(tested_file(p)).get(h or "")
    say(f"  e2e      {'passed on the current build' if rec else 'not passed on the current build'}")
    return 0


def _has_key(p: Project, t: Target) -> bool:
    try:
        config.key(p, t)
        return True
    except ConfigError:
        return False


def cmd_doctor(p: Project, a) -> int:
    bad = 0
    for tool in ("rojo", "luau-lsp", "lune"):
        try:
            say(f"ok    {tool}: {p.tool(tool)}")
        except ConfigError as e:
            say(f"{'warn' if tool == 'lune' else 'FAIL'}  {e}")
            bad += tool != "lune"
    for t in p.targets.values():
        try:
            c = client(p, t)
        except ConfigError as e:
            say(f"FAIL  [{t.name}] {e}")
            bad += 1
            continue
        try:
            c.json("GET", f"/cloud/v2/universes/{t.universe}/places/{t.place}", what="read place")
            say(f"ok    [{t.name}] key reads place {t.place}")
        except CloudError as e:
            say(f"warn  [{t.name}] reading the place: {e} (a key with only place-write and Luau-execution scopes can still save and test)")
        if os.environ.get("RBXSHIP_NO_PUBLISH"):
            say(f"note  RBXSHIP_NO_PUBLISH is set: publish is refused here")
    return 1 if bad else 0


TOML = '''# rbxship: https://github.com/kingbaldwin11/rbxship
name = "{name}"
project = "default.project.json"   # Rojo project
output = "build/{name}.rbxl"
# build = "lune run tools/build.luau"  # default: rojo build <project> -o <output>

[live]                  # the place players get
universe = {universe}
place = {place}
# key_file = "~/.config/rbxship/{name}.key"   # or RBXSHIP_LIVE_API_KEY / RBXSHIP_API_KEY

# [test]                # a private copy for agents and CI; its key reaches only this place
# universe = 0
# place = 0
# publish = false

[e2e]
harness = "test/e2e.luau"
sources = ["src/shared", "src/client", "src/server"]
server = "src/server"
timeout = "280s"
pass = "^E2E PASS"
fail = "^E2E FAIL|^ERROR\\\\b"

# [creator]             # who owns uploaded assets
# user = 0

# [[assets]]
# kind = "images"       # images | decals | models | audio
# dir = "build/tex"
'''


def cmd_init(a) -> int:
    root = Path(a.dir or os.getcwd()).resolve()
    cfg = root / config.CONFIG
    if cfg.exists() and not a.force:
        say(f"{cfg} exists (--force to overwrite)")
        return 1
    name = a.name or root.name
    cfg.write_text(TOML.format(name=name, universe=a.universe or 0, place=a.place or 0))
    say(f"wrote {cfg}")
    h = root / "test" / "e2e.luau"
    if not h.exists():
        h.parent.mkdir(exist_ok=True)
        h.write_text(resources.files("rbxship").joinpath("templates/e2e.luau").read_text())
        say(f"wrote {h} (a starting harness: fill in the test section)")
    gi = root / ".gitignore"
    if gi.exists() and "build/" not in gi.read_text().split():
        say("note: add build/ to .gitignore (rbxship keeps its state there)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rbxship", description=__doc__)
    ap.add_argument("--version", action="version", version=f"rbxship {__version__}")
    ap.add_argument("-C", dest="dir", help="project folder (default: here or above)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    tgt = argparse.ArgumentParser(add_help=False)
    tgt.add_argument("--target", "-t", help="live or test (default: $RBXSHIP_TARGET, else live)")

    s = sub.add_parser("init", help="write rbxship.toml and a starting e2e harness")
    s.add_argument("--name"); s.add_argument("--universe", type=int); s.add_argument("--place", type=int); s.add_argument("--force", action="store_true")
    sub.add_parser("build", help="build the place file")
    s = sub.add_parser("check", help="type-check with luau-lsp and a Rojo sourcemap"); s.add_argument("paths", nargs="*")
    sub.add_parser("save", parents=[tgt], help="upload the build as a saved version nobody plays")
    s = sub.add_parser("publish", parents=[tgt], help="publish the build live (only after it passed e2e)"); s.add_argument("--force", action="store_true")
    s = sub.add_parser("run", parents=[tgt], help="run a Luau script inside the saved place and print its log")
    s.add_argument("script", help="file, or - for stdin"); s.add_argument("--timeout", default="120s"); s.add_argument("--published", action="store_true")
    s = sub.add_parser("e2e", parents=[tgt], help="run the end-to-end harness in the saved place")
    s.add_argument("mode", nargs="?"); s.add_argument("--timeout")
    s = sub.add_parser("ship", parents=[tgt], help="build, check, save, e2e, publish: stops at the first failure")
    s.add_argument("--no-check", action="store_true"); s.add_argument("--no-publish", action="store_true")
    s = sub.add_parser("upload", parents=[tgt], help="upload changed assets; ids go to the lock file")
    s.add_argument("groups", nargs="*"); s.add_argument("--only", nargs="*")
    sub.add_parser("status", help="what is built, saved, tested and published")
    sub.add_parser("doctor", help="check tools, keys and access")
    sub.add_parser("mcp", help="serve rbxship to agents over MCP (stdio)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            return cmd_init(a)
        if a.cmd == "mcp":
            from . import mcp
            return mcp.serve(a.dir)
        p = config.load(a.dir)
        return {
            "build": cmd_build, "check": cmd_check, "save": cmd_save, "publish": cmd_publish, "run": cmd_run,
            "e2e": cmd_e2e, "ship": cmd_ship, "upload": cmd_upload, "status": cmd_status, "doctor": cmd_doctor,
        }[a.cmd](p, a)
    except (ConfigError, CloudError) as e:
        say(f"rbxship: {e}")
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
