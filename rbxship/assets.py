"""Content-hashed asset uploads: each file is uploaded once, and its id kept
in a lock file the game's build reads."""
from __future__ import annotations

import concurrent.futures as cf
import fnmatch
import hashlib
import json
import os
import threading
import urllib.request
from pathlib import Path

from .cloud import Client, CloudError
from .config import AssetGroup, ConfigError, Project

TYPES = {"images": "Image", "decals": "Decal", "models": "Model", "audio": "Audio"}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".bmp": "image/bmp", ".tga": "image/tga",
        ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".fbx": "model/fbx", ".rbxm": "model/x-rbxm",
        ".ogg": "audio/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac"}


class Lock:
    def __init__(self, path: str):
        self.path = path
        self.data = json.loads(Path(path).read_text()) if os.path.exists(path) else {}
        self.mu = threading.Lock()

    def get(self, k: str) -> dict:
        return self.data.get(k, {})

    def put(self, k: str, v: dict):
        with self.mu:
            self.data[k] = v
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=1, sort_keys=True)
            os.replace(tmp, self.path)


def files(project: Project, g: AssetGroup, only: list[str]) -> list[str]:
    d = project.root / g.dir
    if not d.is_dir():
        return []
    out = []
    for f in sorted(os.listdir(d)):
        ext = os.path.splitext(f)[1].lower()
        if ext not in MIME:
            continue
        if g.match and not any(fnmatch.fnmatch(f, m) for m in g.match):
            continue
        if only and not any(f.startswith(o) for o in only):
            continue
        out.append(str(d / f))
    return out


def upload(project: Project, client: Client, groups: list[str], only: list[str], log=print) -> int:
    if not project.creator:
        raise ConfigError("set [creator] user = <id> or group = <id> in rbxship.toml to upload assets")
    lock = Lock(str(project.root / project.lock))
    chosen = [g for g in project.assets if not groups or g.name in groups or g.kind in groups]
    if not chosen:
        raise ConfigError(f"no [[assets]] group named {', '.join(groups)} in rbxship.toml" if groups else "no [[assets]] groups in rbxship.toml")
    failed = 0
    for g in chosen:
        typ = TYPES[g.kind]

        def one(path: str) -> tuple[str, bool]:
            name = os.path.splitext(os.path.basename(path))[0]
            k = f"{typ}:{name}"
            with open(path, "rb") as fh:
                h = hashlib.sha1(fh.read()).hexdigest()
            cur = lock.get(k)
            new = False
            if cur.get("hash") != h:
                try:
                    r = client.create_asset(path, typ, MIME[os.path.splitext(path)[1].lower()], name, project.description, project.creator)
                except CloudError as e:
                    log(f"FAIL {name}: {e}")
                    return name, False
                st = r.get("moderationResult", {}).get("moderationState")
                cur = {"hash": h, "id": r["assetId"], "mod": st}
                lock.put(k, cur)
                new = True
                if st and st != "Approved":
                    log(f"note {name}: moderation {st}")
            if g.fetch_rbxm:
                out = project.root / g.fetch_rbxm / f"{name}.rbxm"
                if new or not out.exists():
                    out.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        with urllib.request.urlopen(client.asset_location(cur["id"]), timeout=120) as r, open(out, "wb") as f:
                            f.write(r.read())
                    except Exception as e:  # noqa: BLE001
                        log(f"fetch {name}: {e}")
            return name, True

        paths = files(project, g, only)
        with cf.ThreadPoolExecutor(max(1, min(g.workers, 8))) as ex:
            results = list(ex.map(one, paths))
        bad = sum(1 for _, ok in results if not ok)
        failed += bad
        log(f"{g.name}: {len(paths)} files, {bad} failed")
    return failed
