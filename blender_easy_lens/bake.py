# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake only the selected rigid meshes. No paths, object names or images travel to Snap."""

import bpy
from mathutils import Matrix, Vector
from math import pi, ceil, floor
from pathlib import Path
import json

BASE = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
C = Matrix.Rotation(-pi / 2, 4, "X")
INV = C.inverted()


def pair(n):
    if not 0 <= n <= 4095:
        raise ValueError("Split meshes larger than 4096 vertices per material.")
    return BASE[n >> 6] + BASE[n & 63]


def values(seq):
    return [round(v, 5) for v in seq]


def surface(mat):
    light = [0, 0, 0]
    rgb, metal, rough = (0.5, 0.5, 0.5, 1), 0, 0.5
    if mat:
        from .surface_nodes import export_check

        export_check(mat)
        rgb, metal, rough = mat.diffuse_color, mat.metallic, mat.roughness
        shader = (
            next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if mat.node_tree
            else None
        )
        if shader:
            if shader.inputs["Base Color"].is_linked:
                raise ValueError(f"{mat.name} uses a texture. Use a flat Base Color for this beta.")
            gain = shader.inputs["Emission Strength"].default_value
            light = [v * gain for v in shader.inputs["Emission Color"].default_value[:3]]
            rgb, metal, rough = [
                shader.inputs[k].default_value for k in ("Base Color", "Metallic", "Roughness")
            ]
    return values([*rgb[:3], metal, rough, *light])


def geometry(ctx, obj):
    if obj.data.shape_keys or any(m.type == "ARMATURE" and m.show_viewport for m in obj.modifiers):
        raise ValueError(f"{obj.name} deforms. Use rigid mesh parts animated by transforms.")
    src = obj.evaluated_get(ctx.evaluated_depsgraph_get())
    m = src.to_mesh()
    try:
        if len(m.polygons) > 25000:
            raise ValueError("Simplify the selected geometry first.")
        m.calc_loop_triangles()
        parts = {}
        for tri in m.loop_triangles:
            verts, inds = parts.setdefault(tri.material_index, ({}, []))
            for j in tri.vertices:
                inds.append(verts.setdefault(j, len(verts)))
        for ix, (verts, inds) in parts.items():
            points = [C @ m.vertices[j].co for j in verts]
            lo = [min(p[i] for p in points) for i in range(3)]
            span = [max(p[i] for p in points) - lo[i] for i in range(3)]
            uv = "".join(
                pair(round((p[i] - lo[i]) * 4095 / (span[i] or 1))) for p in points for i in range(3)
            )
            mat = src.material_slots[ix].material if ix < len(src.material_slots) else None
            yield (
                dict(lo=values(lo), span=values(span), xyz=uv, tri="".join(map(pair, inds)), m=surface(mat)),
                points,
            )
    finally:
        src.to_mesh_clear()


