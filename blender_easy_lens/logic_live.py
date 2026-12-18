# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge the node editor, the portrait player and the renderer without modifying scene objects."""

import time
from collections import defaultdict, deque
import bpy
from . import body
from .logic_core import Engine, FPS
from .logic_nodes import IDS, LABELS, compile_graph, is_tree, visible_graph


def signals(actor, k):
    row = actor.track[k] if k < len(actor.track) else None
    hands = actor.fingers[k] if k < len(actor.fingers) else []
    people = actor.bodies[k] if k < len(actor.bodies) else []
    d = dict(
        FACE=int(row is not None), HAND=int(bool(hands)), PERSON=int(bool(people)), DUO=int(len(people) >= 2)
    )
    if row is not None:
        d.update(MOUTH=row[12], SMILE=row[13], BROWS=row[14], TURN=abs(row[5]))
    d["PAIR"] = int(len(hands) == 2)
    d["GRAB"] = int(len(hands) == 2 and all(h["gesture"] == "Pinch" for h in hands))
    for hand in hands:
        d[hand["gesture"].upper()] = 1
    for cue in ("HIGH", "WIDE"):
        d[cue] = int(any(body.cue(p, cue, 0.49) for p in people))
    return d


class Player:
    def __init__(self):
        self.engine = self.spec = self.source = None
        self.index = {}
        self.error = ""
        self.guard = ""
        self.names = []
        self.ids = {}
        self.taps = defaultdict(list)
        self.origin = time.monotonic()
        self.last = 0
        self.history = deque(maxlen=60)

    def receive(self, ctx, studio, x, y):
        if not ctx.scene.bel.logic:
            return False
        try:
            self.sync(ctx, studio)
            e = self.engine
            if not e or not any(e.nodes[i]["src"] == "TAP" for i in e.roots):
                return False
            if not studio.actor.stream and studio.actor.count:
                if len(self.taps[e.frame]) >= 64:
                    raise ValueError("Too many taps on one frame. Reset the graph.")
                self.taps[e.frame].append((x, y))
            e.tap(x, y)
        except ValueError as ex:
            self.fail(ex)
        studio.invalidate()
        return True

    def fail(self, ex):
        self.error = str(ex)
        self.engine = None

    def sync(self, ctx, studio):
        cfg = ctx.scene.bel
        a = studio.actor
        if not cfg.logic:
            if self.source:
                self.__init__()
            return
        clip = bool(a.count and not a.stream)
        from .preview import m

        events = (
            m.events
            if (
                cfg.replay_snap
                and clip
                and not a.imported
                and not a.standalone
                and m.actor_id == a.choice == cfg.clip
                and m.source == "SNAP"
            )
            else None
        )
        source = (
            a.revision,
            clip,
            cfg.graph.as_pointer() if cfg.graph else 0,
            tuple(sorted(events.items())) if events else (),
        )
        if source != self.source:
            self.__init__()
            self.source = source
            if a.stream:
                self.origin = a.clock
        try:
            obs = sorted(
                (
                    o
                    for o in ctx.scene.objects
                    if o.session_uid in studio.objects
                    and o.visible_get()
                    and (cfg.depth or not o.get("bel_occluder"))
                ),
                key=lambda o: o.name,
            )
            ids = {o.session_uid: i for i, o in enumerate(obs)}
            spec = compile_graph(cfg.graph, obs)
            if spec != self.spec or ids != self.index or not self.engine:
                self.index = ids
                self.spec = spec
                self.guard = ""
                try:
                    compile_graph(cfg.graph, obs, True)
                except ValueError as ex:
                    self.guard = str(ex)
                self.engine = Engine(spec)
                if not clip:
                    self.origin = a.clock if a.stream else time.monotonic()
            self.ids = {
                n.as_pointer(): i
                for i, n in enumerate(n for n in cfg.graph.nodes if n.bl_idname != "NodeFrame")
            }
            self.names = [n.label or n.name for n in cfg.graph.nodes if n.bl_idname != "NodeFrame"]
            frame = (
                a.cursor
                if clip
                else int(max(0, (a.clock if a.stream else time.monotonic()) - self.origin) * FPS)
            )
            if frame < self.engine.frame:
                self.engine = Engine(spec)
            e = self.engine
            if not clip and frame - e.frame > 48:
                self.origin += (frame - e.frame - 48) / FPS
                frame = e.frame + 48
            while e.frame < frame:
                k = e.frame + 1
                v = signals(a, k if clip else 0)
                if events:
                    v["MOUTH"] = float(events.get(k) == "MOUTH")
                e.step(v)
                if events and events.get(k) == "TAP":
                    e.tap(0.5, 0.5)
                for x, y in self.taps.get(k, ()):
                    e.tap(x, y)
            self.error = ""
        except ValueError as ex:
            self.fail(ex)
        now = time.monotonic()
        if (now - self.last > 0.095 or not a.playing) and ctx.screen:
            self.last = now
            for area in ctx.screen.areas:
                if area.type == "NODE_EDITOR" and area.spaces.active.tree_type == "BELLogicTree":
                    area.tag_redraw()
                elif area.type == "VIEW_3D":
                    for r in area.regions:
                        if r.type == "UI":
                            r.tag_redraw()

    def effect(self, o):
        if self.engine is None:
            return None
        i = self.index.get(o.session_uid)
        if i not in self.engine.parts:
            return None
        return self.engine.transform(i)

    def hud(self, ctx, rect, text, x, y, w, h, u):
        cfg = ctx.scene.bel
        e = self.engine
        white = (0.98, 0.98, 1, 1)
        mint = (0.25, 1, 0.79, 1)
        ink = (0.036, 0.035, 0.079, 1)
        yellow = (1, 0.84, 0.1, 1)
        if cfg.safe_area:
            for a, b, c, d in [(0.06, 0.14, 0.88, 0.72)] + (
                [n["rect"] for n in e.nodes if n.get("src") == "TAP" and n["rect"] != [0, 0, 1, 1]]
                if e
                else []
            ):
                for X in (x + a * w, x + (a + c) * w):
                    for Y in (y + (1 - b) * h, y + (1 - b - d) * h):
                        rect(X, Y, 11 * u if X == x + a * w else -11 * u, u, mint)
                        rect(X, Y, u, -11 * u if Y == y + (1 - b) * h else 11 * u, mint)
        if not cfg.logic or not cfg.logic_hud:
            return
        if self.error:
            rect(x, y + h - 27 * u, w, 27 * u, ink)
            text(self.error[:43], x + 6 * u, y + h - 18 * u, 12, yellow)
            return
        if not e:
            return
        bar = min(280 * u, w - 20 * u)
        l = x + (w - bar) / 2
        v = y + 36 * u
        rect(l, v, bar, 39 * u, ink)
        text(e.state.upper()[:14], l + 13 * u, v + 14 * u, 14, yellow if e.due else mint)
        text("SCORE  " + str(e.score).zfill(2), l + bar - 13 * u, v + 14 * u, 13, white, 1)
        t = 1
        if e.due:
            i = min(e.due, key=lambda n: e.due[n][0])
            t = (e.due[i][0] - e.frame) / e.nodes[i]["wait"]
        rect(l, v, bar * t, 3 * u, yellow if e.due else mint)


