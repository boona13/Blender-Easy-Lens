# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent live mesh anchors. Transform the preview, never the source object."""

import bpy
from mathutils import Matrix, Vector, Euler
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty, BoolProperty
from . import hands, body

FACE = ["Left eye", "Right eye", "Nose tip", "Left ear area", "Right ear area", "Nose bridge", "Chin"]


def update(self, ctx):
    from .live import studio

    if studio.on:
        studio.invalidate()


class Part(bpy.types.PropertyGroup):
    deform: FloatProperty(name="Expression mix", min=0, max=1, default=1, update=update)
    lift: FloatProperty(name="Lift (cm)", min=-10, max=10, default=0.18, update=update)
    depth_only: BoolProperty(name="Depth only", update=update)
    target: EnumProperty(
        name="Follow",
        items=[
            ("RIG", "Rig", "Follow the main rig"),
            ("HAND", "Hand", "Follow a hand landmark"),
            ("FACE", "Face", "Follow a face landmark"),
            ("BODY", "Body", "Follow one or both body tracks"),
            ("PAIR", "Between hands", "Rotate and scale with the span between palms"),
        ],
        update=update,
    )
    person: EnumProperty(name="Person", items=body.PEOPLE, default="A", update=update)
    owner: EnumProperty(
        name="Person", items=[("AUTO", "Auto", "Use the first track")] + body.PEOPLE, update=update
    )
    body_point: EnumProperty(name="Anchor", items=body.JOINTS, update=update)
    body_follow: EnumProperty(name="Rotation", items=body.DIRECTIONS, update=update)
    body_when: EnumProperty(name="Show", items=body.CUES, update=update)
    face: EnumProperty(
        name="Landmark",
        items=[(str(i), n, "Left and right are image sides at rest") for i, n in enumerate(FACE)],
        update=update,
    )
    which_hand: EnumProperty(
        name="Hand",
        items=[
            ("AUTO", "Auto", "First continuous track"),
            ("Left", "Left", "Tracker left"),
            ("Right", "Right", "Tracker right"),
        ],
        update=update,
    )
    joint: EnumProperty(
        name="Joint",
        items=[("PALM", "Palm center", "Follow the palm")]
        + [(str(i), n, n) for i, n in enumerate(hands.JOINTS)],
        update=update,
    )
    orient: EnumProperty(
        name="Follow",
        items=[
            ("UP", "Palm roll", "In-plane rotation"),
            ("TILT", "Palm tilt", "Use the palm plane"),
            ("BONE", "Finger", "Point along the finger"),
            ("SCREEN", "Screen", "Upright"),
        ],
        update=update,
    )
    width: FloatProperty(name="Size (cm)", min=0.05, max=260, default=3, update=update)
    shift: FloatVectorProperty(name="Offset (cm)", default=(0, 0, 2), min=-50, max=50, update=update)
    angles: FloatVectorProperty(name="Rotation", subtype="EULER", size=3, update=update)
    more: BoolProperty(name="Placement", default=False)


def assigned(o):
    return o.type == "MESH" and (
        bool(o.get("bel_surface"))
        or (o.is_property_set("bel_part") and o.bel_part.target != "RIG" and not o.get("bel_occluder"))
    )


def any_assigned(ctx, state):
    group = (
        (o for o in ctx.scene.objects if o.session_uid in state.objects) if state.on else ctx.selected_objects
    )
    return any(assigned(o) and o.visible_get() for o in group)


def face_pose(row, index, focal):
    if row is None or len(row) < 36:
        return None
    x, y, z = row[15 + 3 * index : 18 + 3 * index]
    depth = max(3, (focal - z) / max(1, row[2]))
    rot = Matrix((row[3:6], row[6:9], row[9:12])).to_quaternion()
    return (
        Matrix.Translation(((x - 225) * depth / focal, (y - 400) * depth / focal, -depth))
        @ rot.to_matrix().to_4x4()
    )


def transforms(actor, src, part, focal, C, config):
    if part.target == "PAIR":
        targets = [hands.span(actor.hands(), focal)]
    elif part.target == "BODY":
        targets = [
            body.pose(p, part, focal, config.body_min) for p in body.selected(actor.people(), part.person)
        ]
    elif part.target == "HAND":
        choices = (
            [actor.hands()]
            if part.owner == "AUTO"
            else [
                [h for h in actor.hands() if h.get("owner") == p["slot"]]
                for p in body.selected(actor.people(), part.owner)
            ]
        )
        targets = [hands.pose(hands.choose(group, part.which_hand), part, focal) for group in choices]
    else:
        rows = (
            [actor.row()]
            if part.owner == "AUTO"
            else [p.get("face") for p in body.selected(actor.people(), part.owner)]
        )
        targets = [face_pose(row, int(part.face), focal) for row in rows]
    if not targets:
        return []
    # Keep the mesh's aspect ratio and authored rotation. The attachment owns position.
    mat = C @ src.matrix_world
    corners = [mat @ Vector(v) for v in src.bound_box]
    lo = Vector(tuple(map(min, zip(*corners))))
    hi = Vector(tuple(map(max, zip(*corners))))
    scale = part.width / max(0.0001, max(hi - lo))
    mat.translation -= (lo + hi) * 0.5
    local = (
        Matrix.Translation(part.shift)
        @ Euler(part.angles[:]).to_matrix().to_4x4()
        @ Matrix.Scale(scale, 4)
        @ mat
    )
    return [t @ local for t in targets if t is not None]


def controls(layout, ctx, state):
    cfg = ctx.scene.bel
    obj = ctx.active_object
    layout.prop(cfg, "part_tools", icon="TRIA_DOWN" if cfg.part_tools else "TRIA_RIGHT", emboss=False)
    if not cfg.part_tools:
        return
    if state.visible and not state.actor.stream:
        layout.operator("bel.face_surface", icon="MESH_DATA")

    if not obj or obj.type != "MESH" or obj.get("bel_occluder") or not obj.select_get():
        layout.label(text="Select a visible mesh part.")
        return
    if state.on and obj.session_uid not in state.objects:
        layout.label(text="Rebind with this part selected.")
        return
    p = obj.bel_part
    box = layout.column(align=True)
    box.label(text=obj.name, icon="MESH_DATA")
    if obj.get("bel_surface"):
        box.prop(p, "person")
        box.prop(p, "deform", slider=True)
        box.prop(p, "lift")
        box.prop(p, "depth_only")
        box.label(text="Keep the 468 vertex order.")
        return
    box.prop(p, "target")
    if p.target == "RIG":
        return
    if p.target == "BODY":
        for key in ("person", "body_point", "body_follow", "body_when"):
            box.prop(p, key)
    elif p.target != "PAIR":
        box.prop(p, "owner")
    if p.target == "HAND":
        for name in ("which_hand", "joint", "orient"):
            box.prop(p, name)
    elif p.target == "FACE":
        box.prop(p, "face")
    box.prop(p, "width")
    box.prop(p, "more", icon="TRIA_DOWN" if p.more else "TRIA_RIGHT", emboss=False)
    if p.more:
        box.prop(p, "shift")
        box.prop(p, "angles")
    box.label(text="Live only · select Rig to detach.")


def register():
    bpy.utils.register_class(Part)
    bpy.types.Object.bel_part = bpy.props.PointerProperty(type=Part)


def unregister():
    del bpy.types.Object.bel_part
    bpy.utils.unregister_class(Part)
