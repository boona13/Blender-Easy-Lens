# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated stdlib ComfyUI client, no bpy. Runs only after explicit submission."""

import json, sys, struct, time, uuid, re
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def endpoint(url):
    p = urlsplit(url)
    if (
        p.scheme not in ("https", "http")
        or not p.hostname
        or p.username is not None
        or p.query
        or p.fragment
        or (p.scheme == "http" and p.hostname not in ("127.0.0.1", "localhost", "::1"))
    ):
        raise ValueError("Use local HTTP or remote HTTPS without credentials, query or fragment.")
    return url.rstrip("/")


def request(url, data=None, limit=8 * 1024**2):
    r = Request(
        url,
        data=json.dumps(data).encode() if data != None else None,
        headers={"Content-Type": "application/json"},
    )
    with build_opener(NoRedirect).open(r, timeout=20) as f:
        blob = f.read(limit + 1)
        if len(blob) > limit:
            raise ValueError("Response too large.")
        # POST /queue acknowledges deletion with an empty HTTP 200 response.
    if data is not None and url.endswith("/queue") and not blob.strip():
        return {}
    return json.loads(blob) if limit == 8 * 1024**2 else blob


def check_glb(blob):
    if len(blob) > 64 * 1024**2 or len(blob) < 20:
        raise ValueError("Expected GLB up to 64 MiB.")
    magic, version, total, n, kind = struct.unpack_from("<4sIII4s", blob)
    if magic != b"glTF" or version != 2 or total != len(blob) or kind != b"JSON" or n > 8 * 1024**2:
        raise ValueError("Invalid GLB 2.0.")
    data = json.loads(blob[20 : 20 + n])
    for i in data.get("buffers", []) + data.get("images", []):
        if "uri" in i:
            raise ValueError("Use a self-contained GLB with embedded buffer views.")


def workflow(p):
    if p.stat().st_size > 4 * 1024**2:
        raise ValueError("Use workflow JSON under 4 MiB.")
    g = json.loads(p.read_text(encoding="utf-8"))
    if (
        not isinstance(g, dict)
        or not g
        or not all(
            isinstance(n, dict) and isinstance(n.get("class_type"), str) and isinstance(n.get("inputs"), dict)
            for n in g.values()
        )
    ):
        raise ValueError("Choose a ComfyUI API format workflow.")
    return g


def job(url, file, root, notify):
    url = endpoint(url)
    g = workflow(file)
    if (root / "cancel").exists():
        return "Cancelled before submission"
    token = request(url + "/prompt", dict(prompt=g, client_id=str(uuid.uuid4())))["prompt_id"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", token):
        raise ValueError("Invalid job ID.")
    (root / "id").write_text(token)
    for _ in range(1800):
        if (root / "cancel").exists():
            request(url + "/queue", {"delete": [token]})
            return "Removed if queued. Running jobs continue."
        entry = request(url + "/history/" + token).get(token)
        if entry:
            break
        queue = request(url + "/queue")
        position = next(
            (i for i, row in enumerate(queue.get("queue_pending", []), 1) if row[1] == token), None
        )
        notify("Queued · " + str(position) if position else "Running · " + token[:8])
        # Poll the local cancellation flag frequently without flooding the server.
        for _ in range(20):
            if (root / "cancel").exists():
                break
            time.sleep(0.05)
    else:
        raise ValueError("Monitoring timed out. Check ComfyUI history.")
    if entry.get("status", {}).get("status_str") == "error":
        raise ValueError("Failed. Check the ComfyUI console.")
    count = 0
    for output in entry.get("outputs", {}).values():
        for field in ("images", "3d", "models", "files", "mesh"):
            items = output.get(field, [])
            for item in items if isinstance(items, list) else [items]:
                if count >= 8 or (root / "cancel").exists():
                    return "Download stopped after " + str(count)
                if isinstance(item, str):
                    item = {"filename": item}
                if not isinstance(item, dict) or item.get("type", "output") != "output":
                    continue
                filename = item.get("filename", "")
                ext = Path(filename).suffix.lower()
                folder = item.get("subfolder", "")
                if (
                    ext not in (".png", ".jpg", ".jpeg", ".webp", ".glb")
                    or re.search(r"[:/\\]", filename)
                    or ".." in folder
                    or folder.startswith(("/", "\\"))
                ):
                    continue
                notify("Downloading output " + str(count + 1))
                data = request(
                    url + "/view?" + urlencode(dict(filename=filename, subfolder=folder, type="output")),
                    limit=64 * 1024**2,
                )
                if ext == ".glb":
                    check_glb(data)
                (root / ("result-%02d" % count + ext)).write_bytes(data)
                count += 1
    return str(count) + " output(s) ready" if count else "No saved images or GLBs found."


if __name__ == "__main__":

    def notify(x):
        print(x, flush=True)

    try:
        notify(job(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), notify))
    except HTTPError as ex:
        notify("Server HTTP " + str(ex.code) + ". Check the workflow and endpoint.")
        sys.exit(1)
    except Exception as ex:
        notify(str(ex)[:140])
        sys.exit(1)
