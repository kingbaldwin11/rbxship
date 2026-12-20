"""rbxship.toml: where a project's place, build and tests are described.

Keys never live in this file. They come from the environment or a key file
outside the repository (see `key()`).
"""
from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG = "rbxship.toml"


class ConfigError(Exception):
    pass


@dataclass
class Target:
    name: str
    universe: int
    place: int
    key_file: str | None = None
    key_env: str | None = None
    can_publish: bool = True


@dataclass
class E2E:
    harness: str = "test/e2e.luau"
    sources: list[str] = field(default_factory=lambda: ["src/shared", "src/client", "src/server"])
    server: str = "src/server"
    net: str | None = "src/shared/Net.luau"
    skip: list[str] = field(default_factory=lambda: ["Net"])
    rename: dict[str, str] = field(default_factory=lambda: {"init.client": "ClientMain", "init.server": "ServerMain"})
    replace: list[list[str]] = field(default_factory=list)
    strip: list[str] = field(default_factory=lambda: ["--!strict", "--!native", "--!nonstrict"])
    timeout: str = "280s"
    pass_: str = r"^E2E PASS"
    fail: str = r"^E2E FAIL|^ERROR\b"
    modes: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class AssetGroup:
    name: str
    kind: str  # images | models | audio | decals
    dir: str
    match: list[str] = field(default_factory=list)
    fetch_rbxm: str | None = None
    workers: int = 4


@dataclass
class Project:
    root: Path
    name: str
    project_file: str
    output: str
    build: str | None
    targets: dict[str, Target]
    e2e: E2E
    assets: list[AssetGroup]
    lock: str
    creator: dict[str, int]
    description: str
    tools_dir: str | None

    @property
    def rbxl(self) -> Path:
        return self.root / self.output

    def target(self, name: str | None = None) -> Target:
        name = name or os.environ.get("RBXSHIP_TARGET") or "live"
        if name not in self.targets:
            have = ", ".join(self.targets) or "none"
            raise ConfigError(f"no [{name}] target in {CONFIG} (have: {have})")
        return self.targets[name]

    def state_file(self, target: Target) -> Path:
        return self.root / "build" / f".rbxship-{target.name}.json"

    def tool(self, name: str) -> str:
        """Finds rojo, lune, luau-lsp: tools_dir, $RBXSHIP_TOOLS, PATH, then common install folders."""
        dirs = [self.tools_dir, os.environ.get("RBXSHIP_TOOLS")]
        for d in dirs:
            if d:
                p = Path(os.path.expanduser(d)) / name
                if p.exists():
                    return str(p)
        found = shutil.which(name)
        if found:
            return found
        for d in ("~/.rokit/bin", "~/.aftman/bin", "~/.foreman/bin", "~/.local/share/roblox-tools", "~/.cargo/bin"):
            p = Path(os.path.expanduser(d)) / name
            if p.exists():
                return str(p)
        raise ConfigError(f"{name} not found: install it (rokit/aftman/cargo), put it on PATH, or set tools_dir in {CONFIG}")


def find(start: str | os.PathLike | None = None) -> Path:
    d = Path(start or os.getcwd()).resolve()
    for p in (d, *d.parents):
        if (p / CONFIG).exists():
            return p
    raise ConfigError(f"no {CONFIG} here or above {d}. Run `rbxship init` in the project folder.")


def load(start: str | os.PathLike | None = None) -> Project:
    root = find(start)
    with open(root / CONFIG, "rb") as f:
        raw = tomllib.load(f)
    name = raw.get("name") or root.name
    targets: dict[str, Target] = {}
    for tname in ("live", "test"):
        t = raw.get(tname)
        if not t:
            continue
        if "universe" not in t or "place" not in t:
            raise ConfigError(f"[{tname}] in {CONFIG} needs universe and place ids")
        targets[tname] = Target(
            name=tname,
            universe=int(t["universe"]),
            place=int(t["place"]),
            key_file=t.get("key_file"),
            key_env=t.get("key_env"),
            can_publish=bool(t.get("publish", True)),
        )
    e = raw.get("e2e", {})
    e2e = E2E()
    for k, v in e.items():
        attr = "pass_" if k == "pass" else k
        if not hasattr(e2e, attr):
            raise ConfigError(f"unknown key e2e.{k} in {CONFIG}")
        setattr(e2e, attr, v)
    assets = []
    for a in raw.get("assets", []):
        kind = a.get("kind", "")
        if kind not in ("images", "decals", "models", "audio"):
            raise ConfigError(f"assets kind must be images, decals, models or audio (got {kind!r})")
        assets.append(AssetGroup(
            name=a.get("name", kind), kind=kind, dir=a["dir"],
            match=a.get("match", []), fetch_rbxm=a.get("fetch_rbxm"), workers=int(a.get("workers", 4)),
        ))
    creator = raw.get("creator", {})
    return Project(
        root=root,
        name=name,
        project_file=raw.get("project", "default.project.json"),
        output=raw.get("output", f"build/{name}.rbxl"),
        build=raw.get("build"),
        targets=targets,
        e2e=e2e,
        assets=assets,
        lock=raw.get("lock", "assets/lock.json"),
        creator={k: int(v) for k, v in creator.items()},
        description=raw.get("description", f"{name} asset"),
        tools_dir=raw.get("tools_dir"),
    )


def key(project: Project, target: Target) -> str:
    """The Open Cloud key for a target. Order: the target's key_env, then
    RBXSHIP_<TARGET>_API_KEY, then RBXSHIP_API_KEY, then the target's key_file,
    then ~/.config/rbxship/<name>-<target>.key and ~/.config/rbxship/<name>.key."""
    envs = [target.key_env, f"RBXSHIP_{target.name.upper()}_API_KEY", "RBXSHIP_API_KEY"]
    for e in envs:
        if e and os.environ.get(e):
            return os.environ[e].strip()
    files = [target.key_file, f"~/.config/rbxship/{project.name}-{target.name}.key", f"~/.config/rbxship/{project.name}.key"]
    for f in files:
        if f:
            p = Path(os.path.expanduser(f))
            if p.exists():
                return p.read_text().strip()
    raise ConfigError(
        f"no Open Cloud key for [{target.name}]: set RBXSHIP_{target.name.upper()}_API_KEY, "
        f"or key_file under [{target.name}] in {CONFIG}, or write ~/.config/rbxship/{project.name}.key"
    )
