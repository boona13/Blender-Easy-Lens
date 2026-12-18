# SPDX-License-Identifier: GPL-3.0-or-later
"""Editable flow trees stored in the .blend. A single compiler serves Live and recipe export."""

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from .logic_core import ticks, validate


def dirty(self=None, ctx=None):
    from .live import studio

    if studio.on:
        studio.invalidate()


def opt(items):
    return [(k, title, "") for k, title in items]


SIGNALS = opt(
    [
        ("MOUTH", "Mouth open"),
        ("SMILE", "Smile"),
        ("BROWS", "Eyebrows"),
        ("TURN", "Head turn"),
        ("FACE", "Face found"),
        ("PALM", "Open palm"),
        ("FIST", "Fist"),
        ("PINCH", "Pinch"),
        ("POINT", "Point"),
        ("HAND", "Hand found"),
        ("PERSON", "Person found"),
        ("DUO", "Two people"),
        ("HIGH", "Hands up"),
        ("WIDE", "Arms out"),
        ("PAIR", "Two hands"),
        ("GRAB", "Double pinch"),
    ]
)
LABELS = {
    "ON": "Trigger",
    "IF": "Condition",
    "STATE": "Set state",
    "SCORE": "Score",
    "TIMER": "Timer",
    "GATE": "Cooldown",
    "ACT": "Action",
}
COLORS = {
    "ON": (0.015, 0.36, 0.29),
    "IF": (0.53, 0.24, 0.035),
    "STATE": (0.32, 0.12, 0.53),
    "SCORE": (0.56, 0.085, 0.23),
    "TIMER": (0.055, 0.24, 0.57),
    "GATE": (0.11, 0.24, 0.42),
    "ACT": (0.08, 0.36, 0.16),
}
IDS = {k: "BELLogic" + k for k in LABELS}


def is_tree(tree):
    return bool(tree and tree.bl_idname == "BELLogicTree")


def visible_graph(ctx):
    return ctx.space_data and getattr(ctx.space_data, "tree_type", "") == "BELLogicTree"


class LogicTree(bpy.types.NodeTree):
    bl_idname = "BELLogicTree"
    bl_label = "Easy Lens Logic"
    bl_icon = "NODETREE"
    initial: StringProperty(name="Initial state", default="Ready", maxlen=24, update=dirty)

    def update(self):
        dirty()

    @classmethod
    def get_from_context(cls, ctx):
        cfg = getattr(ctx.scene, "bel", None) if ctx.scene else None
        return (getattr(cfg, "graph", None), ctx.scene, ctx.scene)


class Flow(bpy.types.NodeSocket):
    bl_idname = "BELFlow"
    bl_label = "Event"

    def draw(self, ctx, layout, node, text):
        layout.label(text=text)

    def draw_color(self, ctx, node):
        return (0.30, 0.97, 0.83, 1.0)

    @classmethod
    def draw_color_simple(cls):
        return (0.30, 0.97, 0.83, 1.0)


class Base:
    bl_width_default = 176

    @classmethod
    def poll(cls, tree):
        return is_tree(tree)

    def init(self, ctx):
        self.use_custom_color = True
        self.color = COLORS[self.opcode]
        if self.opcode != "ON":
            self.inputs.new("BELFlow", "In" if self.opcode != "TIMER" else "Start").link_limit = 64
        if self.opcode == "TIMER":
            self.inputs.new("BELFlow", "Cancel").link_limit = 64
        if self.opcode == "IF":
            self.outputs.new("BELFlow", "Yes").link_limit = 64
            self.outputs.new("BELFlow", "No").link_limit = 64
        else:
            self.outputs.new(
                "BELFlow", {"ON": "Fire", "TIMER": "Elapsed", "GATE": "Pass"}.get(self.opcode, "Next")
            ).link_limit = 64

    def draw_label(self):
        from .live import studio

        player = studio.flow
        label = LABELS[self.opcode]
        e = player.engine
        if not studio.on or e is None or player.source[2] != self.id_data.as_pointer():
            return label
        i = player.ids.get(self.as_pointer())
        if i is None:
            return label
        if i in e.due:
            return label + "  •  %.2f s" % ((e.due[i][0] - e.frame) / 24)
        if self.opcode == "SCORE":
            return label + "  •  " + str(e.score)
        if self.opcode == "STATE" and self.state.strip() == e.state:
            return "●  " + label
        if e.frame - e.hits.get(i, -1000) <= 10:
            event = next((t for _, k, t in reversed(e.trace) if k == i), "")
            return "▶  " + label + ("  " + event if self.opcode == "IF" else "")
        return label


