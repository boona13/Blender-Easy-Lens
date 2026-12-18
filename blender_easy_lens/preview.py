# SPDX-License-Identifier: GPL-3.0-or-later
"""Session-only portrait monitor in a dedicated Blender editor."""

from pathlib import Path
from .live import studio
from . import table
import bpy, time, shutil, os, subprocess, tempfile, math
from bpy_extras.io_utils import ImportHelper
from bpy.app.handlers import persistent

WIDTH, HEIGHT, FPS = 450, 800, 24
FRAME = WIDTH * HEIGHT * 4


class Monitor:
    other = None
    side = "A"
    area = 0
    process = None
    raw = None
    texture = None
    current = -1
    count = 0
    play = False
    cursor = 0
    stamp = 0
    label = "No render loaded"
    status = "Build a Lens or load an MP4"
    source = ""
    actor_id = ""
    events = None

    def find(self):
        if self.area:
            for win in bpy.context.window_manager.windows:
                for a in win.screen.areas:
                    if a.as_pointer() == self.area and a.type == "IMAGE_EDITOR":
                        return win, a
        return None, None

    def show(self, ctx):
        win, a = self.find()
        if not a:
            win = ctx.window
            if not win:
                raise ValueError("Use Lens Preview in the 3D Viewport.")
            source = (
                ctx.area
                if ctx.area and ctx.area.type == "VIEW_3D"
                else max(
                    (v for v in win.screen.areas if v.type == "VIEW_3D"), key=lambda v: v.width, default=None
                )
            )
            if not source:
                raise ValueError("Open Lens Preview from a 3D Viewport.")
            before = {v.as_pointer() for v in win.screen.areas}
            if source.width < 440 * ctx.preferences.system.ui_scale:
                raise ValueError("Widen the 3D Viewport to open the preview.")
            with ctx.temp_override(window=win, area=source):
                if "FINISHED" not in bpy.ops.screen.area_split(direction="VERTICAL", factor=0.63):
                    raise ValueError("Cannot split this viewport.")
            match = [v for v in win.screen.areas if v.as_pointer() not in before]
            if not match:
                raise ValueError("Could not find the new viewport.")
            a = match[0]
            a.type = "IMAGE_EDITOR"
            self.area = a.as_pointer()
            sp = a.spaces.active
            sp.show_region_ui = False
            sp.show_region_toolbar = False
            sp.show_region_header = False
            sp.overlay.show_overlays = False
        a.tag_redraw()
        self.run()

    def run(self):
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick, first_interval=0.03)

    def dismiss(self):
        studio.stop()
        win, a = self.find()
        self.area = 0
        self.play = False
        if a:
            a.spaces.active.show_region_header = True
            with bpy.context.temp_override(window=win, area=a):
                try:
                    bpy.ops.screen.area_close()
                except RuntimeError:
                    a.tag_redraw()

    def snapshot(self):
        return self.raw, self.count, self.label, self.source, self.side, self.actor_id, self.events

    def compare(self):
        if self.other is None or not self.count or self.process:
            return
        old = self.snapshot()
        self.raw, self.count, self.label, self.source, self.side, self.actor_id, self.events = self.other
        self.other = old
        self.current = -1
        self.seek(self.cursor)

    def clear(self, keep=False):
        if not keep and self.other:
            self.other[0].close()
            self.other = None
            self.side = "A"

        if self.process:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
        if self.raw:
            self.raw.close()
        self.raw = self.process = self.texture = None
        self.current = -1
        self.cursor = self.count = 0
        self.play = False
        self.source = ""
        self.actor_id = ""
        self.events = None
        self.label = "No render loaded"
        self.status = "Build a Lens or load an MP4"

    def load(self, filename, name, source="MP4", actor_id=""):
        path = Path(filename).resolve()
        if not path.is_file() or path.suffix.lower() != ".mp4":
            raise ValueError("Select an MP4 file.")
        exe = shutil.which(
            "ffmpeg",
            path=os.environ.get("PATH", "")
            + os.pathsep
            + "/opt/homebrew/bin"
            + os.pathsep
            + "/usr/local/bin",
        )
        if not exe:
            raise ValueError("Install FFmpeg to use the preview dock.")
        if self.count:
            if self.other:
                self.other[0].close()
            self.other = self.snapshot()
            self.side = "B" if self.side == "A" else "A"
            self.raw = None
        self.clear(keep=True)
        self.label = name[:33]
        self.status = "Loading render…"
        self.source = source
        self.actor_id = actor_id
        self.raw = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [
                exe,
                "-nostdin",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(path),
                "-an",
                "-t",
                "30",
                "-vf",
                f"fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,vflip",
                "-pix_fmt",
                "rgba",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            stdout=self.raw,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        self.run()

    def read_texture(self, k):
        import gpu, numpy as np

        k = max(0, min(k, self.count - 1))
        if self.current != k or self.texture is None:
            self.raw.seek(k * FRAME)
            arr = np.frombuffer(self.raw.read(FRAME), dtype=np.uint8).astype("f")
            arr *= 1.0 / 255
            self.texture = gpu.types.GPUTexture(
                (WIDTH, HEIGHT), format="RGBA8", data=gpu.types.Buffer("FLOAT", FRAME, arr)
            )
            self.current = k
        return self.texture

    def seek(self, frame):
        self.cursor = max(0, min(int(frame), self.count - 1))
        self.stamp = time.monotonic() - self.cursor / FPS
        self.run()
        win, a = self.find()
        if a:
            a.tag_redraw()

    def toggle(self):
        if not self.count:
            return
        self.play = not self.play
        self.seek(self.cursor)


m = Monitor()


def comparable(a, c):
    return (
        c.pbr
        and a.count
        and a.portrait is None
        and not a.stream
        and not a.standalone
        and a.texture is not None
        and m.source == "SNAP"
        and m.count
        and not m.process
        and m.actor_id == c.clip == a.choice
        and not getattr(a, "imported", False)
    )


def draw_snap_left(tex, x, y, w, h, f):
    # Use the same display transform and sampling as Blender's standalone IMAGE draw.
    import gpu
    from gpu_extras.batch import batch_for_shader

    if f <= 0:
        return
    shader = gpu.shader.from_builtin("IMAGE")
    uv = ((0, 0), (f, 0), (f, 1), (0, 1))
    batch = batch_for_shader(shader, "TRIS", {"pos": uv, "texCoord": uv}, indices=((0, 1, 2), (2, 3, 0)))
    with gpu.matrix.push_pop():
        gpu.matrix.translate((x, y))
        gpu.matrix.scale((w, h))
        shader.uniform_sampler("image", tex)
        batch.draw(shader)


def comparison_panel(panel, c, state):
    if not state.visible or not m.count or m.source != "SNAP":
        return
    if not comparable(state.actor, c):
        if state.actor.count:
            panel.label(text="Match actor and use Live materials", icon="INFO")
        return
    row = panel.row(align=True)
    row.prop(c, "compare_snap", expand=True)
    if c.compare_snap != "OFF":
        if c.compare_snap == "WIPE":
            panel.prop(c, "snap_wipe", slider=True)
        panel.prop(c, "snap_delta")
        panel.label(text="Snap render    /    Live", icon="VIEW_CAMERA")


def tick():
    if m.process:
        status = m.process.poll()
        if status is None:
            return 0.06
        m.process = None
        m.count = os.fstat(m.raw.fileno()).st_size // FRAME
        if status or not m.count:
            m.clear()
            m.status = "Video decode failed"
        else:
            m.status = ""
            m.play = not studio.on
            studio.invalidate()
            m.seek(0)
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
    _, a = m.find()
    if studio.on and (not bpy.context.scene or bpy.context.scene.as_pointer() != studio.scene):
        studio.stop()
    if not a:
        studio.stop()
        m.play = False
        return
    if studio.visible:
        actor = studio.actor
        try:
            if actor.choice != bpy.context.scene.bel.clip:
                actor.select(bpy.context.scene.bel.clip)
                studio.invalidate()
            if table.poll(actor, bpy.context.scene.bel):
                studio.invalidate()
                for area in bpy.context.screen.areas:
                    if area.type == "VIEW_3D":
                        area.tag_redraw()
            if actor.tick() or (bpy.context.scene.bel.logic and not actor.count and not actor.proc):
                studio.invalidate()
        except Exception:
            actor.close()
            actor.label = "Input error"
            studio.invalidate()
            import traceback

            traceback.print_exc()
        if studio.dirty:
            a.tag_redraw()
            if bpy.context.scene.bel.diagnostics:
                for area in bpy.context.screen.areas:
                    if area.type == "VIEW_3D":
                        for r in area.regions:
                            if r.type == "UI":
                                r.tag_redraw()
        return 1 / 60
    if m.play and m.count:
        m.cursor = int((time.monotonic() - m.stamp) * FPS) % m.count
    a.tag_redraw()
    if m.play or studio.on:
        return 1 / 48


def layout(w, h):
    u = min(w / 336, h / 565)
    return u, round(16 * u), round(71 * u), round(h - 53 * u)


def draw():
    ctx = bpy.context
    if not ctx.area or ctx.area.as_pointer() != m.area:
        return
    import gpu, blf
    from gpu_extras.batch import batch_for_shader
    from gpu_extras.presets import draw_texture_2d

    w = ctx.region.width
    h = ctx.region.height
    if min(w, h) < 64:
        return
    u, pad, bot, top = layout(w, h)
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")

    def rect(x, y, dx, dy, c):
        pts = [(x, y), (x + dx, y), (x + dx, y + dy), (x, y + dy)]
        b = batch_for_shader(shader, "TRIS", {"pos": pts}, indices=[(0, 1, 2), (0, 2, 3)])
        shader.bind()
        shader.uniform_float("color", c)
        b.draw(shader)

    def text(s, x, y, size, color, align=0):
        blf.size(0, max(8, int(size * u)))
        blf.position(0, x - blf.dimensions(0, s)[0] * align, y, 0)
        blf.color(0, *color)
        blf.draw(0, s)

    white = (0.94, 0.94, 0.97, 1)
    grey = (0.67, 0.69, 0.76, 1)
    mint = (0.33, 0.99, 0.8, 1)
    bg = (0.075, 0.077, 0.108, 1)
    rect(0, 0, w, h, bg)
    rect(0, h - 3 * u, w, 3 * u, mint)
    text("Lens Preview", pad, h - 25 * u, 17, white)
    if studio.visible:
        text("LIVE", w - 65 * u, h - 26 * u, 12, mint, 1)
        actor = studio.actor
        text(actor.label + "    /    " + studio.stats, pad, h - 43 * u, 11, grey)
        scale = min((w - 2 * pad) / WIDTH, (top - bot) / HEIGHT)
        tw, th = int(WIDTH * scale), int(HEIGHT * scale)
        x, y = (w - tw) // 2, (bot + top - th) // 2
        rect(x, y, tw, th, (0.17, 0.12, 0.26, 1))
        actor.draw(x, y, tw, th)
        c = ctx.scene.bel
        snap = None
        if c.compare_snap != "OFF" and comparable(actor, c):
            pos = max(0, min(actor.cursor + c.snap_delta, m.count - 1))
            snap = m.read_texture(pos)
        studio.draw(ctx, x, y, tw, th, snap)
        if snap is None:
            studio.flow.hud(ctx, rect, text, x, y, tw, th, u)
            studio.bench.draw(c, actor, studio.flow.history, rect, text, x, y, tw, th, u)
        else:
            if c.compare_snap == "WIPE":
                draw_snap_left(snap, x, y, tw, th, c.snap_wipe)
                rect(x + tw * c.snap_wipe - u * 0.5, y, u, th, mint)
            label = (
                "DIFF   /   " if c.compare_snap == "DIFF" else ""
            ) + f"SNAP  {pos:03}      LIVE  {actor.cursor:03}"
            rect(x + tw * 0.5 - 105 * u, y + 35 * u, 210 * u, 27 * u, bg)
            text(label, x + tw * 0.5, y + 44 * u, 12, mint, 0.5)
        if actor.stream:
            text("CAMERA ON" if actor.count else "Starting camera…", pad, 25 * u, 14, mint)
        elif actor.count:
            portrait_y = y
            y = 50 * u
            rect(pad, y, w - 2 * pad, 3 * u, (0.25, 0.26, 0.33, 1))
            d = (w - 2 * pad) * actor.cursor / max(1, actor.count - 1)
            rect(pad, y, d, 3 * u, mint)
            rect(pad + d - 2 * u, y - 4 * u, 4 * u, 11 * u, mint)
            text("Pause" if actor.playing else "Play", pad, 18 * u, 14, mint)
            text("Restart", 82 * u, 18 * u, 13, white)
            text(f"{actor.cursor / FPS:04.2f} / {actor.count / FPS:04.2f} s", w - pad, 18 * u, 12, grey, 1)
            y = portrait_y
        else:
            text("Loading actor…" if actor.proc else "Scene only", pad, 26 * u, 14, mint)
        note = studio.error or studio.note
        if note:
            rect(x, y, tw, 26 * u, bg)
            text(note[:41], x + 6 * u, y + 8 * u, 12, (1, 0.76, 0.32, 1))
        elif actor.count:
            from .motion import strength

            c = ctx.scene.bel
            key = c.trigger if c.mode == "WEAR" else "TAP"
            if not c.logic and key != "TAP" and not c.use_hand and c.hand_trigger == "NONE":
                value = strength(actor.row(), key)
                rect(x + 8 * u, y + 9 * u, 114 * u, 24 * u, bg)
                text(
                    {"MOUTH": "Jaw", "SMILE": "Smile", "BROWS": "Brow"}[key],
                    x + 14 * u,
                    y + 16 * u,
                    11,
                    white,
                )
                rect(x + 57 * u, y + 18 * u, 56 * u, 5 * u, (0.31, 0.30, 0.39, 1))
                rect(x + 57 * u, y + 18 * u, 56 * u * value, 5 * u, mint)
            if not c.logic and c.hand_trigger != "NONE" and c.driver == "AUTO":
                from .hands import choose

                tracked = choose(actor.hands(), c.which_hand)
                gesture = tracked["gesture"] if tracked else "Waiting"
                active = (
                    actor.event_on
                    if actor.stream
                    else actor.samples[actor.cursor][3]
                    if hasattr(actor, "samples") and actor.cursor < len(actor.samples)
                    else False
                )
                label = (
                    "Paused"
                    if active and c.action == "PAUSE"
                    else "Playing"
                    if c.action == "PAUSE"
                    else "On"
                    if active
                    else "Off"
                )
                rect(x + 8 * u, y + 9 * u, 130 * u, 24 * u, bg)
                text(gesture + "  /  " + label, x + 17 * u, y + 16 * u, 11, mint if active else white)
            if studio.sample is not None:
                rect(x + tw - 77 * u, y + 9 * u, 69 * u, 24 * u, bg)
                text(f"F {studio.sample:05.1f}", x + tw - 43 * u, y + 16 * u, 11, mint, 0.5)

        return
    text((m.source + "   /   " if m.source else "") + m.label, pad, h - 43 * u, 10, grey)
    if m.other and m.count:
        for i, side in enumerate(("A", "B")):
            x = w - u * (132 - 34 * i)
            rect(x, h - 36 * u, 30 * u, 25 * u, mint if m.side == side else (0.22, 0.22, 0.3, 1))
            text(side, x + 15 * u, h - 28 * u, 13, bg if m.side == side else white, 0.5)
    else:
        text(m.source, w - 60 * u, h - 26 * u, 10, mint, 1)
    text("×", w - 38 * u, h - 29 * u, 22, white, 0.5)
    if m.count:
        if (
            studio.on
            and studio.reference
            and m.events
            and ctx.scene.bel.replay_snap
            and m.actor_id == studio.actor.choice
            and studio.actor.count
        ):
            studio.actor.seek(m.cursor)
            studio.flow.sync(ctx, studio)
        m.read_texture(m.cursor)
        scale = min((w - 2 * pad) / WIDTH, (top - bot) / HEIGHT)
        tw = int(WIDTH * scale)
        th = int(HEIGHT * scale)
        draw_texture_2d(m.texture, ((w - tw) // 2, (bot + top - th) // 2), tw, th)
    else:
        text(m.status, w / 2, h / 2, 14, grey, 0.5)
    length = w - pad * 2
    y = 50 * u
    rect(pad, y, length, 3 * u, (0.25, 0.26, 0.33, 1))
    d = length * m.cursor / max(1, m.count - 1)
    rect(pad, y, d, 3 * u, mint)
    rect(pad + d - 2 * u, y - 4 * u, 4 * u, 11 * u, mint)
    text("Pause" if m.play else "Play", pad, 18 * u, 14, mint)
    text("Restart", 82 * u, 18 * u, 13, white)
    text(f"{m.cursor / FPS:04.2f}  /  {m.count / FPS:04.2f} s", w - pad, 18 * u, 12, grey, 1)
    gpu.state.blend_set("NONE")


class BELMonitor(bpy.types.Operator):
    bl_idname = "bel.monitor"
    bl_label = "Open Lens Preview"

    def execute(self, ctx):
        try:
            m.show(ctx)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class BELLoad(bpy.types.Operator, ImportHelper):
    bl_idname = "bel.load_render"
    bl_label = "Load a Render"
    filter_glob: bpy.props.StringProperty(default="*.mp4", options={"HIDDEN"})

    def execute(self, ctx):
        try:
            if studio.on:
                studio.stop()
            m.show(ctx)
            m.load(self.filepath, Path(self.filepath).stem)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class BELTransport(bpy.types.Operator):
    bl_idname = "bel.transport"
    bl_label = "Preview transport"

    @classmethod
    def poll(cls, ctx):
        return (
            ctx.area is not None
            and ctx.area.as_pointer() == m.area
            and ctx.area.type == "IMAGE_EDITOR"
            and ctx.region
            and ctx.region.type == "WINDOW"
        )

    def seek(self, ctx, event):
        u, pad, _, _ = layout(ctx.region.width, ctx.region.height)
        player = studio.actor if studio.visible else m
        player.seek((event.mouse_region_x - pad) / (ctx.region.width - 2 * pad) * (player.count - 1))
        if studio.visible:
            studio.invalidate()

    def invoke(self, ctx, event):
        w, h = ctx.region.width, ctx.region.height
        u, pad, bot, top = layout(w, h)
        x, y = event.mouse_region_x, event.mouse_region_y
        if y > top and x > w - 54 * u:
            bpy.app.timers.register(m.dismiss, first_interval=0.01)
        elif studio.visible:
            actor = studio.actor
            c = ctx.scene.bel
            if table.active(c) and c.place:
                scale = min((w - 2 * pad) / WIDTH, (top - bot) / HEIGHT)
                tw, th = int(WIDTH * scale), int(HEIGHT * scale)
                left, bottom = (w - tw) // 2, (bot + top - th) // 2
                if left <= x < left + tw and bottom <= y < bottom + th:
                    table.click(actor, c, (x - left) / tw, 1 - (y - bottom) / th)
                    studio.invalidate()
                    return {"FINISHED"}
            if c.logic:
                scale = min((w - 2 * pad) / WIDTH, (top - bot) / HEIGHT)
                tw, th = int(WIDTH * scale), int(HEIGHT * scale)
                left, bottom = (w - tw) // 2, (bot + top - th) // 2
                if (
                    left <= x < left + tw
                    and bottom <= y < bottom + th
                    and studio.flow.receive(ctx, studio, (x - left) / tw, 1 - (y - bottom) / th)
                ):
                    return {"FINISHED"}
            if actor.stream:
                return {"FINISHED"}
            if 36 * u <= y < bot and actor.count:
                self.resume = actor.playing
                actor.playing = False
                self.seek(ctx, event)
                ctx.window_manager.modal_handler_add(self)
                return {"RUNNING_MODAL"}
            elif y < 36 * u and x > 73 * u and x < 148 * u:
                actor.seek(0)
            else:
                actor.toggle()
            studio.invalidate()
        elif y > top and x > w - 140 * u and m.other:
            if ("A" if x < w - 100 * u else "B") != m.side:
                m.compare()
        elif 36 * u <= y < bot and m.count:
            self.resume = m.play
            m.play = False
            self.seek(ctx, event)
            ctx.window_manager.modal_handler_add(self)
            return {"RUNNING_MODAL"}
        elif y < 36 * u and x > 73 * u and x < 148 * u:
            m.seek(0)
        else:
            m.toggle()
        return {"FINISHED"}

    def modal(self, ctx, event):
        if event.type == "MOUSEMOVE":
            self.seek(ctx, event)
        if event.type in {"LEFTMOUSE", "ESC", "RIGHTMOUSE"}:
            if studio.visible:
                studio.actor.playing = self.resume
                studio.actor.seek(studio.actor.cursor)
                studio.invalidate()
            else:
                m.play = self.resume
                m.seek(m.cursor)
            return {"FINISHED"}
        return {"RUNNING_MODAL"}


@persistent
def reset(*args):
    studio.stop()
    m.clear()
    m.area = 0


classes = (BELMonitor, BELLoad, BELTransport)
keys = []


def register():
    global handler
    for cls in classes:
        bpy.utils.register_class(cls)
    if bpy.app.background:
        return
    handler = bpy.types.SpaceImageEditor.draw_handler_add(draw, (), "WINDOW", "POST_PIXEL")
    km = bpy.context.window_manager.keyconfigs.addon.keymaps.new(
        name="Image Editor Tool: Sample", space_type="IMAGE_EDITOR", tool=True
    )
    keys.append((km, km.keymap_items.new("bel.transport", "LEFTMOUSE", "PRESS", head=True)))
    bpy.app.handlers.load_pre.append(reset)
    if hasattr(bpy.app.handlers, "exit_pre"):
        bpy.app.handlers.exit_pre.append(reset)


def unregister():
    if not bpy.app.background:
        if bpy.app.timers.is_registered(tick):
            bpy.app.timers.unregister(tick)
        for km, item in keys:
            km.keymap_items.remove(item)
        keys.clear()
        bpy.types.SpaceImageEditor.draw_handler_remove(handler, "WINDOW")
        bpy.app.handlers.load_pre.remove(reset)
        if hasattr(bpy.app.handlers, "exit_pre"):
            bpy.app.handlers.exit_pre.remove(reset)
        _, a = m.find()
        if a:
            a.spaces.active.show_region_header = True
    reset(None)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
