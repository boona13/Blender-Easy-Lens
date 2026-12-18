# SPDX-License-Identifier: GPL-3.0-or-later
"""Examples, registered depth, and portable asset handoff."""

import bpy, math, numpy as np
from pathlib import Path
from bpy.props import EnumProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper


def registered_depth(image, focal, scale):
    """Back-project a static, registered linear depth map. Zero means missing."""
    w, h = image.size
    if image.source not in ("FILE", "GENERATED") or not w or w * h > 4096**2 or image.channels != 4:
        raise ValueError("Use a still RGBA depth image up to 16 MP.")
    values = np.empty(w * h * 4, np.float32)
    image.pixels.foreach_get(values)
    nx, ny = min(112, w), min(200, h)
    z = (
        values.reshape(h, w, 4)[
            np.ix_(((np.arange(ny) + 0.5) * h / ny).astype(int), ((np.arange(nx) + 0.5) * w / nx).astype(int))
        ][:, :, 0]
        * scale
    )
    y, x = np.nonzero(np.isfinite(z) & (z >= 1) & (z < 3000))
    z = z[y, x, None]
    offsets = np.array([[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]])
    p = np.empty((len(x), 6, 3), "f")
    p[:, :, 0] = ((x[:, None] + offsets[:, 0]) * (450 / nx) - 225) * z / focal
    p[:, :, 1] = ((y[:, None] + offsets[:, 1]) * (800 / ny) - 400) * z / focal
    p[:, :, 2] = -z
    return p.reshape(-1, 3)


EXAMPLES = [
    ("STAR", "Star Circuit", "Glasses with an interactive score"),
    ("GLAM", "Orbit liner", "Metallic makeup attached to the eye corners"),
    ("PUPPET", "Bubble bot", "A mouth-driven mask"),
    ("TYPE", "Say WOW", "Reactive 3D letters"),
    ("BADGE", "Duet brooch", "Needs a body clip with one or two performers"),
    ("PAIR", "Split halo", "Needs a clip with two visible hands"),
    ("TABLE", "Solar mobile", "Tabletop sculpture"),
]


