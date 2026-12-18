# SPDX-License-Identifier: GPL-3.0-or-later
"""Transient diagnostics. Reference textures contain the effect only, never the source image."""

import bpy
from .logic_core import FPS


class Bench:
    def __init__(self):
        self.frame = None
        self.ref = None
        self.request = False
        self.glow = 0.0
        self.source = None
        self.records = []
        self.record = False
        self.begin = None
        self.warning = ""

    def watch(self, a):
        if self.source != a.revision:
            self.__init__()
            self.source = a.revision
        if not self.record or not a.count:
            return
        # Hold the most recent tracking sample at 24 Hz between stream packets.
        if a.stream:
            if self.begin is None:
                self.begin = a.clock
            k = int((a.clock - self.begin) * FPS)
            while len(self.records) < min(k, 240) and self.records:
                self.records.append(self.records[-1])
            if k < 240:
                packet = (a.row(), a.hands(), a.people())
                if len(self.records) == k:
                    self.records.append(packet)
                else:
                    self.records[k] = packet
        else:
            if self.begin is None:
                self.begin = a.cursor
            k = (a.cursor - self.begin) % a.count
            if k + 1 < len(self.records):
                self.record = False
                return
            while len(self.records) <= k and len(self.records) < 240:
                j = (self.begin + len(self.records)) % a.count
                self.records.append(
                    (a.track[j], a.fingers[j] if a.fingers else [], a.bodies[j] if a.bodies else [])
                )
        if len(self.records) >= 240:
            self.record = False

    def replay(self, a):
        if not self.records:
            raise ValueError("Record tracking first.")
        samples = self.records
        a.close()
        a.track, a.fingers, a.bodies = map(list, zip(*samples))
        a.has_hands = True
        a.count = len(samples)
        a.label = "Tracking take"
        a.standalone = True
        a.playing = True
        a.seek(0)
        self.__init__()
        self.source = a.revision
        self.records = samples

    def current(self, a):
        return self.ref is not None and self.source == a.revision and self.frame == a.cursor

    def capture(self, a, texture, c):
        import gpu

        if not self.request:
            return
        self.request = False
        if a.stream or a.revision != self.source:
            return
        try:
            self.ref = gpu.types.GPUTexture(
                (texture.width, texture.height), format="RGBA16F", data=texture.read()
            )
            self.glow = float(c.bloom if c.inspect == "PBR" else 0)
            self.frame = a.cursor
            self.warning = ""
        except (RuntimeError, ValueError, TypeError) as ex:
            self.warning = str(ex)

    def draw(self, c, a, history, rect, text, x, y, w, h, u):
        mint = (0.24, 0.99, 0.8, 1)
        ink = (0.036, 0.035, 0.079, 1)
        amber = (1, 0.73, 0.18, 1)
        if c.pbr and self.current(a) and c.inspect_compare == "WIPE":
            xx = x + c.wipe * w
            rect(xx - u * 0.6, y, 1.2 * u, h, mint)
            for l, label in [(x + 6 * u, "A"), (x + w - 29 * u, "B")]:
                rect(l, y + h - 30 * u, 23 * u, 23 * u, ink)
                text(label, l + 11 * u, y + h - 23 * u, 12, mint, 0.5)
        if c.pbr and self.current(a) and c.inspect_compare == "DIFF":
            rect(x + 8 * u, y + h - 32 * u, 125 * u, 24 * u, ink)
            text("CHANGE   ×4", x + 18 * u, y + h - 25 * u, 12, amber)
        if c.show_history and history:
            left = x + 9 * u
            top = y + h - 48 * u
            rect(left, top, 144 * u, 40 * u, ink)
            for i, s in enumerate(history):
                rect(
                    left + (10 + i * 2.05) * u,
                    top + 5 * u,
                    1.65 * u,
                    min(16, s * 0.36) * u,
                    mint if s < 1000 / 24 else amber,
                )
            text(f"CPU  {history[-1]:.1f} ms", left + 10 * u, top + 24 * u, 11, mint)
        if self.record:
            rect(x + w - 102 * u, y + h - 42 * u, 95 * u, 30 * u, ink)
            text(f"REC   {len(self.records) / 24:.1f}s", x + w - 94 * u, y + h - 32 * u, 11, amber)
        if c.fit_marks and a.row() is not None:
            cx, cy, r = a.row()[:3]
            for dx, dy in [(0, 0), (-3.15, 0), (3.15, 0), (0, 6.2), (0, -9.3)]:
                px = x + (cx + dx * r) * w / 450
                py = y + (cy + dy * r) * h / 800
                if x + 6 * u < px < x + w - 6 * u and y + 6 * u < py < y + h - 6 * u:
                    rect(px - 5 * u, py - u * 0.7, 10 * u, 1.4 * u, mint)
                    rect(px - u * 0.7, py - 5 * u, 1.4 * u, 10 * u, mint)