def bake(
    ctx,
    mode="STAGE",
    height=16,
    animate=True,
    rate=12,
    gesture=True,
    action="JUMP",
    name="Blender Easy Lens",
    trigger="TAP",
    loop=26,
    config=None,
    pinned=None,
):
    scene = ctx.scene
    group = ctx.selected_objects if pinned is None else [o for o in scene.objects if o.session_uid in pinned]
    obs = sorted(
        (
            o
            for o in group
            if o.type == "MESH"
            and o.visible_get()
            and not (config and not config.depth and o.get("bel_occluder"))
        ),
        key=lambda o: o.name,
    )
    from . import looks

    if any(looks.active(o) for o in obs):
        raise ValueError("Image looks are Live only. Turn off Use looks in Live.")
    logic = None
    sources = set()
    if config and getattr(config, "logic", False):
        from .logic_nodes import compile_graph

        logic = compile_graph(config.graph, obs, True)
        sources = {n["src"] for n in logic["nodes"] if n["type"] == "ON"}
        action = "PAUSE"
        gesture = False
        trigger = "TAP"
    fit = None
    if mode == "WEAR" and config and (config.fit != 1 or any(config.offset) or any(config.turn)):
        from .motion import fit as fit_matrix

        fit = fit_matrix(config)
    if not obs or len(obs) > 96:
        raise ValueError("Select 1–96 visible mesh objects in Object Mode.")
    fps = scene.render.fps / scene.render.fps_base
    duration = (scene.frame_end - scene.frame_start + 1) / fps if animate else 1
    count = max(1, ceil(duration * min(rate, fps))) if animate else 1
    if count > 240:
        raise ValueError("Use a shorter timeline or lower the sample rate (240 samples max).")
    if action in ("POSE", "REVEAL"):
        if not animate or scene.frame_start == scene.frame_end:
            raise ValueError("Two poses needs a timeline of at least two frames with Bake timeline enabled.")
        duration = (scene.frame_end - scene.frame_start) / fps
        count = ceil(duration * min(rate, fps)) + 1
        if count > 240:
            raise ValueError("Use at most 240 samples.")
    start = scene.frame_start if animate else scene.frame_current
    before = scene.frame_current, scene.frame_subframe
    geos = []
    nodes = []
    bounds = []
    tris = 0
    try:
        scene.frame_set(start)
        for obj in obs:
            pieces = []
            first = len(bounds)
            for geo, pts in geometry(ctx, obj):
                tris += len(geo["tri"]) // 6
                if tris > 24000:
                    raise ValueError("Reduce selection below 24,000 triangles.")
                if obj.get("bel_occluder"):
                    geo["occ"] = True
                if geo not in geos:
                    geos.append(geo)
                pieces.append(geos.index(geo))
                mat = C @ obj.matrix_world @ INV
                bounds.extend(mat @ p for p in pts)
            if not pieces:
                raise ValueError(f"{obj.name} has no triangles.")
            nodes.append(dict(g=pieces, k=[]))
            if action == "EXPLODE":
                pts = bounds[first:]
                nodes[-1]["offset"] = [
                    (min(p[i] for p in pts) + max(p[i] for p in pts)) / 2 for i in range(3)
                ]
        low = Vector([min(p[i] for p in bounds) for i in range(3)])
        high = Vector([max(p[i] for p in bounds) for i in range(3)])
        center = (low + high) * 0.5
        if mode == "WEAR":
            center = Vector((0, 0, 0))
        if action == "EXPLODE":
            for node in nodes:
                node["offset"] = values(Vector(node["offset"]) - center)
        extent = max(high - low)
        if extent < 0.0001:
            raise ValueError("Selection is too small.")
        for j in range(count):
            frame = start + j * duration * fps / (count - 1 if action in ("POSE", "REVEAL") else count)
            scene.frame_set(floor(frame), subframe=frame - floor(frame))
            for obj, node in zip(obs, nodes):
                mat = C @ obj.matrix_world @ INV
                if fit is not None and not obj.get("bel_occluder"):
                    mat = fit @ mat
                pos, rot, scale = mat.decompose()
                check = Matrix.LocRotScale(pos, rot, scale)
                if max(abs(mat[a][b] - check[a][b]) for a in range(3) for b in range(3)) > 0.0002:
                    raise ValueError(f"Apply parent scale to remove shear on {obj.name}.")
                if mat.to_3x3().determinant() < 0:
                    raise ValueError(f"Apply negative scale on {obj.name} first.")
                node["k"].append(values([*(pos - center), *rot, *scale]))
    finally:
        scene.frame_set(before[0], subframe=before[1])
    for n in nodes:
        if all(k == n["k"][0] for k in n["k"]):
            n["k"] = n["k"][:1]
    data = dict(
        geo=geos,
        nodes=nodes,
        len=round(duration, 6),
        mode=mode,
        action=action,
        gesture=gesture,
        size=height,
        factor=height / extent,
        base=(high.y - low.y) * 0.5 * height / extent,
    )
    if mode == "WEAR":
        data.update(factor=1, base=0, trigger=trigger)
        if action == "REVEAL":
            if not start < loop < scene.frame_end:
                raise ValueError("Loop start must be inside the animation range.")
            data["repeat"] = (loop - start) / fps
    elif action == "REVEAL":
        raise ValueError("Reveal and loop needs Face rig placement.")
    template = Path(__file__).with_name("runtime.js").read_text()
    extra = ""
    if logic:
        data.update(logic=logic, logicPalm="PALM" in sources)
        extra = Path(__file__).with_name("logic_runtime.js").read_text()
        if config.snap_hud:
            if config.trace_strip:
                data["traceStrip"] = True
            data["logicHint"] = config.snap_hint.strip()
            extra = extra.replace(
                "/*BEL_START_HUD*/", "belCanvas=script.logicdisplay.createOnScreenCanvas();"
            ).replace("/*BEL_DRAW_HUD*/", "drawLogicHUD();")
            extra += Path(__file__).with_name("logic_hud.js").read_text()
    code = template.replace("/*BEL_LOGIC*/", extra).replace(
        "__SCENE__", json.dumps(data, separators=(",", ":"), allow_nan=False)
    )
    if len(code) > 950000:
        raise ValueError("Reduce geometry or animation length (950 KB beta budget).")
    blocks = {
        "stage": {"name": "Core3D", "inputs": {}},
        "tap": {"name": "Touch Events", "inputs": {"enableHint": {"type": "bool", "value": False}}},
    }
    if gesture or "PALM" in sources:
        blocks["hands"] = {"name": "Hand Tracking", "inputs": {}}
    if mode in ("HEAD", "WEAR"):
        blocks["face"] = {"name": "FaceLandmarks", "inputs": {}}
    if mode == "WEAR" and trigger != "TAP":
        blocks["events"] = {"name": "Face Events", "inputs": {}}
        del blocks["tap"]
    recipe = dict(
        blocks=blocks,
        asset_providers={},
        controller={"code": code},
        metainfo=dict(
            name=name.strip()[:30] or "Easy Lens", tags=[], iconPrompt="Playful glossy miniature toy"
        ),
        lens_description="Animated miniature made in Blender. Tap to interact.",
    )
    if mode == "WEAR":
        recipe["metainfo"]["iconPrompt"] = "Sculptural festival mask with brilliant eyes on dark violet."
        recipe["lens_description"] = (
            "Tracked Blender face rig. "
            + {"MOUTH": "Open your mouth", "TAP": "Tap", "BROWS": "Raise your eyebrows", "SMILE": "Smile"}[
                trigger
            ]
            + " to interact."
        )
    if logic:
        if config.snap_hud:
            blocks["logicdisplay"] = {"name": "Canvas API", "inputs": {}}
        if sources.intersection({"MOUTH", "BROWS", "SMILE"}):
            blocks["events"] = {"name": "Face Events", "inputs": {}}
        recipe["lens_description"] = (
            "Blender interaction graph. Inputs include " + ", ".join(sorted(s.lower() for s in sources)) + "."
        )
    return recipe, f"{len(nodes)} parts  /  {tris:,} tris  /  {count} samples  /  {len(code) // 1000} KB"