def example(ctx, kind):
    from . import star, logic_live as logic

    if ctx.mode != "OBJECT":
        raise ValueError("Switch to Object Mode.")
    s = bpy.data.scenes.new(dict((k, n) for k, n, _ in EXAMPLES)[kind])
    s.world = bpy.data.worlds.new(s.name)
    ctx.window.scene = s
    s.frame_end = 96
    s.render.fps = 24
    c = s.bel
    if kind == "STAR":
        pieces = star.create(s)
    else:
        c.title = s.name
        c.clip = "local-sample"
        c.mode = "HEAD"
        c.animate = False
        c.preview = False
        c.hand = False
        c.hand_occlusion = False
        c.bloom = 0.3
        c.pbr = True
        c.antialias = True
        pieces = []
        colors = [(0.015, 0.01, 0.08, 1), (0.02, 0.95, 0.81, 1), (1, 0.015, 0.19, 1), (1, 0.66, 0.015, 1)]

        def make(label, loc, scale, color, shape="BALL", tilt=0):
            if shape == "TEXT":
                curve = bpy.data.curves.new(label, "FONT")
                curve.body = "WOW!"
                curve.align_x = "CENTER"
                curve.align_y = "CENTER"
                curve.extrude = 0.12
                curve.bevel_depth = 0.022
                text = bpy.data.objects.new("Lettering", curve)
                s.collection.objects.link(text)
                ctx.view_layer.update()
                mesh = bpy.data.meshes.new_from_object(text.evaluated_get(ctx.evaluated_depsgraph_get()))
                bpy.data.objects.remove(text, do_unlink=True)
                bpy.data.curves.remove(curve)
                o = bpy.data.objects.new(label, mesh)
                s.collection.objects.link(o)
            else:
                if shape == "RING":
                    bpy.ops.mesh.primitive_torus_add(major_segments=40, minor_segments=8, minor_radius=0.09)
                else:
                    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3)
                o = ctx.object
            o.name = label
            o.location = loc
            o.rotation_euler = (math.pi / 2, tilt, 0)
            o.scale = scale
            m = bpy.data.materials.new(label)
            m.use_nodes = True
            m.diffuse_color = colors[color]
            bs = m.node_tree.nodes.get("Principled BSDF")
            for key, value in [
                ("Base Color", m.diffuse_color),
                ("Metallic", 0.48),
                ("Roughness", 0.2),
                ("Emission Color", colors[color]),
                ("Emission Strength", 0.25),
            ]:
                bs.inputs[key].default_value = value
            o.data.materials.append(m)
            pieces.append(o)
            return o.bel_part

        def mount(p, point, w, x, y, z):
            p.target = "FACE"
            p.face = str(point)
            p.width = w
            p.shift = (x, y, z)

        if kind == "GLAM":
            for i, d in enumerate((-1, 1)):
                for j in range(5):
                    x = d * (1.35 + j * 0.43)
                    y = -0.54 + j * j * 0.067
                    mount(
                        make("Orbit", (i * 6 + x, 0, y), (0.35, 0.15, 0.19), [1, 3, 2, 3, 1][j]),
                        i,
                        0.67 - 0.07 * j,
                        x,
                        y,
                        1,
                    )
        elif kind == "TYPE":
            mount(make("WOW", (0, 0, 0), (3, 3, 3), 3, "TEXT"), 5, 16, 0, 7, 0)
        elif kind == "PUPPET":
            for j, (x, y, w, h, color) in enumerate(
                [(0, 0, 10, 6, 0), (-2, 0.2, 2, 2, 1), (2, 0.2, 2, 2, 1), (0, -1.7, 2, 0.55, 2)]
            ):
                p = make("Bubble", (x, -j * 0.6, y), (w, h, 1.1), color)
                mount(p, 2, w, x, y, 2 + j * 0.9)
            mouth = pieces[-1]
        elif kind == "BADGE":
            for j in range(3):
                p = make("Medal", (0, -j * 0.4, 0), (1, 1, 0.8), [3, 2, 1][j], "BALL" if j == 2 else "RING")
                p.target = "BODY"
                p.body_point = "11"
                p.person = "BOTH"
                p.width = 10 - j * 3
                p.shift = (0, -4, 3 + j * 0.4)
        else:
            for j in range(4):
                p = make(
                    "Helix",
                    (0, -j * 0.2, 0),
                    (3, 1.8, 3) if j < 3 else (1, 1, 1),
                    [3, 1, 2, 3][j],
                    "RING" if j < 3 else "BALL",
                    math.pi * j / 3,
                )
                if kind == "PAIR":
                    p.target = "PAIR"
                    p.width = 21 if j < 3 else 6
                    p.shift = (0, 0, 2 + j * 0.3)
            if kind == "TABLE":
                c.mode = "TABLE"
                c.size = 16
                c.plane_grid = True
        tree = logic.starter(c, "EMPTY")
        signal = {
            "PUPPET": "MOUTH",
            "BADGE": "HIGH",
            "PAIR": "GRAB",
            "TABLE": "TAP",
            "GLAM": "BROWS",
            "TYPE": "MOUTH",
        }[kind]
        effect = {"PUPPET": "PULSE", "PAIR": "SPIN", "TABLE": "SPIN", "TYPE": "JUMP"}.get(kind, "PULSE")
        cue = logic.node(tree, "ON", 0, 0, event=signal, threshold=0.33)
        act = logic.node(tree, "ACT", 220, 0, action=effect, seconds=0.52)
        if kind == "PUPPET":
            act.scope = "ONE"
            act.target = mouth
            act.value = 2.0
        logic.chain(tree, cue, act)
    ctx.view_layer.update()
    for o in pieces:
        o.select_set(True)
    ctx.view_layer.objects.active = pieces[-1]
    return pieces