class Operate(bpy.types.Operator):
    bl_idname = "bel.inspect"
    bl_label = "Studio tools"
    op: bpy.props.StringProperty()

    def execute(self, ctx):
        from .live import studio as st

        if not st.visible:
            return {"CANCELLED"}
        a = st.actor
        c = ctx.scene.bel
        b = st.bench
        try:
            if self.op == "A":
                if a.stream or not c.pbr:
                    raise ValueError("Use Live materials and a recorded actor.")
                a.playing = False
                b.request = True
                c.inspect_compare = "WIPE"
            elif self.op == "RETURN":
                if b.frame is not None and not a.stream:
                    a.playing = False
                    a.seek(b.frame)
            elif self.op == "CLEAR":
                b.request = False
                b.ref = None
                b.frame = None
                b.warning = ""
            elif self.op == "RECORD":
                if not a.count:
                    raise ValueError("Choose a clip or start the camera first.")
                b.watch(a)
                if not b.record:
                    b.records = []
                    b.begin = None
                    b.record = True
                    b.watch(a)
                    if not a.stream:
                        a.playing = True
                        a.seek(a.cursor)
                else:
                    b.record = False
            elif self.op == "REPLAY":
                b.replay(a)
            elif self.op == "DISCARD":
                b.records = []
                b.record = False
                if a.standalone:
                    a.select(c.clip)
            st.invalidate()
            return {"FINISHED"}
        except (RuntimeError, ValueError) as ex:
            self.report({"WARNING"}, str(ex))
            return {"CANCELLED"}


def panel(box, st, c):
    a = st.actor
    b = st.bench
    row = box.row(align=True)
    row.prop(c, "fit_marks", toggle=True)
    row.prop(c, "show_history", toggle=True)
    if not a.stream and c.pbr:
        row = box.row(align=True)
        row.operator("bel.inspect", text="Replace A" if b.ref else "Freeze A", icon="FREEZE").op = "A"
        if b.ref:
            row.operator("bel.inspect", text="Frame " + str(b.frame)).op = "RETURN"
            row.operator("bel.inspect", text="", icon="X").op = "CLEAR"
            box.row(align=True).prop(c, "inspect_compare", expand=True)
            if c.inspect_compare == "WIPE":
                box.prop(c, "wipe", slider=True)
            if not b.current(a):
                box.label(text="Return to frame " + str(b.frame) + " to compare")
        if b.warning:
            box.label(text=b.warning, icon="ERROR")
    box.label(text="Tracking take  /  up to 10 s")
    box.label(text="RAM only · no camera images")
    row = box.row(align=True)
    row.operator(
        "bel.inspect", text="Stop" if b.record else "Record", icon="PAUSE" if b.record else "REC"
    ).op = "RECORD"
    if b.records:
        row.operator("bel.inspect", text=f"Play {len(b.records) / FPS:.1f}s").op = "REPLAY"
        row.operator("bel.inspect", text="", icon="X").op = "DISCARD"
