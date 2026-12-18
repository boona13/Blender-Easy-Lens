# SPDX-License-Identifier: GPL-3.0-or-later
"""Versioned, data-only graphs and event telemetry."""

import json, bpy, re, math
from pathlib import Path
from bpy_extras.io_utils import ImportHelper, ExportHelper
from . import logic_nodes as nodes

FIELDS = {
    "ON": "event edge threshold hold cooldown period zone rect",
    "IF": "test compare negate state value",
    "STATE": "state",
    "SCORE": "method amount",
    "TIMER": "seconds count restart",
    "GATE": "seconds",
    "ACT": "action scope target group seconds value xyz",
}


def dump(tree):
    items = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    if any(n.mute or getattr(n, "opcode", None) not in FIELDS for n in items) or any(
        l.is_muted or not l.is_valid for l in tree.links
    ):
        raise ValueError("Remove unsupported or muted nodes and links first.")

    def encode(n, k):
        v = getattr(n, k)
        if k in ("group", "target"):
            return v.name if v else ""
        if k in ("rect", "xyz"):
            return list(v)
        return v

    return dict(
        format="BEL.graph",
        version=1,
        name=tree.name,
        initial=tree.initial,
        nodes=[
            dict(
                op=n.opcode,
                pos=list(n.location_absolute),
                name=n.name,
                label=n.label,
                data={k: encode(n, k) for k in FIELDS[n.opcode].split()},
            )
            for n in items
        ],
        links=[
            [
                items.index(l.from_node),
                list(l.from_node.outputs).index(l.from_socket),
                items.index(l.to_node),
                list(l.to_node.inputs).index(l.to_socket),
            ]
            for l in tree.links
        ],
    )


def load(cfg, doc):
    if (
        doc.get("format") != "BEL.graph"
        or doc.get("version") != 1
        or not 1 <= len(doc["nodes"]) <= 128
        or len(doc["links"]) > 512
    ):
        raise ValueError("Unsupported graph or size.")
    tree = bpy.data.node_groups.new(doc["name"], "BELLogicTree")
    try:
        tree.initial = doc["initial"]
        items = []
        for row in doc["nodes"]:
            op = row["op"]
            n = tree.nodes.new(nodes.IDS[op])
            n.location = row["pos"]
            n.label = row["label"]
            n.name = row["name"]
            if not all(math.isfinite(x) and abs(x) < 1e6 for x in n.location):
                raise ValueError("Invalid location")
            for k in FIELDS[op].split():
                v = row["data"][k]
                if k in ("group", "target"):
                    v = (bpy.data.collections if k == "group" else bpy.data.objects).get(v)
                    if k == "target" and v and v.type != "MESH":
                        v = None
                elif isinstance(v, (float, list)) and not all(
                    math.isfinite(x) for x in (v if isinstance(v, list) else [v])
                ):
                    raise ValueError("Invalid number.")
                setattr(n, k, v)
            items.append(n)
        for a, b, c, d in doc["links"]:
            if not all(type(i) == int and i >= 0 for i in (a, b, c, d)):
                raise ValueError("Invalid link")
            tree.links.new(items[a].outputs[b], items[c].inputs[d])
        tree.use_fake_user = True
        cfg.graph = tree
        cfg.logic = True
        cfg.logic_tools = True
        return tree
    except Exception:
        bpy.data.node_groups.remove(tree)
        raise


class Save(bpy.types.Operator, ExportHelper):
    bl_idname = "bel.save_graph"
    bl_label = "Save graph preset"
    filename_ext = ".json"

    def execute(self, ctx):
        try:
            Path(self.filepath).write_text(json.dumps(dump(ctx.scene.bel.graph), indent=2), encoding="utf-8")
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