class Example(bpy.types.Operator):
    bl_idname = "bel.example"
    bl_label = "Start in a new scene"
    kind: EnumProperty(items=EXAMPLES)

    def execute(self, ctx):
        from . import live, preview

        try:
            if live.studio.on:
                raise ValueError("Stop the current preview first.")
            example(ctx, self.kind)
            if not bpy.app.background:
                for a in ctx.screen.areas:
                    if a.type == "VIEW_3D":
                        sp = a.spaces.active
                        sp.shading.color_type = "MATERIAL"
                        sp.overlay.show_overlays = False
                        with ctx.temp_override(
                            area=a, region=next(r for r in a.regions if r.type == "WINDOW")
                        ):
                            bpy.ops.view3d.view_axis(type="FRONT")
                            bpy.ops.view3d.view_selected()
                live.studio.start(ctx, preview.m)
            if self.kind in ("PAIR", "BADGE"):
                self.report({"INFO"}, "Use Track MP4 or Camera for hands and bodies.")
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class Handoff(bpy.types.Operator, ExportHelper):
    bl_idname = "bel.glb"
    bl_label = "Export selected to GLB"
    filename_ext = ".glb"

    def execute(self, ctx):
        if not any(o.type == "MESH" for o in ctx.selected_objects):
            self.report({"ERROR"}, "Select one or more mesh objects.")
            return {"CANCELLED"}
        return bpy.ops.export_scene.gltf(
            filepath=self.filepath,
            export_format="GLB",
            use_selection=True,
            export_animations=True,
            export_extras=False,
            export_cameras=False,
            export_lights=False,
        )


def archive(take, path):
    """Store unique evaluated geometry once per frame. Never pickle Python data."""
    import zipfile, io, json

    if not take:
        raise ValueError("Capture a motion take first.")
    manifest = {"version": 1, "start": take.start, "fps": take.fps, "frames": []}
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for i, items in enumerate(take.frames):
            unique = {}
            frame = []
            for obj, geometry, matrix, instance in items:
                if id(geometry) not in unique:
                    key = f"f{i}_g{len(unique)}"
                    unique[id(geometry)] = key
                    p, tri, mat, norm, uv = geometry
                    for name, data in [
                        ("p", p),
                        ("tri", tri),
                        ("mat", mat),
                        ("normal", norm),
                        ("uv", uv.get("")),
                    ]:
                        if data is None:
                            continue
                        out = io.BytesIO()
                        np.save(out, data, allow_pickle=False)
                        z.writestr(key + "_" + name + ".npy", out.getvalue())
                frame.append(
                    dict(
                        name=obj.name,
                        geometry=unique[id(geometry)],
                        matrix=np.asarray(matrix).tolist(),
                        instance=instance,
                    )
                )
            manifest["frames"].append(frame)
        z.writestr("take.json", json.dumps(manifest))


class SaveTake(bpy.types.Operator, ExportHelper):
    bl_idname = "bel.archive"
    bl_label = "Save motion cache"
    filename_ext = ".zip"

    def execute(self, ctx):
        from .live import studio

        try:
            archive(studio.take, self.filepath)
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


def panel(layout, ctx, state):
    c = ctx.scene.bel
    layout.prop(c, "lab_tools", icon="TRIA_DOWN" if c.lab_tools else "TRIA_RIGHT", emboss=False)
    if not c.lab_tools:
        return
    from . import bridge

    b = layout.box()
    bridge.panel(b)
    b = layout.box()
    from .preview import m

    row = b.row(align=True)
    row.operator("bel.load_graph", text="Load logic")
    if c.graph:
        row.operator("bel.save_graph", text="Save logic")
        b.operator("bel.check_graph")
        if c.snap_hud:
            b.prop(c, "trace_strip")
    if m.count and not m.process:
        b.operator("bel.trace")
    b.label(text="Static foreground · Live only")
    b.template_ID(c, "depth_map", open="image.open")
    if c.depth_map:
        b.prop(c, "range_cm")
    b.operator("bel.glb", icon="EXPORT")
    if state.take:
        b.operator("bel.archive")


classes = (Example, Handoff, SaveTake)