def node(tree, k, x, y, **args):
    n = tree.nodes.new(IDS[k])
    n.location = (x, y)
    n.width = 164
    for a, v in args.items():
        setattr(n, a, v)
    n.select = False
    return n


def chain(tree, *nodes):
    for a, b in zip(nodes, nodes[1:]):
        tree.links.new(a.outputs[0], b.inputs[0])


PRESETS = {
    "EMPTY": "New interaction",
    "TAP": "Tap to pulse",
    "GAME": "Power up",
    "SWITCH": "Tap switch",
    "HANDS": "Palm and fist",
    "DUET": "Two-player relay",
    "SMILE": "Smile to jump",
}


def starter(cfg, kind="TAP", group=None):
    tree = bpy.data.node_groups.new(PRESETS[kind], "BELLogicTree")
    tree.use_fake_user = True
    if kind == "HANDS":
        chain(
            tree,
            node(tree, "ON", 0, 0, event="PALM", hold=2),
            node(tree, "STATE", 205, 0, state="Open"),
            node(tree, "ACT", 410, 0, action="SHOW"),
        )
        chain(
            tree,
            node(tree, "ON", 0, -207, event="FIST", hold=2),
            node(tree, "STATE", 205, -207, state="Closed"),
            node(tree, "ACT", 410, -207, action="HIDE"),
        )
    elif kind == "DUET":
        cue = node(tree, "ON", 0, 0)
        test = node(tree, "IF", 210, 0, test="DUO", value=1)
        chain(
            tree,
            cue,
            test,
            node(tree, "GATE", 420, 0, seconds=0.75),
            node(tree, "SCORE", 630, 0),
            node(tree, "ACT", 840, 0, action="SPIN"),
        )
        no = node(tree, "STATE", 420, -155, state="Find a friend")
        tree.links.new(test.outputs[1], no.inputs[0])
        chain(
            tree, node(tree, "ON", 0, -215, event="DUO"), node(tree, "STATE", 210, -215, state="Team ready")
        )
    elif kind == "SMILE":
        chain(
            tree,
            node(tree, "ON", 0, 0, event="SMILE", threshold=0.58, cooldown=0.45),
            node(tree, "ACT", 210, 0, action="JUMP"),
            node(tree, "ACT", 420, 0, action="PULSE"),
        )
    elif kind != "EMPTY":
        tap = node(tree, "ON", 0, 0, cooldown=0.25)
        if kind == "TAP":
            chain(tree, tap, node(tree, "ACT", 215, 0))
        if kind == "SWITCH":
            gate = node(tree, "IF", 210, 0)
            chain(
                tree,
                tap,
                gate,
                node(tree, "STATE", 420, 0, state="Large"),
                node(tree, "ACT", 630, 0, action="SIZE"),
            )
            reset = node(tree, "STATE", 420, -170, state="Ready")
            tree.links.new(gate.outputs[1], reset.inputs[0])
            chain(tree, reset, node(tree, "ACT", 630, -170, action="RESET"))
        if kind == "GAME":
            mouth = node(tree, "ON", 0, -175, event="MOUTH", threshold=0.33, cooldown=0.35)
            gate = node(tree, "IF", 204, 0)
            score = node(tree, "SCORE", 406, 0)
            boost = node(tree, "STATE", 610, 0, state="Charged")
            fx = {"scope": "GROUP", "group": group} if group else {}
            action = node(tree, "ACT", 816, 0, action="SHOW" if group else "SIZE", value=1.32, **fx)
            timer = node(tree, "TIMER", 406, -195, seconds=1.5)
            ready = node(tree, "STATE", 610, -195, state="Ready")
            restore = node(tree, "ACT", 816, -195, action="HIDE" if group else "RESET", **fx)
            chain(tree, tap, gate, score, boost, action)
            chain(tree, mouth, gate)
            chain(tree, gate, timer, ready, restore)
            if group:
                chain(tree, node(tree, "ON", 610, -320, event="START"), restore)
    for n in tree.nodes:
        if n.opcode == "ON":
            n.name = n.event.title()
        elif n.opcode == "ACT":
            n.name = n.action.title()
        elif n.opcode == "STATE":
            n.name = "Set " + n.state
    cfg.graph = tree
    cfg.logic = True
    cfg.logic_tools = True
    return tree