class Trigger(Base, bpy.types.Node):
    opcode = "ON"
    bl_idname = IDS[opcode]
    bl_label = "Trigger"
    bl_icon = "PLAY"
    event: EnumProperty(
        name="Trigger",
        items=opt([("TAP", "Tap"), ("START", "On start"), ("EVERY", "Interval")]) + SIGNALS,
        update=dirty,
    )
    edge: EnumProperty(
        name="Edge",
        items=opt([("RISE", "On entry"), ("FALL", "On exit"), ("BOTH", "Both edges")]),
        update=dirty,
    )
    threshold: FloatProperty(name="Threshold", min=0.01, max=1, default=0.16, update=dirty)
    hold: IntProperty(name="Hold frames", min=1, max=120, default=1, update=dirty)
    cooldown: FloatProperty(name="Debounce", min=0, max=60, default=0.2, subtype="TIME", update=dirty)
    period: FloatProperty(name="Seconds", min=0.042, max=120, default=1, update=dirty)
    zone: EnumProperty(
        name="Area",
        items=opt(
            [
                ("FULL", "Full screen"),
                ("LEFT", "Left half"),
                ("RIGHT", "Right half"),
                ("TOP", "Top half"),
                ("BOTTOM", "Bottom half"),
                ("BOX", "Custom rectangle"),
            ]
        ),
        update=dirty,
    )
    rect: FloatVectorProperty(
        name="Rectangle", size=4, default=(0.1, 0.1, 0.8, 0.8), min=0, max=1, update=dirty
    )

    def draw_buttons(self, ctx, layout):
        col = layout.column(align=True)
        col.prop(self, "event", text="")
        if self.event == "TAP":
            col.prop(self, "zone", text="")
            if self.zone == "BOX":
                for i, name in enumerate(("Left", "Top", "Width", "Height")):
                    col.prop(self, "rect", index=i, text=name)
        elif self.event == "EVERY":
            col.prop(self, "period")
        elif self.event != "START":
            if self.event in ("MOUTH", "BROWS", "SMILE", "TURN"):
                col.prop(self, "threshold")
            col.prop(self, "edge", text="")
            col.prop(self, "hold")
        if self.event not in ("START", "EVERY"):
            col.prop(self, "cooldown")


class Condition(Base, bpy.types.Node):
    opcode = "IF"
    bl_idname = IDS[opcode]
    bl_label = "Condition"
    bl_icon = "DECORATE_DRIVER"
    test: EnumProperty(
        name="Check",
        items=opt(
            [("STATE", "State"), ("SCORE", "Score"), ("AGE", "Seconds in state"), ("TIME", "Elapsed time")]
        )
        + SIGNALS,
        update=dirty,
    )
    compare: EnumProperty(
        name="Compare",
        items=opt(
            [
                ("GE", "At least"),
                ("GT", "Above"),
                ("EQ", "Equals"),
                ("NE", "Not equal"),
                ("LT", "Below"),
                ("LE", "At most"),
            ]
        ),
        update=dirty,
    )
    negate: BoolProperty(name="Is not", update=dirty)
    state: StringProperty(name="State", default="Ready", maxlen=24, update=dirty)
    value: FloatProperty(name="Value", default=1, min=-999999, max=999999, update=dirty)

    def draw_buttons(self, ctx, layout):
        col = layout.column(align=True)
        col.prop(self, "test", text="")
        if self.test == "STATE":
            col.prop(self, "state", text="")
            col.prop(self, "negate")
        else:
            col.prop(self, "compare", text="")
            col.prop(self, "value", text="")


class State(Base, bpy.types.Node):
    opcode = "STATE"
    bl_idname = IDS[opcode]
    bl_label = "Set state"
    bl_icon = "BOOKMARKS"
    state: StringProperty(name="State", default="Active", maxlen=24, update=dirty)

    def draw_buttons(self, ctx, layout):
        layout.prop(self, "state", text="")