class Load(bpy.types.Operator, ImportHelper):
    bl_idname = "bel.load_graph"
    bl_label = "Load graph preset"
    bl_options = {"UNDO"}
    filename_ext = ".json"

    def execute(self, ctx):
        try:
            p = Path(self.filepath)
            if p.stat().st_size > 1024**2:
                raise ValueError("Graph exceeds 1 MiB.")
            load(ctx.scene.bel, json.loads(p.read_text(encoding="utf-8")))
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


class Check(bpy.types.Operator):
    bl_idname = "bel.check_graph"
    bl_label = "Check for Snap"

    def execute(self, ctx):
        from . import logic_live, live

        tree = ctx.scene.bel.graph
        obs = (
            [o for o in ctx.scene.objects if o.session_uid in live.studio.objects and o.visible_get()]
            if live.studio.on
            else list(ctx.selected_objects)
        )
        try:
            nodes.compile_graph(tree, obs, True)
        except ValueError as ex:
            msg = str(ex)
            items = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
            num = re.search(r"node (\d+)", msg)
            bad = (
                items[int(num[1]) - 1]
                if num
                else next((n for n in items if msg.endswith(n.name) or n.mute), None)
            )
            if bad:
                for n in items:
                    n.select = n == bad
                tree.nodes.active = bad
                if not bpy.app.background:
                    area = logic_live.edit(ctx)
                    ptr = area.as_pointer()

                    def focus():
                        for a in bpy.context.screen.areas:
                            if a.as_pointer() == ptr and a.type == "NODE_EDITOR":
                                with bpy.context.temp_override(
                                    area=a, region=next(r for r in a.regions if r.type == "WINDOW")
                                ):
                                    if bpy.ops.node.view_selected.poll():
                                        bpy.ops.node.view_selected()

                    bpy.app.timers.register(focus, first_interval=0.45)
            self.report({"WARNING"}, msg)
            return {"FINISHED"}
        self.report({"INFO"}, "Graph passes local Snap rules.")
        return {"FINISHED"}


def trace(m):
    import numpy as np
    from .preview import WIDTH, HEIGHT, FRAME

    old = m.raw.tell()
    last = [0] * 5
    result = []
    valid = 0
    try:
        m.raw.seek(0)
        for k in range(m.count):
            rgb = np.frombuffer(m.raw.read(FRAME), "u1").reshape(HEIGHT, WIDTH, 4)[::-1]
            y = int(0.82 * HEIGHT + 0.018 * WIDTH)
            bits = [
                rgb[
                    y - 2 : y + 3,
                    int((0.05 + (j + 0.5) * 0.03) * WIDTH) - 2 : int((0.05 + (j + 0.5) * 0.03) * WIDTH) + 3,
                    :3,
                ].mean()
                for j in range(30)
            ]
            if any(74 < v < 180 for v in bits):
                continue
            bits = [int(v > 128) for v in bits]
            if bits[:5] != [1, 0, 1, 1, 0]:
                continue
            valid += 1
            for i, key in enumerate(("TAP", "MOUTH", "SMILE", "BROWS", "PALM")):
                val = sum(bits[5 + i * 5 + j] << j for j in range(5))
                count = (val - last[i]) % 32
                if count:
                    result.append(dict(frame=k, input=key, count=count))
                last[i] = val
    finally:
        m.raw.seek(old)
    if valid < m.count * 0.9 or not valid:
        raise ValueError("No reliable strip. Load an uncropped portrait diagnostic render.")
    return dict(version=1, fps=24, frames=m.count, valid=valid, events=result)


class ReadTrace(bpy.types.Operator, ExportHelper):
    bl_idname = "bel.trace"
    bl_label = "Decode input strip to JSON"
    filename_ext = ".json"

    def execute(self, ctx):
        from .preview import m

        try:
            data = trace(m)
            Path(self.filepath).write_text(json.dumps(data, indent=2), encoding="utf-8")
            self.report({"INFO"}, str(len(data["events"])) + " groups of input events saved.")
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


classes = (Save, Load, Check, ReadTrace)