def edit(ctx):
    win = ctx.window
    tree = ctx.scene.bel.graph
    if not is_tree(tree):
        raise ValueError("Choose a graph or create one first.")
    area = next(
        (
            v
            for v in win.screen.areas
            if v.type == "NODE_EDITOR" and v.spaces.active.tree_type == "BELLogicTree"
        ),
        None,
    )
    if not area:
        source = max(
            (v for v in win.screen.areas if v.type == "VIEW_3D"), key=lambda v: v.width, default=None
        )
        if not source:
            raise ValueError("Open the editor from a 3D Viewport.")
        before = {v.as_pointer() for v in win.screen.areas}
        with ctx.temp_override(window=win, area=source):
            if "FINISHED" not in bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.56):
                raise ValueError("Enlarge the viewport.")
        other = next(v for v in win.screen.areas if v.as_pointer() not in before)
        area = min((source, other), key=lambda a: a.y)
        area.type = "NODE_EDITOR"
        area.ui_type = "BELLogicTree"
    sp = area.spaces.active
    sp.pin = False
    sp.tree_type = "BELLogicTree"
    sp.show_region_ui = False
    sp.show_region_toolbar = False
    sp.show_region_header = True
    ptr = area.as_pointer()

    def fit():
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if (
                    a.as_pointer() != ptr
                    or a.type != "NODE_EDITOR"
                    or a.spaces.active.tree_type != "BELLogicTree"
                ):
                    continue
                with bpy.context.temp_override(
                    window=w, area=a, region=next(r for r in a.regions if r.type == "WINDOW")
                ):
                    if bpy.ops.node.view_all.poll():
                        bpy.ops.node.view_all()
                a.tag_redraw()

    bpy.app.timers.register(fit, first_interval=0.28)
    return area