class Score(Base, bpy.types.Node):
    opcode = "SCORE"
    bl_idname = IDS[opcode]
    bl_label = "Score"
    bl_icon = "PLUS"
    method: EnumProperty(name="Mode", items=opt([("ADD", "Add points"), ("SET", "Set score")]), update=dirty)
    amount: IntProperty(name="Points", default=1, min=-99999, max=99999, update=dirty)

    def draw_buttons(self, ctx, layout):
        col = layout.column(align=True)
        col.prop(self, "method", text="")
        col.prop(self, "amount", text="")


class Timer(Base, bpy.types.Node):
    opcode = "TIMER"
    bl_idname = IDS[opcode]
    bl_label = "Timer"
    bl_icon = "TIME"
    seconds: FloatProperty(name="Seconds", min=0.042, max=120, default=1.5, update=dirty)
    count: IntProperty(name="Fires", default=1, min=1, max=128, update=dirty)
    restart: BoolProperty(name="Restart on input", default=True, update=dirty)

    def draw_buttons(self, ctx, layout):
        col = layout.column(align=True)
        col.prop(self, "seconds")
        col.prop(self, "count")
        col.prop(self, "restart")


class Gate(Base, bpy.types.Node):
    opcode = "GATE"
    bl_idname = IDS[opcode]
    bl_label = "Cooldown"
    bl_icon = "PAUSE"
    seconds: FloatProperty(name="Seconds", min=0.042, max=120, default=0.5, update=dirty)

    def draw_buttons(self, ctx, layout):
        layout.prop(self, "seconds")


def action_changed(self, ctx):
    if self.action == "SPIN":
        self.value = 1
    elif self.action == "JUMP":
        self.value = 4.0
    elif self.action in ("SIZE", "PULSE"):
        self.value = 1.32
    dirty()


class Action(Base, bpy.types.Node):
    opcode = "ACT"
    bl_idname = IDS[opcode]
    bl_label = "Action"
    bl_icon = "MODIFIER"
    action: EnumProperty(
        name="Action",
        items=opt(
            [
                ("PULSE", "Pulse"),
                ("SPIN", "Spin"),
                ("JUMP", "Jump"),
                ("SIZE", "Set scale"),
                ("SHIFT", "Set offset"),
                ("SHOW", "Show"),
                ("HIDE", "Hide"),
                ("TOGGLE", "Toggle"),
                ("LOOK", "Next look"),
                ("RESET", "Reset part"),
            ]
        ),
        update=action_changed,
    )
    scope: EnumProperty(
        name="Target",
        items=opt([("ALL", "Whole rig"), ("ONE", "Mesh"), ("GROUP", "Collection")]),
        update=dirty,
    )
    target: PointerProperty(
        name="Object", type=bpy.types.Object, poll=lambda self, obj: obj.type == "MESH", update=dirty
    )
    group: PointerProperty(name="Collection", type=bpy.types.Collection, update=dirty)
    seconds: FloatProperty(name="Seconds", default=0.58, min=0.042, max=30, update=dirty)
    value: FloatProperty(name="Value", default=1.32, min=-100, max=100, update=dirty)
    xyz: FloatVectorProperty(name="Offset", size=3, min=-500, max=500, update=dirty)

    def draw_buttons(self, ctx, layout):
        col = layout.column(align=True)
        col.prop(self, "action", text="")
        col.prop(self, "scope", text="")
        if self.scope == "ONE":
            col.prop(self, "target", text="")
        elif self.scope == "GROUP":
            col.prop(self, "group", text="")
        if self.action in ("PULSE", "SPIN", "JUMP"):
            col.prop(self, "seconds")
        if self.action in ("PULSE", "SPIN", "JUMP", "SIZE"):
            col.prop(self, "value", text={"SPIN": "Turns", "JUMP": "Height (cm)"}.get(self.action, "Scale"))
        if self.action == "SHIFT":
            col.prop(self, "xyz", text="cm")


def rectangle(node):
    if node.zone == "BOX":
        x, y, w, h = node.rect
        if w <= 0 or h <= 0 or x >= 1 or y >= 1:
            raise ValueError("Tap rectangle is empty.")
        return [x, y, min(w, 1 - x), min(h, 1 - y)]
    return {
        "FULL": [0, 0, 1, 1],
        "LEFT": [0, 0, 0.5, 1],
        "RIGHT": [0.5, 0, 0.5, 1],
        "TOP": [0, 0, 1, 0.5],
        "BOTTOM": [0, 0.5, 1, 0.5],
    }[node.zone]


def clean(s):
    if not s.strip():
        raise ValueError("State must have a name.")
    return s.strip()


