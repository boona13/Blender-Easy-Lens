# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline evidence for a matching actor. Build receipts never contain signed URLs or credentials."""

import bpy, json, hashlib, datetime, re
from pathlib import Path
from .actor import assets

ACTORS = {"STREET": "man-patterned-shirt-surprised", "STUDIO": "man-checkered-shirt-white-wall"}


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def digest(recipe):
    return sha(json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode())


def receipt(folder, recipe, result=None):
    raw = recipe.read_bytes()
    data = json.loads(raw)
    row = dict(
        schema=1,
        created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        name=data["metainfo"]["name"],
        recipe_file_sha256=sha(raw),
        content_sha256=digest(data),
        controller_sha256=sha(data["controller"]["code"].encode()),
        blocks=sorted(v["name"] for v in data["blocks"].values()),
        status="SUBMITTED",
    )
    if result:
        row.update(
            checkpoint=result.get("checkpoint_id"),
            checksum=result.get("checksum"),
            status=result.get("asset_statuses", {}).get("lens", {}).get("status", "UNKNOWN"),
        )
    (folder / "Build.json").write_text(json.dumps(row, indent=2) + "\n")
    return row["content_sha256"]


def failure(kind, code, log):
    if code == 3:
        return "Run easylens auth login in Terminal."
    if code == 6:
        return "Snap rate limit reached. Retry later."
    if code == 7:
        return "Snap service error. Check the connection and retry."
    if code < 0:
        return "Operation stopped or timed out. Check Easy Lens before retrying."
    detail = next(
        (s.strip() for s in reversed(log.splitlines()) if s.strip() and not s.startswith(("›", "✔"))), ""
    )
    detail = re.sub(r"https?://\S+", "[link]", detail)
    if re.search(r"token|bearer|cookie|authorization|secret", detail, re.I):
        detail = ""
    return f"{kind} failed ({code}). " + (detail[:120] or "Check the recipe and CLI setup.")


def read_evidence(root, actor):
    p = root / "Previews" / "Star-Circuit.trace.json"
    if p.stat().st_size > 64000:
        raise ValueError("Unexpected reference size.")
    summary = json.loads(p.read_text())
    if summary["version"] != 1:
        raise ValueError("Unknown reference format.")
    case = summary["actors"][actor]
    file = {
        "man-patterned-shirt-surprised": "Star-Street.mp4",
        "man-checkered-shirt-white-wall": "Star-Studio.mp4",
    }[actor]
    video = p.parent / file
    if video.stat().st_size > 64 * 1024 * 1024 or sha(video.read_bytes()) != case["sha256"]:
        raise ValueError("Reference file changed. Restore the original render.")
    events = {}
    for e in case["events"]:
        f = e["frame"]
        if type(f) != int or not 0 <= f < 720 or e["input"] not in ("MOUTH", "TAP") or f in events:
            raise ValueError("Unexpected event in reference.")
        events[f] = e["input"]
    return video, events


class Reference(bpy.types.Operator):
    bl_idname = "bel.snap_reference"
    bl_label = "Load Star Circuit test"
    take: bpy.props.EnumProperty(
        items=[("STREET", "Street", "Mouth and blocked tap"), ("STUDIO", "Studio", "One accepted tap")]
    )

    def execute(self, ctx):
        from .preview import m
        from .live import studio

        a = studio.actor
        c = ctx.scene.bel
        if not studio.on or a.stream:
            return {"CANCELLED"}
        try:
            actor = ACTORS[self.take]
            video, events = read_evidence(assets(), actor)
            if studio.reference:
                studio.switch(m, False)
            if a.choice != actor or a.standalone or a.imported or not a.count:
                c.clip = actor
                a.select(actor)
            m.load(video, "Star Circuit  /  " + self.take.title(), "SNAP", actor)
            m.events = events
            c.snap_delta = 0
            c.replay_snap = True
            a.seek(0)
            studio.invalidate()
        except (OSError, ValueError, KeyError, TypeError) as ex:
            self.report({"WARNING"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


def sample_panel(layout, c, st, m):
    if c.title != "Star Circuit" or st.actor.stream:
        return
    row = layout.row(align=True)
    for name in ACTORS:
        row.operator(
            "bel.snap_reference",
            text=name.title(),
            icon="FILE_MOVIE",
            depress=bool(m.events and m.actor_id == ACTORS[name]),
        ).take = name
    if m.events and m.actor_id == c.clip and c.logic:
        layout.prop(c, "replay_snap", text="Replay Snap inputs", toggle=True)


def write_check(folder, output):
    data = json.loads(output)
    checked = data.get("checked_catalog") is True
    errors = int(data.get("errors", 0))
    warnings = int(data.get("warnings", 0))
    safe = {"catalog_checked": checked, "errors": errors, "warnings": warnings}
    findings = []
    for row in data.get("findings", [])[:16]:
        if not isinstance(row, dict):
            continue
        item = {
            k: re.sub(r"https?://\S+", "[link]", str(row[k])[:220])
            for k in ("severity", "code", "path", "message")
            if k in row
        }
        if not re.search(r"bearer|cookie|token|credential|secret", str(item), re.I):
            findings.append(item)
    safe["findings"] = findings
    (folder / "Validation.json").write_text(json.dumps(safe, indent=2) + "\n")
    if not checked:
        raise ValueError("The online catalog check was not confirmed.")
    if errors or warnings:
        reason = next((str(x["message"]) for x in findings if x.get("message")), "See Validation.json")
        raise ValueError(f"Catalog check returned {errors} errors and {warnings} warnings. " + reason)
    return "Snap catalog passed. No warnings. No Lens built."