class Control(bpy.types.Operator):
    bl_idname = "bel.logic"
    bl_label = "Easy Lens logic"
    bl_options = {"REGISTER"}
    op: bpy.props.StringProperty()

    def execute(self, ctx):
        from .live import studio

        cfg = ctx.scene.bel
        a = studio.actor
        try:
            if self.op in PRESETS or self.op == "EDIT":
                if self.op != "EDIT":
                    starter(cfg, self.op)
                edit(ctx)
            elif self.op == "CHECK":
                group = ctx.scene.objects if studio.on else ctx.selected_objects
                obs = sorted(
                    (
                        o
                        for o in group
                        if o.type == "MESH"
                        and o.visible_get()
                        and (not studio.on or o.session_uid in studio.objects)
                    ),
                    key=lambda o: o.name,
                )
                g = compile_graph(cfg.graph, obs, True)
                self.report({"INFO"}, str(len(g["nodes"])) + " logic nodes ready for recipe export")
            elif studio.visible:
                if self.op == "RESET":
                    studio.flow = Player()
                    if not a.stream and a.count:
                        a.seek(0)
                elif self.op == "STEP" and a.count and not a.stream:
                    a.playing = False
                    a.seek((a.cursor + 1) % a.count)
                elif self.op == "TAP_TEST":
                    if not studio.flow.receive(ctx, studio, 0.5, 0.5):
                        raise ValueError("Connect a Tap trigger.")
                elif self.op == "PLAY" and not a.stream:
                    a.toggle()
                studio.invalidate()
            return {"FINISHED"}
        except (ValueError, RuntimeError) as ex:
            self.report({"WARNING"}, str(ex))
            return {"CANCELLED"}


class Templates(bpy.types.Menu):
    bl_idname = "BEL_MT_presets"
    bl_label = "New logic graph"

    def draw(self, ctx):
        for k, t in PRESETS.items():
            self.layout.operator("bel.logic", text=t).op = k


class Add(bpy.types.Menu):
    bl_idname = "BEL_MT_events"
    bl_label = "Easy Lens"

    def draw(self, ctx):
        self.layout.operator_context = "INVOKE_REGION_WIN"
        for k, title in LABELS.items():
            op = self.layout.operator("node.add_node", text=title)
            op.type = IDS[k]
            op.use_transform = True


def add(self, ctx):
    if visible_graph(ctx):
        self.layout.menu_contents(Add.bl_idname)


