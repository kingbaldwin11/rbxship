"""Open Cloud over plain HTTPS: place versions, Luau execution, assets.

Standard library only. The key goes in a header and never on a command line.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid

API = os.environ.get("RBXSHIP_API_BASE", "https://apis.roblox.com")
RETRY = {429, 500, 502, 503, 504}


class CloudError(Exception):
    def __init__(self, status: int, body: str, what: str = ""):
        self.status, self.body = status, body
        hint = {
            401: " (the key is wrong, expired or revoked)",
            403: " (the key lacks a scope for this, or this universe/place is not on its allow list)",
            404: " (no such universe, place or version)",
        }.get(status, "")
        if "User is moderated" in body:
            hint = (" (the Roblox account that owns this key has a moderation action on it: sign in at roblox.com,"
                    " read and acknowledge the notice, or wait out the ban; Open Cloud refuses writes until then)")
        super().__init__(f"{what} failed: HTTP {status}{hint}: {body[:400]}")


class Client:
    def __init__(self, key: str, base: str = API, sleep=time.sleep):
        self.key, self.base, self.sleep = key, base.rstrip("/"), sleep

    def request(self, method: str, path: str, body: bytes | None = None, ctype: str | None = None,
                what: str = "", timeout: float = 300, retries: int = 6) -> tuple[int, bytes]:
        url = path if path.startswith("http") else self.base + path
        last: tuple[int, bytes] = (0, b"")
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body, method=method)
            req.add_header("x-api-key", self.key)
            req.add_header("User-Agent", "rbxship")
            if ctype:
                req.add_header("Content-Type", ctype)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                last = (e.code, e.read())
                e.close()
                if e.code not in RETRY or attempt == retries:
                    raise CloudError(e.code, last[1].decode("utf-8", "replace"), what or f"{method} {path}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = (0, str(e).encode())
                if attempt == retries:
                    raise CloudError(0, str(e), what or f"{method} {path}") from None
            self.sleep(min(60, 2 ** attempt + 1))
        raise CloudError(last[0], last[1].decode("utf-8", "replace"), what)

    def json(self, method: str, path: str, payload=None, what: str = "", **kw):
        body = json.dumps(payload).encode() if payload is not None else None
        _, out = self.request(method, path, body, "application/json" if body is not None else None, what, **kw)
        return json.loads(out) if out else {}

    # ---- places ----
    def upload_place(self, universe: int, place: int, rbxl: bytes, publish: bool) -> dict:
        kind = "Published" if publish else "Saved"
        _, out = self.request(
            "POST", f"/universes/v1/{universe}/places/{place}/versions?versionType={kind}",
            rbxl, "application/octet-stream", what=f"{kind.lower()} place {place}", retries=3,
        )
        return json.loads(out)

    # ---- Luau execution ----
    def run_luau(self, universe: int, place: int, version: int | None, script: str, timeout: str = "120s",
                 poll: float = 2.5, on_state=None) -> dict:
        at = f"/cloud/v2/universes/{universe}/places/{place}" + (f"/versions/{version}" if version else "")
        task = self.json("POST", at + "/luau-execution-session-tasks", {"script": script, "timeout": timeout}, what="start Luau task")
        path = task["path"]
        while True:
            self.sleep(poll)
            d = self.json("GET", "/cloud/v2/" + path, what="poll Luau task")
            if on_state:
                on_state(d.get("state"))
            if d.get("state") in ("COMPLETE", "FAILED", "CANCELLED"):
                break
        logs: list[str] = []
        token = ""
        while True:
            q = "?maxPageSize=10000" + (f"&pageToken={token}" if token else "")
            page = self.json("GET", "/cloud/v2/" + path + "/logs" + q, what="read Luau logs")
            for g in page.get("luauExecutionSessionTaskLogs", []):
                logs.extend(g.get("messages", []))
            token = page.get("nextPageToken") or ""
            if not token:
                break
        return {"state": d.get("state"), "output": d.get("output"), "error": d.get("error"), "logs": logs}

    # ---- assets ----
    def create_asset(self, path: str, asset_type: str, mime: str, name: str, description: str, creator: dict) -> dict:
        meta = {"assetType": asset_type, "displayName": name[:50], "description": description[:1000],
                "creationContext": {"creator": {("groupId" if "group" in creator else "userId"): str(creator.get("group") or creator.get("user"))}}}
        boundary = uuid.uuid4().hex
        with open(path, "rb") as f:
            data = f.read()
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"request\"\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"fileContent\"; filename=\"{os.path.basename(path)}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
        _, out = self.request("POST", "/assets/v1/assets", body, f"multipart/form-data; boundary={boundary}", what=f"upload {name}")
        op = json.loads(out)["path"]
        for i in range(120):
            self.sleep(1.5 if i < 10 else 4)
            s = self.json("GET", "/assets/v1/" + op, what=f"poll upload {name}")
            if s.get("done"):
                if "response" not in s:
                    raise CloudError(0, json.dumps(s)[:400], f"upload {name}")
                return s["response"]
        raise CloudError(0, "timed out waiting for the upload to finish", f"upload {name}")

    def asset_location(self, asset_id: int | str) -> str:
        d = self.json("GET", f"/asset-delivery-api/v1/assetId/{asset_id}", what=f"locate asset {asset_id}")
        return d["location"]