def compile_graph(tree, parts, export=False):
    if not is_tree(tree):
        raise ValueError("Choose an Easy Lens graph.")
    nodes = [n for n in tree.nodes if n.bl_idname != "NodeFrame"]
    loc = {n: i for i, n in enumerate(nodes)}
    spec = dict(version=1, initial=clean(tree.initial), nodes=[])
    for idx, n in enumerate(nodes):
        try:
            _compile_one(n, parts, export, spec)
        except ValueError as ex:
            raise ValueError("Check node " + str(idx + 1) + " (" + n.name + "). " + str(ex)) from None
    if len(tree.links) > 512:
        raise ValueError("Keep graphs below 513 connections.")
    for link in tree.links:
        if not link.is_valid or link.is_muted:
            raise ValueError("Remove invalid or muted links.")
        a, b = link.from_node, link.to_node
        spec["nodes"][loc[a]]["out"][list(a.outputs).index(link.from_socket)].append(
            [loc[b], list(b.inputs).index(link.to_socket)]
        )
    validate(spec)
    return spec


def _compile_one(n, parts, export, spec):
    op = getattr(n, "opcode", "")
    if op not in LABELS or n.mute:
        raise ValueError("Remove muted or unsupported nodes.")
    row = {"type": op, "out": [[] for _ in n.outputs]}
    if op == "ON":
        row.update(
            src=n.event,
            edge=n.edge,
            period=max(1, ticks(n.period)),
            hold=n.hold,
            cool=ticks(n.cooldown) if n.event not in ("EVERY", "START") else 0,
            limit=round(n.threshold, 6),
            rect=rectangle(n) if n.event == "TAP" else [0, 0, 1, 1],
        )
        if export:
            if n.event not in ("TAP", "START", "EVERY", "MOUTH", "BROWS", "SMILE", "PALM"):
                raise ValueError(n.event + " trigger is Live only.")
            if n.event == "TAP" and n.zone != "FULL":
                raise ValueError("Tap rectangles are Live only. Choose Full screen.")
            if n.event not in ("TAP", "START", "EVERY") and (n.edge != "RISE" or n.hold != 1):
                raise ValueError("Use On entry and one hold frame for a Snap trigger.")
    elif op == "IF":
        row.update(
            test=n.test,
            op=("NE" if n.negate else "EQ") if n.test == "STATE" else n.compare,
            value=clean(n.state) if n.test == "STATE" else round(n.value, 6),
        )
        if export and n.test not in ("STATE", "SCORE", "TIME", "AGE"):
            raise ValueError("Continuous tracking conditions are Live only.")
    elif op == "STATE":
        row["name"] = clean(n.state)
    elif op == "SCORE":
        row.update(amount=n.amount, add=n.method == "ADD")
    elif op in ("TIMER", "GATE"):
        row["wait"] = max(1, ticks(n.seconds))
        if op == "TIMER":
            row.update(restart=n.restart, count=n.count)
    elif op == "ACT":
        if n.scope == "ONE" and not n.target:
            raise ValueError("Choose a mesh on " + n.name)
        if n.scope == "GROUP" and not n.group:
            raise ValueError("Choose a collection on " + n.name)
        targets = [
            i
            for i, o in enumerate(parts)
            if not o.get("bel_occluder")
            and (
                n.scope == "ALL"
                or (n.scope == "ONE" and o == n.target)
                or (n.scope == "GROUP" and o.name in n.group.all_objects)
            )
        ]
        if n.action == "LOOK":
            if export:
                raise ValueError("Next look is Live only.")
            from . import looks

            targets = [k for k in targets if looks.active(parts[k])]
            if not targets:
                raise ValueError("Add ComfyUI looks on a pinned target.")
        if not targets:
            raise ValueError("No pinned targets for " + n.name)
        if n.action in ("SIZE", "PULSE") and n.value <= 0:
            raise ValueError("Scale must be positive.")
        if n.action == "SPIN" and abs(n.value - round(n.value)) > 0.00001:
            raise ValueError("Spin needs whole turns.")
        row.update(
            action=n.action,
            targets=targets,
            wait=max(1, ticks(n.seconds)),
            value=round(n.value, 6),
            xyz=list(n.xyz),
        )
    spec["nodes"].append(row)


classes = (LogicTree, Flow, Trigger, Condition, Action, State, Timer, Gate, Score)