def header(self, ctx):
    if not visible_graph(ctx):
        return
    c = ctx.scene.bel
    row = self.layout.row(align=True)
    row.menu(Add.bl_idname, text="", icon="ADD")
    row.prop(c, "logic", text="Run", toggle=True)
    row.operator("bel.logic", text="Reset", icon="FILE_REFRESH").op = "RESET"
    row.operator("bel.logic", text="Test tap").op = "TAP_TEST"
    row.operator("bel.logic", text="", icon="FRAME_NEXT").op = "STEP"


def panel(panel, c, studio):
    panel.prop(c, "logic_tools", icon="TRIA_DOWN" if c.logic_tools else "TRIA_RIGHT", emboss=False)
    if not c.logic_tools:
        return
    box = panel.column(align=True)
    row = box.row(align=True)
    row.prop(c, "graph", text="")
    row.menu(Templates.bl_idname, text="", icon="ADD")
    if c.graph:
        row = box.row(align=True)
        row.prop(c, "logic", text="Run", toggle=True)
        row.operator("bel.logic", text="Edit graph", icon="NODETREE").op = "EDIT"
        row.operator("bel.logic", text="", icon="CHECKMARK").op = "CHECK"
    if not c.graph or not c.logic:
        box.label(text="Create a new graph")
        row = box.row(align=True)
        for k, t in [("TAP", "Pulse"), ("SWITCH", "Switch"), ("GAME", "Power up")]:
            row.operator("bel.logic", text=t).op = k
        return
    box.prop(c.graph, "initial", text="Start in")
    box.prop(c, "snap_hud")
    if c.snap_hud:
        box.prop(c, "snap_hint")
    if not studio.visible:
        return
    row = box.row(align=True)
    for k, t in [("TAP_TEST", "Test tap"), ("RESET", "Reset"), ("STEP", "Step")]:
        row.operator("bel.logic", text=t).op = k
    row = box.row(align=True)
    row.prop(c, "logic_hud", toggle=True)
    row.prop(c, "logic_trace", toggle=True)
    p = studio.flow
    e = p.engine
    if p.error:
        box.label(text=p.error, icon="ERROR")
    if not e:
        return
    if p.guard:
        box.label(text=p.guard, icon="INFO")
    if c.logic_trace:
        box.label(text=f"{e.state}   /   {e.score} pts   /   F {e.frame:03}", icon="PLAY")
        for i, (due, repeats) in sorted(e.due.items())[:2]:
            box.label(text=f"{p.names[i]}   {(due - e.frame) / 24:.2f} s   × {repeats}", icon="TIME")
        for f, i, event in list(e.trace)[-5:][::-1]:
            box.label(text=f"{f:03}    {p.names[i][:13]}   •   {event}")


def tools(panel, c, studio):
    panel.prop(c, "diagnostics", icon="TRIA_DOWN" if c.diagnostics else "TRIA_RIGHT", emboss=False)
    if not c.diagnostics:
        return
    box = panel.column(align=True)
    box.prop(c, "safe_area")
    a = studio.actor
    s = signals(a, a.cursor) if a.count else {}
    for key, title in [("MOUTH", "Mouth"), ("SMILE", "Smile"), ("BROWS", "Brows"), ("TURN", "Turn")]:
        v = s.get(key, 0)
        box.progress(factor=min(1.0, max(0.0, v)), text=f"{title}   {v:.2f}")
    h = studio.flow.history
    if h:
        box.label(text=f"CPU refresh   {sum(h) / len(h):.1f} ms   /   max {max(h):.1f}")
    from . import studio_tools

    studio_tools.panel(box, studio, c)


classes = (Control, Templates, Add)


def register():
    bpy.types.NODE_MT_add.append(add)
    bpy.types.NODE_HT_header.append(header)


def unregister():
    bpy.types.NODE_HT_header.remove(header)
    bpy.types.NODE_MT_add.remove(add)
