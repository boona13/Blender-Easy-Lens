# SPDX-License-Identifier: GPL-3.0-or-later
"""Local renderer. Blender's evaluated mesh data is the only source for the overlay."""

import time, math, bpy, numpy as np
from mathutils import Matrix, Vector, Euler
from bpy.app.handlers import persistent
from pathlib import Path
from .bake import surface
from .actor import Actor
from . import looks, logic_live, studio_tools, motion, hands, anchors, body, face_surface, table, shading

W, H, FPS = 450, 800, 24
C = Matrix.Rotation(-math.pi / 2, 4, "X")


def meshdata(o, dg, details=False):
    src = o.evaluated_get(dg)
    normals = None
    uv = {}
    if o.mode == "EDIT":
        import bmesh

        bm = bmesh.from_edit_mesh(o.data)
        bm.verts.index_update()
        pts = np.asarray([v.co[:] for v in bm.verts], np.float32).reshape(-1, 3)
        tris = bm.calc_loop_triangles()
        ids = np.array([[l.vert.index for l in tri] for tri in tris], np.int32).reshape(-1, 3)
        ix = np.array([tri[0].face.material_index for tri in tris], np.int32)
        if details and len(ids):
            normals = np.array(
                [[(l.vert.normal if l.face.smooth else l.face.normal)[:] for l in tri] for tri in tris],
                dtype="f",
            )
            for name in bm.loops.layers.uv.keys():
                layer = bm.loops.layers.uv[name]
                uv[name] = np.array([[l[layer].uv[:] for l in tri] for tri in tris], dtype="f")
    else:
        me = src.data
        if len(me.polygons) > 100000:
            raise ValueError("Simplify dense meshes.")
        pts = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", pts)
        pts = pts.reshape(-1, 3)
        ids = np.empty(len(me.loop_triangles) * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", ids)
        ids = ids.reshape(-1, 3)
        ix = np.empty(len(ids), np.int32)
        me.loop_triangles.foreach_get("material_index", ix)
        if details and len(ids):
            loops = np.empty(len(ids) * 3, np.int32)
            me.loop_triangles.foreach_get("loops", loops)
            ns = np.empty(len(me.corner_normals) * 3, "f")
            if len(ns):
                me.corner_normals.foreach_get("vector", ns)
                normals = ns.reshape(-1, 3)[loops].reshape(-1, 3, 3)
            for layer in me.uv_layers:
                coords = np.empty(len(me.loops) * 2, "f")
                layer.uv.foreach_get("vector", coords)
                uv[layer.name] = coords.reshape(-1, 2)[loops].reshape(-1, 3, 2)
    if not len(ids):
        return None
    if uv:
        key = next((layer.name for layer in src.data.uv_layers if layer.active_render), next(iter(uv)))
        uv[""] = uv.get(key, next(iter(uv.values())))
    return pts, ids, ix, normals, uv


def colors(src, cache):
    result = []
    for slot in src.material_slots:
        mat = slot.material
        if mat not in cache:
            try:
                cache[mat] = surface(mat)
            except ValueError:
                cache[mat] = [*mat.diffuse_color[:3], 0, 0.5, 0, 0, 0]
        result.append(cache[mat])
    return np.array(result or [[0.55, 0.54, 0.61, 0, 0.5, 0, 0, 0]], np.float32)


def shade(v, col):
    n = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    n /= np.maximum(np.sqrt(np.sum(n * n, axis=1, keepdims=True)), 1.0e-7)
    n *= np.where(n[:, 2:3] < 0, -1.0, 1.0).astype("f")
    x, y, z = n[:, 0:1], n[:, 1:2], n[:, 2:3]
    metal, rough = col[:, 3:4], col[:, 4:5]
    diffuse = (
        0.40
        + 0.61 * np.maximum(0, z * 0.68 - x * 0.46 + y * 0.56)
        + 0.24 * np.maximum(0, x * 0.89 + y * 0.44)
    )
    reflection = np.maximum(0, z * 0.927 - x * 0.30 + y * 0.225) ** (8 + (1 - rough) * 95)
    rim = (1 - z) ** 3
    rgb = col[:, :3] * (diffuse + metal * (0.26 * y - 0.1) + reflection * 0.65)
    rgb += reflection * (0.36 - 0.28 * rough) + rim * 0.095 + col[:, 5:8]
    rgba = np.ones((len(v), 4), np.float32)
    rgba[:, :3] = np.power(np.clip(rgb, 0, 1), 0.45455)
    return rgba


def face_slots(c):
    return c.mode in ("HEAD", "WEAR") and c.face_slot != "AUTO" and not c.use_hand and c.body_slot == "OFF"


class Studio:
    reference = False
    on = False
    sample = None
    note = ""

    @property
    def visible(self):
        return self.on and not self.reference

    def switch(self, m, ref):
        if not self.on or self.reference == ref:
            return
        if ref:
            if not m.count:
                return
            if self.actor.stream:
                self.actor.select(self.actor.choice)
            m.play = self.actor.playing
            m.seek(self.actor.cursor)
            self.actor.playing = False
        else:
            self.actor.playing = m.play
            self.actor.seek(m.cursor)
            m.play = False
        self.reference = ref
        self.invalidate()
        m.run()
        _, area = m.find()
        if area:
            area.tag_redraw()

    fbo = None
    revision = 1
    error = ""
    stats = ""
    drawn = 0
    dirty = True
    objects = ()

    def __init__(self):
        self.cache = {}
        self.tree = {}
        self.renderer = shading.Renderer()
        self.has_pbr = None
        self.take = None
        self.actor = Actor()
        self.bench = studio_tools.Bench()
        self.flow = logic_live.Player()
        self.frames = []
        self.tag = 0

    def invalidate(self):
        self.dirty = True
        self.revision += 1

    def bind(self, ctx):
        objects = [o for o in ctx.selected_objects if o.type == "MESH" and o.visible_get()]
        if not 1 <= len(objects) <= 96:
            raise ValueError("Select 1–96 visible mesh objects to preview.")
        self.take = None
        self.flow = logic_live.Player()
        self.objects = tuple(o.session_uid for o in objects)
        self.cache.clear()
        self.invalidate()

    def start(self, ctx, m):
        self.bind(ctx)
        m.show(ctx)
        m.play = False
        self.actor.select(ctx.scene.bel.clip)
        self.on = True
        self.scene = ctx.scene.as_pointer()
        self.reference = False
        self.error = ""
        self.invalidate()
        self.tag = time.monotonic()
        self.drawn = 0
        m.run()

    def stop(self):
        self.actor.close()
        self.bench = studio_tools.Bench()
        self.flow = logic_live.Player()
        self.take = None
        self.on = False
        self.reference = False
        self.cache.clear()
        if self.fbo:
            try:
                self.fbo.free()
            except (ReferenceError, RuntimeError):
                pass
        self.fbo = None
        self.renderer = shading.Renderer()
        self.invalidate()

    def pose(self, ctx):
        c = ctx.scene.bel
        if c.body_slot != "OFF" or face_slots(c):
            return None, 810.0
        if c.use_hand:
            return hands.pose(hands.choose(self.actor.hands(), c.which_hand), c, 810.0), 810.0
        if table.active(c):
            plane, self.plane_note = table.placement(self.actor, c)
            return plane, c.focal
        if c.mode in ("HEAD", "WEAR"):
            return self.actor.pose()
        return Matrix.Translation((0, -c.size * 0.26, -c.size * 2.5)), 855.0

    def normalizer(self, ctx, dg):
        c = ctx.scene.bel
        if c.body_slot != "OFF":
            return (
                Matrix.Translation(c.body_offset)
                @ Euler(c.body_rotation[:]).to_matrix().to_4x4()
                @ Matrix.Scale(c.body_scale, 4)
            )
        if c.use_hand:
            return (
                Matrix.Translation(c.hand_offset)
                @ Euler(c.hand_turn[:]).to_matrix().to_4x4()
                @ Matrix.Scale(c.hand_scale, 4)
            )
        if c.mode == "WEAR":
            return motion.fit(c)
        bounds = [
            C @ o.evaluated_get(dg).matrix_world @ Vector(p)
            for o in ctx.scene.objects
            if o.session_uid in self.objects and o.visible_get() and not anchors.assigned(o)
            for p in o.evaluated_get(dg).bound_box
        ]
        if not bounds:
            return Matrix.Identity(4)
        low = Vector(tuple(map(min, zip(*bounds))))
        hi = Vector(tuple(map(max, zip(*bounds))))
        factor = c.size / max(1.0e-5, max(hi - low))
        height = (21 + (hi.y - low.y) * factor / 2) if c.mode == "HEAD" else 0
        if table.active(c):
            height = (hi.y - low.y) * factor / 2 + c.plane_lift
        return (
            Matrix.Translation((0, height, 0))
            @ Matrix.Scale(factor, 4)
            @ Matrix.Translation(-(low + hi) * 0.5)
        )

    def evaluated(self, ctx, dg, pbr):
        if ctx.scene.bel.driver == "TAKE" and self.take:
            yield from self.take.objects(self.actor, ctx.scene.bel)
            return
        for o in ctx.scene.objects:
            uid = o.session_uid
            if uid not in self.objects or not o.visible_get():
                continue
            if uid not in self.cache or o.mode == "EDIT":
                self.cache[uid] = meshdata(o, dg, pbr)
            piece = self.cache[uid]
            if piece is not None:
                yield o, piece, None

    def refresh(self, ctx):
        from gpu_extras.batch import batch_for_shader
        import gpu

        then = time.perf_counter()
        self.bench.watch(self.actor)
        self.flow.sync(ctx, self)
        pbr = ctx.scene.bel.pbr
        scale = 2 if pbr and ctx.scene.bel.antialias else 1
        if self.has_pbr != pbr or (self.fbo and self.fbo.width != W * scale):
            self.cache.clear()
            if self.fbo:
                self.fbo.free()
            self.has_pbr = pbr
            self.fbo = None
        self.renderer.reset()
        if not self.fbo:
            self.fbo = gpu.types.GPUOffScreen(W * scale, H * scale, format="RGBA16F" if pbr else "RGBA8")
        dg = ctx.evaluated_depsgraph_get()
        model, focal = self.pose(ctx)
        transform_fit = self.normalizer(ctx, dg)
        self.sample = motion.sample(ctx.scene, self.actor)
        cfg = ctx.scene.bel
        people = self.actor.people()
        use_body = cfg.body_slot != "OFF"
        self.rig_poses = {}
        if use_body:
            for person in body.selected(people, cfg.body_slot):
                m = body.pose(person, cfg, focal, cfg.body_min)
                if m is not None:
                    self.rig_poses[person["slot"]] = m
        multi_face = face_slots(cfg)
        if multi_face:
            for person in body.selected(people, cfg.face_slot):
                if "face" in person:
                    self.rig_poses[person["slot"]] = self.actor.from_face(person["face"])[0]
        bases = (
            list(self.rig_poses.values())
            if use_body or multi_face
            else ([model] if model is not None else [])
        )
        if cfg.driver == "AUTO" and not cfg.logic:
            t = self.actor.pulse
            if cfg.action == "JUMP":
                transform_fit = Matrix.Translation((0, 4 * t * (1 - t) * cfg.size * 0.47, 0)) @ transform_fit
                if cfg.mode != "WEAR":
                    transform_fit = Matrix.Rotation(2 * math.pi * t * t * (3 - 2 * t), 4, "Y") @ transform_fit
            if cfg.action == "SPIN":
                transform_fit = (
                    Matrix.Rotation(math.radians(42 * self.actor.spin + 180 * self.actor.progress), 4, "Y")
                    @ transform_fit
                )
        if pbr and bases:
            self.renderer.light_fit = bases[0] @ transform_fit @ C
        motion_cache = {}
        tr = 0
        verts = []
        shades = []
        mats = {}
        count = 0
        self.attached = 0
        self.missing = 0
        if cfg.hand_view != "DEPTH" and cfg.body_view != "MASK":
            for o, piece, captured_world in self.evaluated(ctx, dg, pbr):
                occ = bool(o.get("bel_occluder"))
                if occ and (use_body or cfg.use_hand or not cfg.depth):
                    continue
                fx = self.flow.effect(o)
                look = looks.resolve(o, self.flow) if pbr else None
                if fx and fx[0]:
                    continue
                part = anchors.assigned(o)
                if not bases and not part:
                    continue
                pts, ids, ix, normals, uv = piece
                src = o.evaluated_get(dg)
                if o.get("bel_surface"):
                    faces = [
                        face_surface.follow(src, pts, b, focal, C)
                        for b in body.selected(people, o.bel_part.person)
                    ]
                    faces = [v for v in faces if v is not None]
                    if not faces:
                        self.missing += 1
                        continue
                    self.attached += len(faces)
                    count += 1
                    tr += len(ids) * len(faces)
                    if tr > 105000:
                        raise ValueError("Live limit exceeded. Reduce geometry.")
                    for points in faces:
                        if fx:
                            _, zoom, spin, shift = fx
                            center = points.mean(axis=0)
                            points = (
                                (points - center)
                                @ np.array(Matrix.Rotation(spin, 3, "Z"), dtype="f").T
                                * zoom
                                + center
                                + np.array(shift, "f")
                            )
                        v = points[ids]
                        if pbr and not o.bel_part.depth_only:
                            self.renderer.add(src, v, ix, None, uv, None, False, cfg, look)
                            continue
                        verts.append(v.reshape(-1, 3))
                        color = (
                            np.zeros((len(ids), 4), "f")
                            if o.bel_part.depth_only
                            else shade(v, colors(src, mats).take(ix, axis=0, mode="clip"))
                        )
                        shades.append(np.repeat(color, 3, axis=0))
                    continue
                if part:
                    targets = anchors.transforms(self.actor, src, o.bel_part, focal, C, cfg)
                    if not targets:
                        self.missing += 1
                        continue
                    self.attached += len(targets)
                else:
                    world = (
                        captured_world
                        if captured_world is not None
                        else src.matrix_world
                        if self.sample is None
                        else motion.pose(o, self.sample, motion_cache)
                    )
                    targets = [(base if occ else base @ transform_fit) @ C @ world for base in bases]
                tr += len(ids) * len(targets)
                count += 1
                if tr > 105000:
                    raise ValueError("Live limit exceeded. Reduce geometry.")
                palette = None if occ or pbr else colors(src, mats).take(ix, axis=0, mode="clip")
                for i, matrix in enumerate(targets):
                    if fx:
                        _, zoom, spin, shift = fx
                        rot = (
                            bases[i].to_3x3()
                            if not part
                            else (matrix @ C.inverted()).to_quaternion().to_matrix()
                        )
                        matrix = matrix @ Matrix.Rotation(-spin, 4, "Y") @ Matrix.Scale(zoom, 4)
                        matrix.translation += rot @ Vector(shift)
                    transform = np.array(matrix, dtype="f")
                    if (
                        not cfg.logic
                        and not part
                        and cfg.action == "EXPLODE"
                        and cfg.driver in ("AUTO", "MANUAL")
                        and not occ
                    ):
                        center = Vector(tuple((pts.min(axis=0) + pts.max(axis=0)) * 0.5))
                        displacement = transform_fit @ C @ world @ center
                        if not use_body and not cfg.use_hand and cfg.mode == "HEAD":
                            displacement.y -= transform_fit.translation.y
                        transform[:3, 3] += np.array(bases[i].to_3x3() @ displacement) * (
                            0.92 * self.actor.progress
                        )
                    v = (pts @ transform[:3, :3].T + transform[:3, 3])[ids]
                    if pbr and not occ:
                        alt = (
                            (use_body or multi_face)
                            and not part
                            and cfg.body_contrast
                            and tuple(self.rig_poses)[i] == "B"
                        )
                        self.renderer.add(src, v, ix, normals, uv, transform, alt, cfg, look)
                        continue
                    verts.append(v.reshape(-1, 3))
                    color = np.zeros((len(ids), 4), "f") if occ else shade(v, palette)
                    if (
                        (use_body or multi_face)
                        and not part
                        and not occ
                        and cfg.body_contrast
                        and tuple(self.rig_poses)[i] == "B"
                    ):
                        color = color[:, [1, 0, 2, 3]]
                    shades.append(np.repeat(color, 3, axis=0))
        backdrop = []
        backcolors = []
        if table.active(cfg) and model is not None and cfg.hand_view != "DEPTH" and cfg.body_view != "MASK":
            if cfg.plane_clip:
                table.geometry(cfg, model, verts, shades)
            else:
                table.geometry(cfg, model, backdrop, backcolors)
        self.mask_tris = 0
        if cfg.depth_map:
            from .lab import registered_depth

            surface = registered_depth(cfg.depth_map, focal, cfg.range_cm)
            if len(surface):
                verts.append(surface)
                shades.append(np.zeros((len(surface), 4), "f"))
        if cfg.hand_view != "DEPTH" and (cfg.body_depth != "OFF" or cfg.body_view == "MASK"):
            for person in people:
                mesh = body.surface(person, focal, cfg.body_depth == "FRONT", cfg.body_bias)
                if mesh is None:
                    continue
                self.mask_tris += len(mesh) // 3
                verts.append(mesh)
                col = np.zeros((len(mesh), 4), "f")
                if cfg.body_view == "MASK":
                    col[:] = body.COLORS[person["slot"]]
                    col[:, 3] = 0.74
                shades.append(col)
        self.note = ""
        detected = self.actor.hands()
        self.hand_triangles = 0
        for hand in (
            detected if (cfg.hand_occlusion and cfg.body_view != "MASK") or cfg.hand_view == "DEPTH" else ()
        ):
            mesh = hands.surface(hand, focal, cfg)
            if mesh is None:
                continue
            self.hand_triangles += len(mesh) // 3
            verts.append(mesh)
            color = np.zeros((len(mesh), 4), "f")
            if cfg.hand_view == "DEPTH":
                depth = np.clip((-mesh[:, 2] - 15) / 115, 0, 1)
                color[:, 0] = 0.13 + 0.68 * depth
                color[:, 1] = 1 - 0.78 * depth
                color[:, 2] = 0.78 + 0.18 * depth
                color[:, 3] = 0.92
            shades.append(color)
        if cfg.hand_view == "DEPTH":
            self.note = "Hand surface" if detected else "No hand in view"
        elif cfg.body_view == "MASK":
            self.note = "People mask" if people else "No person in view"
        elif use_body and not bases and not self.attached:
            if not self.actor.bodies:
                self.note = "Body data missing. Use Track MP4."
            elif not body.selected(people, cfg.body_slot):
                self.note = "Waiting for body " + cfg.body_slot
            else:
                self.note = "Waiting for pose or anchor"
        elif multi_face and not bases:
            self.note = "Waiting for the selected face"
        elif use_body or multi_face:
            pass
        elif self.missing:
            self.note = f"{self.missing} part anchor(s) out of view"
        elif table.active(cfg):
            self.note = "Click to place" if cfg.place else self.plane_note
        elif model is None and not self.attached:
            self.note = "Hand lost" if cfg.use_hand else "Face lost"
        elif tr > 24000:
            self.note = "Over export budget"
        elif not count:
            self.note = "No visible parts"
        elif (
            not cfg.logic
            and cfg.driver == "AUTO"
            and cfg.hand_trigger == "NONE"
            and cfg.trigger == "TAP"
            and not self.actor.cues
        ):
            self.note = "Click Trigger to test a tap"
        elif any(
            m
            and m.node_tree
            and any(
                n.type == "BSDF_PRINCIPLED" and n.inputs["Base Color"].is_linked for n in m.node_tree.nodes
            )
            for m in mats
        ):
            self.note = "Texture uses fallback color"
        tracked = hands.choose(detected, cfg.which_hand)
        self.stats = f"{count} parts   /   {tr:,} tris"
        if tracked:
            self.stats = f"{len(detected)} hand{'s' if len(detected) > 1 else ''}   /   {tracked['side']}   /   {tracked['gesture']}"
        elif self.actor.count and not self.actor.has_hands and cfg.hand_tools:
            self.note = "Face track only. Use Track MP4."
        elif cfg.hand_tools and not detected and not self.note:
            self.stats = "No hand in view"
        if cfg.body_view != "CLEAN" or cfg.body_tools or use_body:
            ids = " + ".join(b["slot"] for b in people) or "None"
            self.stats = (
                f"Tracks  {ids}    /    {self.attached} part anchors"
                if self.attached
                else f"Tracks  {ids}    /    {tr:,} tris"
            )
            if self.actor.count and not self.actor.bodies:
                self.note = "No body track. Use Track MP4."
        if multi_face:
            ids = " + ".join(self.rig_poses) or "None"
            self.stats = f"Faces  {ids}    /    {tr:,} tris"
            if self.actor.count and not self.actor.bodies:
                self.note = "Reanalyze with Track MP4"
        if cfg.driver == "TAKE":
            if self.take:
                self.stats = f"F {self.take.start + self.take.index(self.actor, cfg)}    /    {tr:,} tris"
            else:
                self.note = "Capture motion to play the rig"
        near, far = 1.0, 3600.0
        proj = Matrix(
            (
                (2 * focal / W, 0, 0, 0),
                (0, 2 * focal / H, 0, 0),
                (0, 0, -(far + near) / (far - near), -2 * far * near / (far - near)),
                (0, 0, -1, 0),
            )
        )
        if pbr:
            shades = [shading.linear_premul(z) for z in shades]
            backcolors = [shading.linear_premul(z) for z in backcolors]
        blend = gpu.state.blend_get()
        depth = gpu.state.depth_test_get()
        write = gpu.state.depth_mask_get()
        try:
            with self.fbo.bind(), gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                gpu.state.depth_mask_set(True)
                gpu.state.active_framebuffer_get().clear(color=(0, 0, 0, 0), depth=1)
                gpu.state.depth_test_set("LESS_EQUAL")
                gpu.state.blend_set("NONE")
                gpu.matrix.load_matrix(Matrix.Identity(4))
                gpu.matrix.load_projection_matrix(proj)
                if backdrop:
                    # With clipping disabled the shadow and guide must never hide geometry.
                    gpu.state.depth_mask_set(False)
                    sh = gpu.shader.from_builtin("SMOOTH_COLOR")
                    sh.bind()
                    batch_for_shader(sh, "TRIS", {"pos": backdrop[0], "color": backcolors[0]}).draw(sh)
                    gpu.state.depth_mask_set(True)
                if verts:
                    sh = gpu.shader.from_builtin("SMOOTH_COLOR")
                    batch = batch_for_shader(
                        sh, "TRIS", {"pos": np.concatenate(verts), "color": np.concatenate(shades)}
                    )
                    sh.bind()
                    batch.draw(sh)
                if pbr:
                    self.renderer.draw(ctx, proj, self.actor)
                    if self.renderer.warnings:
                        self.note = self.renderer.warnings[0]
        finally:
            gpu.state.depth_mask_set(write)
            gpu.state.depth_test_set(depth)
            gpu.state.blend_set(blend)
        self.flow.history.append((time.perf_counter() - then) * 1000)
        self.dirty = False
        self.drawn += 1

    def draw(self, ctx, x, y, w, h, snap=None):
        from gpu_extras.presets import draw_texture_2d
        import gpu

        if self.dirty or self.fbo is None:
            try:
                self.refresh(ctx)
                self.error = ""
            except Exception as e:
                if self.error != str(e):
                    import traceback

                    traceback.print_exc()
                self.error = str(e)
                self.dirty = False
        if self.error or not self.fbo:
            return
        gpu.state.blend_set("ALPHA")
        if self.has_pbr:
            self.bench.capture(self.actor, self.fbo.texture_color, ctx.scene.bel)
            self.renderer.present(
                ctx.scene.bel,
                self.fbo.texture_color,
                x,
                y,
                w,
                h,
                self.bench if self.bench.current(self.actor) else None,
                snap,
                self.actor.texture,
            )
        else:
            draw_texture_2d(self.fbo.texture_color, (x, y), w, h)
        if ctx.scene.bel.body_view != "CLEAN" and ctx.scene.bel.hand_view != "DEPTH":
            body.guides(self.actor.people(), ctx.scene.bel, x, y, w, h)
        if ctx.scene.bel.hand_view == "JOINTS":
            hands.guides(self.actor.hands(), ctx.scene.bel, x, y, w, h)
        gpu.state.blend_set("NONE")


studio = Studio()


@persistent
def update(scene, dg):
    if not studio.on:
        return
    for u in dg.updates:
        if isinstance(u.id, bpy.types.Mesh):
            studio.cache.clear()
        if isinstance(u.id, bpy.types.Object) and u.is_updated_geometry:
            studio.cache.pop(u.id.original.session_uid, None)
    studio.invalidate()


def changed(self, ctx):
    if studio.on:
        studio.invalidate()


class LiveAction(bpy.types.Operator):
    bl_idname = "bel.control"
    bl_label = "Preview controls"
    operation: bpy.props.StringProperty()

    def execute(self, ctx):
        from .preview import m

        c = ctx.scene.bel
        if self.operation in {"LIVE", "REF"}:
            studio.switch(m, self.operation == "REF")
        elif self.operation == "STOP":
            studio.stop()
            m.run()
            if m.count:
                m.seek(m.cursor)
            _, a = m.find()
            if a:
                a.tag_redraw()
        elif self.operation == "CLEAR_TAKE":
            studio.take = None
            c.driver = "EDIT"
            studio.invalidate()
        elif self.operation == "BIND_MAPS":
            studio.cache.clear()
            studio.renderer.reset()
            studio.invalidate()
        elif self.operation == "TRACK_PATCH":
            try:
                table.begin(studio.actor, c)
            except (ValueError, OSError) as e:
                self.report({"ERROR"}, str(e))
                return {"CANCELLED"}
            studio.invalidate()
        elif self.operation == "CLEAR_PATCH":
            table.click(studio.actor, c, 0.5, 0.69)
            studio.invalidate()
        elif self.operation == "BODY_RESET":
            c.body_offset = (0, 0, 0)
            c.body_rotation = (0, 0, 0)
            c.body_scale = 1
        elif self.operation == "BODY_FIT":
            dg = ctx.evaluated_depsgraph_get()
            points = [
                C @ o.evaluated_get(dg).matrix_world @ Vector(p)
                for o in ctx.scene.objects
                if o.session_uid in studio.objects
                and o.visible_get()
                and not anchors.assigned(o)
                and not o.get("bel_occluder")
                for p in o.evaluated_get(dg).bound_box
            ]
            if not points:
                self.report({"ERROR"}, "Rebind a visible rig first.")
                return {"CANCELLED"}
            low = Vector(tuple(map(min, zip(*points))))
            high = Vector(tuple(map(max, zip(*points))))
            scale = 42 / max(0.0001, max(high - low))
            offset = -(low + high) * (0.5 * scale) + Vector((0, 0, 10))
            if not 0.01 <= scale <= 100 or max(map(abs, offset)) > 250:
                self.report({"ERROR"}, "Center the rig near the origin. Use centimeter units.")
                return {"CANCELLED"}
            c.body_scale = scale
            c.body_rotation = (0, 0, 0)
            c.body_offset = offset
        elif self.operation == "HAND_AUTO":
            dg = ctx.evaluated_depsgraph_get()
            corners = [
                C @ o.evaluated_get(dg).matrix_world @ Vector(p)
                for o in ctx.scene.objects
                if o.session_uid in studio.objects
                and o.visible_get()
                and not anchors.assigned(o)
                and not o.get("bel_occluder")
                for p in o.evaluated_get(dg).bound_box
            ]
            if not corners:
                self.report({"ERROR"}, "Rebind a visible mesh first.")
                return {"CANCELLED"}
            lo = Vector(tuple(map(min, zip(*corners))))
            hi = Vector(tuple(map(max, zip(*corners))))
            scale = 13 / max(1.0e-5, max(hi - lo))
            offset = -(lo + hi) * (0.5 * scale) + Vector((0, 0, 3.5))
            if not 0.01 <= scale <= 10 or max(map(abs, offset)) > 60:
                self.report({"ERROR"}, "Center the rig near the origin and use centimeter units.")
                return {"CANCELLED"}
            c.hand_scale = scale
            c.hand_turn = (0, 0, 0)
            c.hand_offset = offset
        elif self.operation == "HAND_RESET":
            c.hand_offset = (0, 0, 0)
            c.hand_scale = 1
            c.hand_turn = (0, 0, 0)
        elif self.operation == "RESET":
            c.offset = (0, 0, 0)
            c.turn = (0, 0, 0)
            c.fit = 1
        elif self.operation == "BIND":
            try:
                studio.bind(ctx)
            except ValueError as e:
                self.report({"ERROR"}, str(e))
                return {"CANCELLED"}
        elif self.operation == "TRIGGER":
            a = studio.actor
            if a.stream:
                a.event_on = not a.event_on
                a.last_cue = a.clock
            elif a.count:
                if a.cursor in a.cues:
                    a.cues.remove(a.cursor)
                else:
                    a.cues.append(a.cursor)
                if not a.playing:
                    a.toggle()
        elif self.operation == "CLEAR":
            a = studio.actor
            a.cues = []
            a.event_on = False
            a.event_key = None
            a.position = ctx.scene.frame_start
            if not a.stream:
                a.seek(0)
        elif self.operation == "FREEZE":
            studio.actor.toggle()
        studio.invalidate()
        return {"FINISHED"}


from bpy_extras.io_utils import ImportHelper


class LiveFile(bpy.types.Operator, ImportHelper):
    bl_idname = "bel.analyze"
    bl_label = "Track local actor"
    filter_glob: bpy.props.StringProperty(default="*.mp4", options={"HIDDEN"})

    def execute(self, ctx):
        try:
            studio.actor.analyse(self.filepath, ctx.scene.bel.fit_input)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        studio.invalidate()
        return {"FINISHED"}


class LiveCamera(bpy.types.Operator):
    bl_idname = "bel.camera"
    bl_label = "Start camera"

    def invoke(self, ctx, event):
        if studio.actor.stream:
            return self.execute(ctx)
        return ctx.window_manager.invoke_props_dialog(self, width=390)

    def draw(self, ctx):
        self.layout.label(text="Use the default camera for local body, hand and face tracking?")
        self.layout.label(text="No recording. Stop with End camera or close the dock.")

    def execute(self, ctx):
        try:
            if not studio.on:
                return {"CANCELLED"}
            if studio.actor.stream:
                studio.actor.select(ctx.scene.bel.clip)
            else:
                studio.actor.start_camera(fit=ctx.scene.bel.fit_input)
            studio.invalidate()
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class LiveStart(bpy.types.Operator):
    bl_idname = "bel.live"
    bl_label = "Start live preview"

    def execute(self, ctx):
        from .preview import m

        try:
            studio.start(ctx, m)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


def register():
    for cls in (LiveFile, LiveCamera):
        bpy.utils.register_class(cls)
    bpy.utils.register_class(LiveAction)
    bpy.utils.register_class(LiveStart)
    bpy.utils.register_class(face_surface.AddFace)
    bpy.app.handlers.depsgraph_update_post.append(update)


def unregister():
    studio.stop()
    bpy.app.handlers.depsgraph_update_post.remove(update)
    for cls in (LiveFile, LiveCamera):
        bpy.utils.unregister_class(cls)
    bpy.utils.unregister_class(LiveAction)
    bpy.utils.unregister_class(face_surface.AddFace)
    bpy.utils.unregister_class(LiveStart)
