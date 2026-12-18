# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep evaluated mesh samples in RAM and replay them on the independent actor clock."""

from dataclasses import dataclass
import bpy, math, time
from . import anchors, hands, motion

LIMIT = 192 * 1024 * 1024


@dataclass
class Take:
    frames: list
    fps: float
    start: int
    memory: int
    elapsed: float
    instances: int

    @property
    def summary(self):
        return f"{len(self.frames)} frames  /  {self.memory / 1048576:.1f} MiB  /  {self.elapsed:.2f} s"

    def index(self, actor, c):
        if c.take_source == "TIME":
            t = actor.clock if actor.stream else actor.cursor / 24.0
            return int(t * self.fps + 1.0e-6) % len(self.frames)
        if c.take_source == "POSE":
            value = c.mix
        elif c.take_source == "GRIP":
            h = hands.choose(actor.hands(), c.which_hand)
            if h:
                points = h["p"]
                reach = sum(math.dist(points[i, :2], points[0, :2]) for i in (8, 12, 16, 20)) / (
                    4 * h["unit"]
                )
                value = (reach - 7.2) / 10.3
            else:
                value = 0.0
        elif c.take_source == "DUO":
            value = float(len(actor.people()) == 2)
        else:
            value = motion.strength(actor.row(), c.take_source)
        v = max(0.0, min(1.0, value / c.response))
        first = max(0, min(len(self.frames) - 1, c.take_first - self.start))
        last = max(0, min(len(self.frames) - 1, c.take_last - self.start))
        return round(first + (last - first) * v)

    def objects(self, actor, c):
        for ob, geometry, world, instanced in self.frames[self.index(actor, c)]:
            try:
                if not instanced and not ob.visible_get():
                    continue
            except ReferenceError:
                raise ValueError("Mesh changed. Capture motion again.") from None
            yield ob, geometry, world


def capture(ctx, studio):
    from .live import meshdata

    scene = ctx.scene
    if ctx.mode != "OBJECT" or not studio.visible:
        raise ValueError("Use Object Mode and open Live.")
    if ctx.screen.is_animation_playing:
        raise ValueError("Pause the Blender timeline first.")
    if studio.actor.stream:
        raise ValueError("Stop the input stream to capture Blender motion.")
    start, end = scene.frame_start, scene.frame_end
    if not 1 <= end - start + 1 <= 240:
        raise ValueError("Use a scene range of 1–240 frames.")
    pinned = [o for o in scene.objects if o.session_uid in studio.objects and o.visible_get()]
    if not pinned:
        raise ValueError("Rebind the visible meshes.")
    if any(anchors.assigned(o) for o in pinned):
        raise ValueError("Use Rig for every part when capturing motion.")
    prev = scene.frame_current, scene.frame_subframe
    began = time.monotonic()
    frames = []
    mem = 0
    max_inst = 0
    player = studio.actor
    playing = player.playing
    player.playing = False
    wm = ctx.window_manager
    wm.progress_begin(0, end - start + 1)
    try:
        for i in range(start, end + 1):
            scene.frame_set(i)
            dg = ctx.evaluated_depsgraph_get()
            frame = []
            parts = {}
            triangles = 0
            instances = 0

            def add(o, world, instance):
                nonlocal mem, triangles
                key = o.session_uid
                if key not in parts:
                    piece = parts[key] = meshdata(o, dg, True)
                    if piece is not None:
                        coords = {id(v): v.nbytes for v in piece[-1].values()}
                        mem += sum(coords.values()) + sum(a.nbytes for a in piece[:-1] if a is not None)
                piece = parts[key]
                if piece is None:
                    return
                triangles += len(piece[1])
                mem += 192
                if triangles > 105000 or len(frame) >= 1024:
                    raise ValueError("Reduce mesh or instance count.")
                if mem > LIMIT:
                    raise ValueError("Over 192 MiB. Shorten the frame range or simplify meshes.")
                frame.append((o, piece, world.copy(), instance))

            for o in pinned:
                if o.visible_get():
                    add(o, o.evaluated_get(dg).matrix_world, False)
            for item in dg.object_instances:
                if (
                    not item.is_instance
                    or not item.parent
                    or item.parent.original.session_uid not in studio.objects
                ):
                    continue
                if item.object and item.object.type == "MESH":
                    add(item.object.original, item.matrix_world, True)
                    instances += 1
            max_inst = max(max_inst, instances)
            frames.append(frame)
            wm.progress_update(i - start + 1)
    finally:
        scene.frame_set(prev[0], subframe=prev[1])
        wm.progress_end()
        player.playing = playing
        player.seek(player.cursor)
        studio.cache.clear()
        studio.invalidate()
    if not any(frames):
        raise ValueError("No mesh geometry in the scene range.")
    return Take(
        frames, scene.render.fps / scene.render.fps_base, start, mem, time.monotonic() - began, max_inst
    )


class Capture(bpy.types.Operator):
    bl_idname = "bel.capture_motion"
    bl_label = "Capture motion"
    bl_description = (
        "Read evaluated geometry for each Blender frame, restore the timeline, then loop the result in Live"
    )

    def execute(self, ctx):
        from .live import studio

        try:
            result = capture(ctx, studio)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        studio.take = result
        ctx.scene.bel.driver = "TAKE"
        studio.invalidate()
        return {"FINISHED"}
