# SPDX-License-Identifier: GPL-3.0-or-later
bl_info = {
    "name": "Blender Easy Lens",
    "author": "Ibrahim Boona",
    "version": (0, 9, 2),
    "blender": (5, 1, 0),
    "category": "Import-Export",
    "location": "3D Viewport > Sidebar > Easy Lens",
    "description": "Build a private Snap Lens from the selected rigid meshes",
}
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ExportHelper
import json, os, shutil, subprocess, tempfile, time
from pathlib import Path
from .actor import assets
from . import lab, exchange, bridge
from .bake import bake
from . import map_bake, surface_nodes, take, responses
from . import logic_nodes, logic_live, studio_tools, looks, validation
from . import preview, live, hands, anchors, body, table

# Build identity and process handles are session-only. No tokens or editor IDs in .blend files.
job = None
last = {}
last_check = {}
message = "Select mesh parts, then build"
metrics = ""


class BELPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    endpoint: StringProperty(name="ComfyUI URL", default="http://127.0.0.1:8188")
    tracker: StringProperty(name="Tracking Python", subtype="FILE_PATH")
    assets: StringProperty(name="Actor library root", subtype="DIR_PATH")
    executable: StringProperty(name="Easy Lens executable", subtype="FILE_PATH")

    def draw(self, context):
        self.layout.prop(self, "endpoint")
        self.layout.prop(self, "executable")
        self.layout.prop(self, "assets")
        self.layout.prop(self, "tracker")


# Preserve legacy enum indices, including the implicit Alley default on library installs.
_ACTORS = [
    ("man-rust-henley-brick-alley", "Brick alley", "Walking, smiling"),
    ("man-patterned-shirt-surprised", "Street", "Expressive performance"),
    ("man-checkered-shirt-white-wall", "Studio", "Head turns, neutral expression"),
    ("man-long-hair-cinema", "Cinema", "Hand near the chin"),
    ("local-palm", "Open palm", "Local only"),
    ("local-sweep", "Palm sweep", "Local only"),
    ("local-count", "Counting", "Local only"),
    ("local-mural", "Mural", "Solo dance"),
    ("local-crossing", "Crossing", "Composited two-person test"),
    ("local-distance", "Distance", "Near to far"),
    ("local-signal", "Red jacket", "Hands up and arms out"),
    ("local-table", "Table", "Textured table, local only"),
    ("local-sample", "Garden", "Offline recorded portrait by Abderrahman Ait Ali · CC BY 3.0"),
]
_LIBRARY = bool(os.environ.get("BEL_HOME"))
_CHOICES = [
    (*row, i)
    for i, row in enumerate(_ACTORS)
    if _LIBRARY or not row[0].startswith("local-") or row[0] == "local-sample"
]


class BELConfig(bpy.types.PropertyGroup):
    lab_tools: BoolProperty(name="Creator tools")
    focal: FloatProperty(
        name="Focal length (px at 450w)", min=120, max=4000, default=810, update=live.changed
    )
    depth_map: bpy.props.PointerProperty(name="Depth or matte", type=bpy.types.Image, update=live.changed)
    range_cm: FloatProperty(name="White depth (cm)", min=1, max=3000, default=100, update=live.changed)
    baking: BoolProperty(name="Bake procedural input", default=False)
    bake_size: EnumProperty(
        name="Resolution",
        items=[(str(i), str(i) + " px", "Square image") for i in (128, 256, 512, 1024, 2048)],
        default="512",
    )
    bake_channel: EnumProperty(name="Input", items=[(k, k, "Bake " + k) for k in map_bake.CHANNELS])
    antialias: BoolProperty(
        name="2× resolution",
        description="Draw at 900 × 1600 to smooth silhouette edges",
        default=False,
        update=live.changed,
    )
    pbr: BoolProperty(name="Live materials", default=True, update=live.changed)
    logic: BoolProperty(name="Enable logic", default=False, update=live.changed)
    logic_tools: BoolProperty(name="Visual logic", default=False)
    replay_snap: BoolProperty(
        name="Replay Snap inputs",
        default=False,
        update=live.changed,
        options={"SKIP_SAVE"},
        description="Use the measured input events for this recording instead of local mouth detection",
    )
    compare_snap: EnumProperty(
        name="Snap comparison",
        items=[
            ("OFF", "Off", "Local preview only"),
            ("WIPE", "Wipe", "Snap on the left, Live on the right"),
            ("DIFF", "Difference", "Compare RGB values of both composite frames"),
        ],
        default="OFF",
        update=live.changed,
    )
    snap_wipe: FloatProperty(name="Snap divider", default=0.5, min=0, max=1, update=live.changed)
    snap_delta: IntProperty(name="Snap frame offset", default=0, min=-72, max=72, update=live.changed)
    snap_hud: BoolProperty(
        name="State and score in Snap",
        default=False,
        description="Include a Canvas overlay for graph state, score and running timer in the recipe",
    )
    trace_strip: BoolProperty(
        name="Diagnostic input strip",
        description="Include visible input counters for tracing, remove before sharing the Lens",
    )
    snap_hint: StringProperty(
        name="Start hint", maxlen=48, description="Optional instruction before the first point"
    )
    logic_hud: BoolProperty(name="State HUD", default=True, update=live.changed)
    logic_trace: BoolProperty(name="Trace", default=True)
    graph: bpy.props.PointerProperty(
        type=bpy.types.NodeTree, poll=lambda self, t: logic_nodes.is_tree(t), update=live.changed
    )
    fit_marks: BoolProperty(name="Fit guides", default=False, update=live.changed)
    show_history: BoolProperty(name="CPU history", default=False, update=live.changed)
    inspect_compare: EnumProperty(
        name="Comparison",
        items=[
            ("B", "Live", "Show B alone"),
            ("WIPE", "Wipe", "Left A and right B"),
            ("DIFF", "Changes", "Overlay RGB and alpha difference"),
        ],
        update=live.changed,
    )
    wipe: FloatProperty(name="Divider", default=0.5, min=0.0, max=1.0, update=live.changed)
    diagnostics: BoolProperty(name="Studio tools", default=False)
    safe_area: BoolProperty(name="Safe area and tap guides", default=False, update=live.changed)
    mat_tools: BoolProperty(name="Materials and lighting", default=False)
    inspect: EnumProperty(
        name="Pass",
        items=[
            ("PBR", "Beauty", "Lit material"),
            ("BASE", "Base color", "Unlit sRGB color"),
            ("UV", "UV", "U in red and V in green"),
            ("ALPHA", "Alpha", "See through the full material"),
            ("NORMAL", "Normals", "Eye-space normals"),
            ("ROUGH", "Roughness", "Perceptual roughness"),
            ("METAL", "Metallic", "Metal mask"),
            ("EMIT", "Emission", "Light emitted by the surface"),
        ],
        update=live.changed,
    )
    light: EnumProperty(
        name="Lighting",
        items=[
            ("STUDIO", "Studio", "Soft studio reflections"),
            ("SUN", "Sunset", "Low warm key"),
            ("NEON", "Neon", "Pink and cyan"),
            ("SOFT", "Softbox", "Neutral white"),
            ("SCENE", "Scene lights", "First six Blender lights and World"),
        ],
        update=live.changed,
    )
    key: FloatProperty(name="Light power", default=1.0, min=0, max=12, soft_max=3, update=live.changed)
    azimuth: FloatProperty(
        name="Rotation", default=0.0, subtype="ANGLE", min=-6.284, max=6.284, update=live.changed
    )
    environment: FloatProperty(
        name="Environment", default=0.68, min=0, max=6, soft_max=2, update=live.changed
    )
    ev: FloatProperty(
        name="Exposure (EV)", default=0, min=-8, max=8, soft_min=-3, soft_max=3, update=live.changed
    )
    bloom: FloatProperty(name="Glow", default=0.0, min=0, max=1, update=live.changed)
    blend: EnumProperty(
        name="Alpha",
        items=[
            ("BLEND", "Blend", "Layer translucent surfaces"),
            ("CUT", "Cutout", "Keep pixels above threshold"),
        ],
        update=live.changed,
    )
    cutoff: FloatProperty(name="Threshold", default=0.5, min=0.001, max=1.0, update=live.changed)
    budget: FloatProperty(name="Map budget (MiB)", default=32, min=0.1, max=2048, update=live.changed)
    take_source: EnumProperty(
        name="Drive with",
        items=[
            ("TIME", "Time", "Loop with the actor"),
            ("GRIP", "Hand opening", "Map finger extension to a pose"),
            ("MOUTH", "Mouth open", "First available face"),
            ("SMILE", "Smile", "First available face"),
            ("BROWS", "Eyebrows", "First available face"),
            ("DUO", "Two people", "Second pose when both are present"),
            ("POSE", "Manual", "Use the Pose slider"),
        ],
        update=live.changed,
    )
    take_first: IntProperty(name="From", default=1, update=live.changed)
    take_last: IntProperty(name="To", default=24, update=live.changed)
    material_edit: BoolProperty(name="Active material", default=False)
    driver: EnumProperty(
        name="Motion",
        items=[
            ("EDIT", "Edit pose", "Show the current Blender frame"),
            ("LOOP", "Timeline loop", "Play keyframed transforms on the actor clock"),
            ("AUTO", "Reaction", "Test the rig cue against local face data"),
            ("MANUAL", "Scrub pose", "Choose a pose without moving scene time"),
            ("TAKE", "Evaluated motion", "Replay a local snapshot of evaluated meshes on the actor clock"),
        ],
        update=live.changed,
    )
    mix: FloatProperty(name="Pose", min=0, max=1, default=0.36, subtype="FACTOR", update=live.changed)
    response: FloatProperty(
        name="Cue threshold", default=1, min=0.15, max=2, precision=2, update=live.changed
    )
    part_tools: BoolProperty(name="Part anchors", default=False)
    fit_input: BoolProperty(
        name="Fit full frame",
        description="Preserve the full image on the next Track MP4 or Camera input. Turn off for a center crop",
        default=False,
    )
    place: BoolProperty(
        name="Place",
        description="Choose the next anchor point in the portrait",
        options={"SKIP_SAVE"},
        update=live.changed,
    )
    pin_x: FloatProperty(default=0.5, min=0, max=1, update=live.changed)
    pin_y: FloatProperty(default=0.69, min=0, max=1, update=live.changed)
    plane_track: StringProperty(default="", options={"HIDDEN"}, update=live.changed)
    plane_dist: FloatProperty(name="Distance (cm)", default=86, min=15, max=1100, update=live.changed)
    plane_tilt: FloatProperty(
        name="Tilt", subtype="ANGLE", default=0.6, min=-1.5, max=1.57, update=live.changed
    )
    plane_roll: FloatProperty(
        name="Roll", subtype="ANGLE", default=0, min=-3.142, max=3.142, update=live.changed
    )
    plane_yaw: FloatProperty(
        name="Heading", subtype="ANGLE", default=0, min=-3.142, max=3.142, update=live.changed
    )
    plane_lift: FloatProperty(name="Lift (cm)", default=0, min=-150, max=150, update=live.changed)
    shadow: FloatProperty(name="Shadow", subtype="FACTOR", default=0.61, min=0, max=1, update=live.changed)
    plane_grid: BoolProperty(name="Grid", default=False, update=live.changed)
    plane_clip: BoolProperty(name="Clip below", default=True, update=live.changed)
    body_tools: BoolProperty(name="Body tracking", default=False)
    face_slot: EnumProperty(
        name="Face target",
        items=[("AUTO", "Auto", "Use the first available face")] + body.PEOPLE,
        update=live.changed,
    )
    body_slot: EnumProperty(
        name="Attach rig", items=[("OFF", "Off", "Use the normal rig")] + body.PEOPLE, update=live.changed
    )
    body_point: EnumProperty(name="Anchor", items=body.JOINTS, update=live.changed)
    body_follow: EnumProperty(name="Rotation", items=body.DIRECTIONS, update=live.changed)
    body_when: EnumProperty(name="Show", items=body.CUES, update=live.changed)
    body_view: EnumProperty(
        name="Inspect",
        items=[
            ("CLEAN", "Clean", "Preview"),
            ("BONES", "Joints", "Inspect skeletons"),
            ("MASK", "Masks", "Inspect person silhouettes"),
        ],
        update=live.changed,
    )
    body_min: FloatProperty(
        name="Confidence", min=0.05, max=0.99, default=0.49, precision=2, update=live.changed
    )
    body_scale: FloatProperty(name="Scale", min=0.01, max=100, default=1, precision=2, update=live.changed)
    body_offset: bpy.props.FloatVectorProperty(
        name="Offset (cm)", size=3, min=-250, max=250, precision=2, update=live.changed
    )
    body_rotation: bpy.props.FloatVectorProperty(
        name="Rotation", subtype="EULER", size=3, update=live.changed
    )
    body_contrast: BoolProperty(
        name="Alternate B colors",
        description="Swap red and green in the second rig for easier identification",
        default=False,
        update=live.changed,
    )
    body_more: BoolProperty(name="Adjust placement", default=False)
    body_depth: EnumProperty(
        name="Occlusion",
        items=[
            ("OFF", "Off", "Ignore body masks"),
            ("AUTO", "Estimated", "Use a depth plane for each silhouette"),
            ("FRONT", "Foreground", "Place people in front of the effect"),
        ],
        update=live.changed,
    )
    body_bias: FloatProperty(name="Depth bias (cm)", default=7, min=-100, max=100, update=live.changed)
    hand_tools: BoolProperty(name="Hand tracking", default=False)
    use_hand: BoolProperty(name="Attach rig to hand", default=False, update=live.changed)
    which_hand: EnumProperty(
        name="Hand",
        items=[
            ("AUTO", "Auto", "First continuous track"),
            ("Left", "Left", "Tracker left"),
            ("Right", "Right", "Tracker right"),
        ],
        update=live.changed,
    )
    joint: EnumProperty(
        name="Anchor",
        items=[("PALM", "Palm center", "Center of the palm")]
        + [(str(i), n, n) for i, n in enumerate(hands.JOINTS)],
        update=live.changed,
    )
    orient: EnumProperty(
        name="Follow",
        items=[
            ("UP", "Palm roll", "In-plane rotation"),
            ("TILT", "Palm tilt", "Use the palm plane"),
            ("BONE", "Finger", "Point along the selected bone"),
            ("SCREEN", "Screen", "Upright"),
        ],
        update=live.changed,
    )
    hand_scale: FloatProperty(name="Scale", default=1, min=0.01, max=10, precision=2, update=live.changed)
    hand_offset: bpy.props.FloatVectorProperty(
        name="Hand offset (cm)", size=3, min=-60, max=60, precision=2, update=live.changed
    )
    hand_turn: bpy.props.FloatVectorProperty(
        name="Hand rotation", size=3, subtype="EULER", update=live.changed
    )
    hand_fit: BoolProperty(name="Hand fit", default=False)
    hand_occlusion: BoolProperty(name="Hand occlusion", default=True, update=live.changed)
    occlusion_mode: EnumProperty(
        name="Depth",
        items=[
            ("AUTO", "Estimated", "Compare estimated surface depth with the 3D model"),
            ("FRONT", "Foreground", "Always place the hand in front"),
        ],
        update=live.changed,
    )
    occlusion_bias: FloatProperty(
        name="Bias (cm)", default=0, min=-20, max=20, precision=2, update=live.changed
    )
    hand_view: EnumProperty(
        name="Inspect",
        items=[
            ("CLEAN", "Clean", "Hide tracking guides"),
            ("JOINTS", "Joints", "Display landmarks and selected joint"),
            ("DEPTH", "Depth", "Inspect hand surface depth in color"),
        ],
        update=live.changed,
    )
    hold_hand: BoolProperty(
        name="While held",
        description="Release the cue after three clear frames. Otherwise repeat the gesture to toggle",
        default=True,
        update=live.changed,
    )
    hand_trigger: EnumProperty(
        name="Live cue",
        items=[
            ("NONE", "Rig cue", "Keep the existing trigger"),
            ("Palm", "Open palm", "Fingers extended"),
            ("Fist", "Close fist", "Four fingers curled"),
            ("Pinch", "Pinch", "Thumb and index meet"),
            ("Point", "Point", "Index extended"),
        ],
        update=live.changed,
    )
    depth: BoolProperty(name="Head occlusion", default=True, update=live.changed)
    fit: FloatProperty(name="Scale", default=1, min=0.25, max=2, precision=3, update=live.changed)
    offset: bpy.props.FloatVectorProperty(
        name="Offset (cm)", size=3, precision=2, min=-40, max=40, update=live.changed
    )
    turn: bpy.props.FloatVectorProperty(name="Rotation", size=3, subtype="EULER", update=live.changed)
    more: BoolProperty(name="Fit and alignment", default=False)
    title: StringProperty(name="Name", default="My Blender Lens", maxlen=30)
    mode: EnumProperty(
        name="Placement",
        update=live.changed,
        items=[
            ("STAGE", "Showcase", "Display the selection in front of the camera"),
            ("TABLE", "Tabletop", "Rear camera. Aim at a level surface"),
            ("WEAR", "Face rig", "Blender units in cm. Chin anchor at origin, facing -Y"),
            ("HEAD", "Head", "Follow the head using face landmarks"),
        ],
    )
    action: EnumProperty(
        name="Interaction",
        update=live.changed,
        items=[
            ("JUMP", "Jump and spin", "Hop once"),
            ("EXPLODE", "Exploded view", "Spread parts from the model center, then reassemble"),
            ("SPIN", "Turntable", "Rotate continuously. Flip 180 degrees on interaction"),
            (
                "REVEAL",
                "Reveal and loop",
                "Trigger entrance, then loop the last part. Trigger again to retract",
            ),
            ("POSE", "Two poses", "Tap to play from the first frame to the last, then back on the next tap"),
            ("PAUSE", "Pause / play", "Pause or resume the baked animation"),
        ],
    )
    trigger: EnumProperty(
        name="Trigger",
        update=live.changed,
        items=[
            ("TAP", "Tap", "Tap the screen"),
            ("MOUTH", "Mouth open", "Open mouth"),
            ("BROWS", "Brows raised", "Raise eyebrows"),
            ("SMILE", "Smile", "Start smiling"),
        ],
    )
    loop: IntProperty(name="Loop from frame", update=live.changed, default=26)
    size: FloatProperty(
        name="Longest side (cm)", update=live.changed, default=16, min=1, max=150, precision=1
    )
    animate: BoolProperty(name="Bake timeline", update=live.changed, default=True)
    rate: IntProperty(name="Samples / sec", default=12, min=1, max=30)
    hand: BoolProperty(name="Open palm gesture", default=True)
    clip: EnumProperty(name="Actor", default=_ACTORS[0][0] if _LIBRARY else "local-sample", items=_CHOICES)
    preview: BoolProperty(name="Render preview after build", default=False)


def unsupported_material(ctx, state):
    objs = (
        (o for o in ctx.scene.objects if o.session_uid in state.objects) if state.on else ctx.selected_objects
    )
    try:
        checked = set()
        for o in objs:
            if o.type != "MESH" or not o.visible_get() or o.get("bel_occluder"):
                continue
            if looks.active(o):
                return True
            for slot in o.material_slots:
                if slot.material not in checked:
                    checked.add(slot.material)
                    surface_nodes.export_check(slot.material)
    except ValueError:
        return True
    return False


def package(ctx):
    global metrics
    if ctx.mode != "OBJECT":
        raise ValueError("Switch to Object Mode first.")
    c = ctx.scene.bel
    if c.depth_map:
        raise ValueError("Remove the local depth image before building.")
    if c.driver == "TAKE":
        raise ValueError("Live only. Evaluated motion cannot be built as a rigid Snap recipe.")
    if live.face_slots(c):
        raise ValueError("Live only. Reset Face target to Auto before export.")
    if c.body_slot != "OFF" or c.body_depth != "OFF":
        raise ValueError("Live only. Set body attachment and body occlusion to Off before export.")
    if c.use_hand or c.hand_trigger != "NONE":
        raise ValueError("Live only. Turn off Attach rig to hand and select Rig cue before export.")
    if anchors.any_assigned(ctx, live.studio):
        raise ValueError("Independent anchors are local only. Set attached parts back to Rig before export.")
    content, metrics = bake(
        ctx,
        c.mode,
        c.size,
        c.animate,
        c.rate,
        c.hand,
        c.action,
        c.title,
        c.trigger,
        c.loop,
        c,
        live.studio.objects if live.studio.on else None,
    )
    return json.dumps(content, ensure_ascii=False)


def path_env():
    env = os.environ.copy()
    bins = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(Path.home() / ".local/bin"),
        str(Path.home() / ".npm-global/bin"),
    ]
    env["PATH"] = os.pathsep.join([env.get("PATH", "")] + bins)
    pref = bpy.context.preferences.addons.get(__package__)
    cli = (
        (pref.preferences.executable if pref else "")
        or env.get("EASYLENS_BIN")
        or shutil.which("easylens", path=env["PATH"])
    )
    if not cli or not Path(cli).is_file():
        raise ValueError("Choose the easylens executable in Add-on Preferences.")
    env["PATH"] = str(Path(cli).parent) + os.pathsep + env["PATH"]
    return str(cli), env


def spawn(kind, args, folder, ttl=750):
    global job, message
    exe, env = path_env()
    out = tempfile.TemporaryFile()
    err = tempfile.TemporaryFile()
    p = subprocess.Popen(
        [exe, *args, "--json"], cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err
    )
    job = (kind, p, out, err, folder, time.monotonic() + ttl)
    message = {
        "ONLINE": "Checking the recipe with Snap",
        "BUILD": "Building on Snap",
        "RENDER": "Rendering preview",
        "SEND": "Sending to Snapchat",
        "OPEN": "Opening Easy Lens",
    }[kind]
    if not bpy.app.timers.is_registered(poll):
        bpy.app.timers.register(poll, first_interval=0.5, persistent=True)


def refresh():
    for win in bpy.context.window_manager.windows:
        for a in win.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()


def poll():
    global job, message
    if not job:
        return None
    kind, p, out, err, folder, limit = job
    if p.poll() is None:
        if time.monotonic() < limit:
            return 0.45
        p.kill()
        p.wait()
    job = None
    out.seek(0)
    err.seek(0)
    data = out.read()
    log = err.read().decode(errors="replace")
    out.close()
    err.close()
    try:
        if kind == "ONLINE" and data.strip():
            try:
                message = validation.write_check(folder, data)
            except (json.JSONDecodeError, TypeError):
                if not p.returncode:
                    raise ValueError("Unreadable Snap validation response.")
            else:
                if not p.returncode:
                    refresh()
                    return None
        if p.returncode:
            if kind == "BUILD":
                try:
                    row = json.loads((folder / "Build.json").read_text())
                    row.update(status="UNCONFIRMED", exit_code=p.returncode)
                    (folder / "Build.json").write_text(json.dumps(row, indent=2))
                except OSError:
                    pass
            raise ValueError(validation.failure(kind, p.returncode, log))
        if kind == "BUILD":
            info = json.loads(data)
            validation.receipt(folder, folder / "Recipe.json", info)
            if info.get("asset_statuses", {}).get("lens", {}).get("status") != "SUCCESS":
                raise ValueError("Snap could not finish the build.")
            last.update(conv=info["conversation_id"], checkpoint=info["checkpoint_id"])
            message = "Lens built privately"
            if last.get("render"):
                render()
        elif kind == "RENDER":
            if not (folder / "Preview.mp4").is_file():
                raise ValueError("Preview missing. Try Render again.")
            message = "Preview ready"
            if (
                not bpy.app.background
                and bpy.context.scene
                and bpy.context.scene.as_pointer() == last.get("scene")
            ):
                preview.m.load(
                    folder / "Preview.mp4", last["title"] + "  /  " + last["actor"], "SNAP", last["actor_id"]
                )
                if (
                    preview.m.find()[1] is None
                    and bpy.context.scene
                    and bpy.context.scene.as_pointer() == last.get("scene")
                ):
                    preview.m.show(bpy.context)
        elif kind == "OPEN":
            message = "Opened in Easy Lens"
        else:
            message = "Sent for phone testing"
    except Exception as e:
        message = str(e)[:160]
    refresh()
    return 0.45 if job else None


def render():
    clip = last["actor_id"]
    if clip.startswith("local-"):
        raise ValueError("Choose a Snap actor to render.")
    last["folder"] = last["build"] / ("Render-" + str(time.time_ns()))
    last["folder"].mkdir()
    spawn(
        "RENDER",
        ["lens", "render", last["checkpoint"], "--video", clip, "-o", str(last["folder"] / "Preview.mp4")],
        last["folder"],
    )


class BELExport(bpy.types.Operator, ExportHelper):
    bl_idname = "bel.export"
    bl_label = "Export Recipe"
    filename_ext = ".json"

    def execute(self, ctx):
        try:
            Path(self.filepath).write_text(package(ctx), encoding="utf-8")
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, metrics)
        return {"FINISHED"}


class BELAction(bpy.types.Operator):
    bl_idname = "bel.run"
    bl_label = "Easy Lens"
    task: EnumProperty(
        items=[
            (x, x, "")
            for x in ("BUILD", "RENDER", "SEND", "OPEN", "PLAY", "DIR", "CHECK", "ONLINE", "REPORT")
        ]
    )

    def invoke(self, ctx, event):
        if self.task in ("BUILD", "SEND", "ONLINE"):
            return ctx.window_manager.invoke_props_dialog(self, width=420)
        return self.execute(ctx)

    def draw(self, ctx):
        col = self.layout.column()
        if self.task == "SEND":
            col.label(text="Send the latest build to your Snapchat for testing?")
        else:
            col.label(
                text="Check the recipe with Snap's catalog?"
                if self.task == "ONLINE"
                else "Build a private Lens with Snap's Easy Lens CLI?"
            )
            col.label(text="Sends title, graph, visible geometry, materials and motion.")
            if self.task == "ONLINE":
                col.label(text="Validation only. Creates no Lens.")
            if live.studio.on:
                col.label(text="Uses visible pinned objects. Actor footage stays local.")
        col.label(text="This does not publish a Lens.")

    def execute(self, ctx):
        global message
        if job:
            return {"CANCELLED"}
        try:
            if self.task == "ONLINE":
                path_env()
                text = package(ctx)
                folder = Path(tempfile.mkdtemp(prefix="BlenderEasyLens-Check-"))
                recipe = folder / "Recipe.json"
                recipe.write_text(text, encoding="utf-8")
                last_check.clear()
                last_check.update(folder=folder, scene=ctx.scene.as_pointer())
                spawn("ONLINE", ["recipe", "validate", str(recipe), "--online", "--strict"], folder, 120)
            elif self.task == "REPORT":
                bpy.ops.wm.path_open(filepath=str(last_check["folder"]))
            elif self.task == "BUILD":
                if ctx.scene.bel.preview and ctx.scene.bel.clip.startswith("local-"):
                    raise ValueError("Choose a Snap actor or turn off Render preview after build.")
                path_env()
                text = package(ctx)
                folder = Path(tempfile.mkdtemp(prefix="BlenderEasyLens-"))
                recipe = folder / "Recipe.json"
                recipe.write_text(text, encoding="utf-8")
                version = validation.receipt(folder, recipe)
                last.clear()
                last["digest"] = version
                cfg = ctx.scene.bel
                last.update(
                    build=folder,
                    folder=folder,
                    mode=cfg.mode,
                    render=cfg.preview,
                    title=cfg.title,
                    scene=ctx.scene.as_pointer(),
                    actor_id=cfg.clip,
                    actor=cfg.bl_rna.properties["clip"].enum_items[cfg.clip].name,
                )
                if not bpy.app.background and cfg.preview and preview.m.find()[1] is None:
                    try:
                        preview.m.show(ctx)
                    except (RuntimeError, ValueError):
                        pass
                spawn(
                    "BUILD",
                    ["lens", "build", str(recipe), "--watch", "--interval", "2", "--wait-timeout", "300"],
                    folder,
                    380,
                )
            elif self.task == "CHECK":
                current = validation.digest(json.loads(package(ctx)))
                message = "Selection ready"
                if (
                    "checkpoint" in last
                    and ctx.scene.as_pointer() == last.get("scene")
                    and last.get("digest")
                ):
                    message = (
                        "Matches the last built recipe"
                        if current == last["digest"]
                        else "Edits detected. Rebuild before sending your changes."
                    )
            elif self.task == "RENDER":
                cfg = ctx.scene.bel
                last.update(actor_id=cfg.clip, actor=cfg.bl_rna.properties["clip"].enum_items[cfg.clip].name)
                render()
            elif self.task == "PLAY":
                if live.studio.on:
                    live.studio.stop()
                preview.m.show(ctx)
                preview.m.load(
                    last["folder"] / "Preview.mp4",
                    last["title"] + "  /  " + last["actor"],
                    "SNAP",
                    last["actor_id"],
                )
            elif self.task == "DIR":
                bpy.ops.wm.path_open(filepath=str(last["build"]))
            elif self.task == "OPEN":
                spawn("OPEN", ["lens", "open", last["checkpoint"]], last["folder"])
            elif self.task == "SEND":
                spawn("SEND", ["lens", "push", "--conversation", last["conv"]], last["folder"], 1250)
        except Exception as e:
            message = str(e)[:160]
            self.report({"ERROR"}, message)
            return {"CANCELLED"}
        return {"FINISHED"}


class BELPanel(bpy.types.Panel):
    bl_label = "Blender Easy Lens"
    bl_idname = "VIEW3D_PT_bel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Easy Lens"

    def draw(self, ctx):
        c = ctx.scene.bel
        layout = self.layout
        state = live.studio
        if not state.on:
            layout.operator_menu_enum("bel.example", "kind", text="Start example", icon="OUTLINER_OB_LIGHT")
            layout.operator("bel.live", text="Live Preview", icon="PLAY")
            logic_live.panel(layout, c, state)
        else:
            panel = layout.box()
            row = panel.row(align=True)
            row.label(text="Local preview", icon="VIEW_CAMERA")
            row.operator("bel.control", text="Stop", icon="PAUSE").operation = "STOP"
            row = panel.row(align=True)
            row.operator("bel.control", text="Live", depress=state.visible).operation = "LIVE"
            ref = row.row(align=True)
            ref.enabled = bool(preview.m.count)
            ref.operator(
                "bel.control",
                text="Snap render" if preview.m.source == "SNAP" else "Saved clip",
                depress=state.reference,
            ).operation = "REF"
            row = panel.row(align=True)
            row.enabled = state.visible
            row.operator("bel.analyze", text="Track MP4")
            row.operator("bel.camera", text="End camera" if state.actor.stream else "Camera")
            if state.reference:
                panel.label(text="Saved playback. Edit in Live.", icon="INFO")
            if preview.m.events or (assets() / "Previews" / "Star-Circuit.trace.json").exists():
                validation.sample_panel(panel, c, state, preview.m)
            preview.comparison_panel(panel, c, state)
            logic_live.panel(panel, c, state)
            logic_live.tools(panel, c, state)
            looks.panel(panel, ctx, state)
            panel.prop(c, "mat_tools", icon="TRIA_DOWN" if c.mat_tools else "TRIA_RIGHT", emboss=False)
            if c.mat_tools:
                box = panel.column(align=True)
                box.enabled = state.visible
                box.prop(c, "pbr")
                if c.pbr:
                    box.prop(c, "inspect")
                    surface_nodes.controls(box, c, ctx)
                    if c.inspect == "PBR":
                        box.prop(c, "light")
                        for k in ("azimuth", "key", "environment", "ev", "bloom"):
                            box.prop(c, k)
                    box.prop(c, "blend")
                    if c.blend == "CUT":
                        box.prop(c, "cutoff")
                    if state.renderer.stats:
                        box.label(text=state.renderer.stats)
                    for warning in state.renderer.warnings[:2]:
                        box.label(text=warning, icon="INFO")
                    box.prop(c, "antialias")
                    box.prop(c, "budget")
                    map_bake.controls(box, c, ctx)
                    box.operator(
                        "bel.control", text="Refresh maps", icon="FILE_REFRESH"
                    ).operation = "BIND_MAPS"
            if table.active(c):
                table.controls(panel, c, state.actor)
            panel.prop(c, "body_tools", icon="TRIA_DOWN" if c.body_tools else "TRIA_RIGHT", emboss=False)
            if c.body_tools:
                b = panel.column(align=True)
                b.enabled = state.visible
                b.row(align=True).prop(c, "body_view", expand=True)
                b.prop(c, "fit_input", text="Fit next video or camera")
                b.prop(c, "body_slot")
                if c.body_slot != "OFF":
                    for key in ("body_point", "body_follow", "body_when", "body_scale"):
                        b.prop(c, key)
                    if c.body_slot in ("B", "BOTH"):
                        b.prop(c, "body_contrast")
                    b.prop(c, "body_more", icon="TRIA_DOWN" if c.body_more else "TRIA_RIGHT", emboss=False)
                    if c.body_more:
                        b.prop(c, "body_offset")
                        b.prop(c, "body_rotation")
                        r = b.row(align=True)
                        r.operator("bel.control", text="Fit rig").operation = "BODY_FIT"
                        r.operator("bel.control", text="Reset").operation = "BODY_RESET"
                b.prop(c, "body_depth")
                if c.body_depth == "AUTO":
                    b.prop(c, "body_bias")
                b.prop(c, "body_min", slider=True)
                b.label(text="Body effects are local only")
            panel.prop(c, "hand_tools", icon="TRIA_DOWN" if c.hand_tools else "TRIA_RIGHT", emboss=False)
            if c.hand_tools:
                tools = panel.column(align=True)
                tools.enabled = state.visible
                tools.row(align=True).prop(c, "hand_view", expand=True)
                tools.prop(c, "hand_occlusion")
                if c.hand_occlusion:
                    tools.prop(c, "occlusion_mode")
                    if c.occlusion_mode == "AUTO":
                        tools.prop(c, "occlusion_bias")
                block = tools.row()
                block.enabled = c.body_slot == "OFF"
                block.prop(c, "use_hand")
                if c.use_hand and c.body_slot != "OFF":
                    tools.label(text="Body rig takes priority", icon="INFO")
                if c.use_hand or c.hand_view == "JOINTS" or c.hand_trigger != "NONE":
                    tools.prop(c, "which_hand")
                if c.use_hand or c.hand_view == "JOINTS":
                    tools.prop(c, "joint")
                if c.use_hand:
                    tools.prop(c, "orient")
                    tools.prop(c, "hand_scale")
                    tools.operator(
                        "bel.control", text="Fit rig to hand", icon="FULLSCREEN_ENTER"
                    ).operation = "HAND_AUTO"
                    tools.prop(c, "hand_fit", icon="TRIA_DOWN" if c.hand_fit else "TRIA_RIGHT", emboss=False)
                    if c.hand_fit:
                        tools.prop(c, "hand_offset")
                        tools.prop(c, "hand_turn")
                        tools.operator("bel.control", text="Reset hand fit").operation = "HAND_RESET"
                tools.prop(c, "hand_trigger")
                if c.hand_trigger != "NONE":
                    tools.prop(c, "hold_hand")
                    if c.driver != "AUTO":
                        tools.label(text="Use Motion → Reaction", icon="INFO")
                tools.label(text="Hand effects are local only")
            panel.prop(c, "driver")
            if c.driver == "TAKE":
                panel.prop(c, "take_source")
                if c.take_source != "TIME":
                    row = panel.row(align=True)
                    row.prop(c, "take_first")
                    row.prop(c, "take_last")
                    if c.take_source == "POSE":
                        panel.prop(c, "mix", slider=True)
                    if c.take_source == "GRIP":
                        panel.prop(c, "which_hand")
                    if c.take_source not in ("POSE", "DUO"):
                        panel.prop(c, "response", text="Full effect at")
                row = panel.row(align=True)
                row.operator(
                    "bel.capture_motion", text="Recapture" if state.take else "Capture motion", icon="REC"
                )
                if state.take:
                    row.operator("bel.control", text="Clear").operation = "CLEAR_TAKE"
                    panel.label(text=state.take.summary)
                    if state.take.instances:
                        panel.label(text=f"{state.take.instances} instances at peak")
                else:
                    panel.label(text="Scene range · up to 240 frames")
            if c.driver == "AUTO" and not c.logic:
                if c.mode == "WEAR" and c.trigger != "TAP" and c.hand_trigger == "NONE":
                    panel.prop(c, "response")
                controls = panel.row(align=True)
                controls.enabled = state.visible
                if c.hand_trigger == "NONE" or not c.hold_hand:
                    controls.operator("bel.control", text="Trigger", icon="PLAY").operation = "TRIGGER"
                controls.operator("bel.control", text="Reset").operation = "CLEAR"
            if c.driver == "MANUAL":
                panel.prop(c, "mix", slider=True)
            if c.mode == "WEAR" and not c.use_hand and c.body_slot == "OFF":
                panel.prop(c, "depth")
                panel.prop(c, "more", icon="TRIA_DOWN" if c.more else "TRIA_RIGHT", emboss=False)
                if c.more:
                    panel.prop(c, "fit", slider=True)
                    for i, label in enumerate(("Right (cm)", "Up (cm)", "Depth (cm)")):
                        panel.prop(c, "offset", index=i, text=label)
                    panel.prop(c, "turn")
                    panel.operator("bel.control", text="Reset fit").operation = "RESET"
            row = panel.row(align=True)
            row.label(text=str(len(state.objects)) + " pinned")
            row.operator("bel.control", text="Rebind").operation = "BIND"
        lab.panel(layout, ctx, state)
        anchors.controls(layout, ctx, state)
        col = layout.column()
        col.enabled = not job
        if not state.on:
            col.label(
                text=f"{sum(o.type == 'MESH' for o in ctx.selected_objects)} mesh parts selected",
                icon="MESH_DATA",
            )
        col.prop(c, "title", text="Lens")
        if not state.on:
            if c.driver == "TAKE":
                col.prop(c, "driver")
            if c.body_slot != "OFF":
                col.prop(c, "body_slot")
            if c.body_depth != "OFF":
                col.prop(c, "body_depth")
        if not c.use_hand and c.body_slot == "OFF":
            col.prop(c, "mode", text="Rig")
            if c.mode != "WEAR":
                col.prop(c, "size")
            if c.mode in ("HEAD", "WEAR"):
                col.prop(c, "face_slot")
                if c.face_slot in ("B", "BOTH"):
                    col.prop(c, "body_contrast")
        elif c.use_hand and not state.on:
            col.prop(c, "use_hand")
        if not state.on and c.hand_trigger != "NONE":
            col.prop(c, "hand_trigger")
        if c.logic:
            col.label(text="Events from visual logic", icon="NODETREE")
        else:
            col.prop(c, "action", text="Play")
            if c.mode == "WEAR" and c.hand_trigger == "NONE":
                col.prop(c, "trigger", text="Cue")
            if c.action == "REVEAL":
                col.prop(c, "loop")
            if not state.on:
                col.prop(c, "hand")
        col.prop(c, "animate")
        if c.animate and not state.on:
            col.prop(c, "rate")
        col.prop(c, "clip")
        if state.on and state.actor.portrait is not None and c.clip != "local-sample":
            col.label(text="Using Garden locally", icon="INFO")
        if not (
            live.face_slots(c)
            or c.use_hand
            or c.hand_trigger != "NONE"
            or c.body_slot != "OFF"
            or c.body_depth != "OFF"
        ):
            col.prop(c, "preview")
        if ctx.scene.get("bel_looks"):
            row = col.row(align=True)
            for k in ("Ember", "Eclipse"):
                row.operator("bel.palette", text=k).look = k
        if not c.logic and c.action == "POSE":
            col.label(text="First to last frame, then reverse", icon="INFO")
        if table.active(c):
            col.label(text="Device places its own anchor", icon="INFO")
        if not c.use_hand and c.mode == "HEAD":
            col.label(text="Try a size of 6–9 cm", icon="INFO")
        attached = anchors.any_assigned(ctx, state)
        local = (
            bool(c.depth_map)
            or c.driver == "TAKE"
            or live.face_slots(c)
            or c.use_hand
            or c.hand_trigger != "NONE"
            or attached
            or c.body_slot != "OFF"
            or c.body_depth != "OFF"
        )
        if local:
            col.label(
                text="Evaluated motion · Live only" if c.driver == "TAKE" else "Tracking effects · Live only",
                icon="INFO",
            )
        elif unsupported_material(ctx, state):
            local = True
            col.label(text="Materials · Live only", icon="INFO")
        elif c.clip.startswith("local-") and c.preview:
            col.label(text="Local actor · no Snap render", icon="INFO")
        row = col.row(align=True)
        row.enabled = not local
        row.operator("bel.run", text="Check").task = "CHECK"
        row.operator("bel.export", text="Save JSON")
        row = col.row(align=True)
        online = row.row(align=True)
        online.enabled = not local
        online.operator("bel.run", text="Check with Snap", icon="WORLD").task = "ONLINE"
        if ctx.scene.as_pointer() == last_check.get("scene"):
            row.operator("bel.run", text="", icon="FILE_FOLDER").task = "REPORT"
        row = col.row()
        row.scale_y = 1.5
        row.enabled = not local and not (c.clip.startswith("local-") and c.preview)
        row.operator("bel.run", text="Build Lens", icon="PLAY").task = "BUILD"
        row = layout.row(align=True)
        if not state.on:
            row.operator("bel.monitor", text="Lens Preview", icon="RESTRICT_RENDER_OFF")
        row.operator("bel.load_render", text="Load MP4", icon="FILE_MOVIE")
        box = layout.box()
        import textwrap

        shown = (
            message
            if not state.on or message != "Select mesh parts, then build"
            else "Live edits stay on this computer."
        )
        for line in textwrap.wrap(shown, 34):
            box.label(text=line)
        if metrics:
            for line in textwrap.wrap(metrics, 34):
                box.label(text=line)
        if "folder" in last and ctx.scene.as_pointer() == last.get("scene"):
            box.label(text=last["title"] + " / " + last["mode"])
            box.operator("bel.run", text="Show files", icon="FILE_FOLDER").task = "DIR"
        if "checkpoint" in last and ctx.scene.as_pointer() == last.get("scene"):
            controls = box.column()
            controls.enabled = not job
            if (last["folder"] / "Preview.mp4").exists():
                controls.operator("bel.run", text="Play preview").task = "PLAY"
            controls.operator("bel.run", text="Render actor again").task = "RENDER"
            controls.operator("bel.run", text="Open in Easy Lens").task = "OPEN"
            controls.operator("bel.run", text="Send to my Snapchat").task = "SEND"


class BELPalette(bpy.types.Operator):
    bl_idname = "bel.palette"
    bl_label = "Apply Foxfire materials"
    bl_options = {"UNDO", "REGISTER"}
    look: EnumProperty(
        items=[("Ember", "Ember", "Ivory and gold"), ("Eclipse", "Eclipse", "Iridescent midnight")]
    )

    def execute(self, ctx):
        for obj in ctx.scene.objects:
            for slot in obj.material_slots:
                m = slot.material
                if not m or self.look not in m or not m.node_tree:
                    continue
                rgb = tuple(m[self.look])
                shader = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if shader:
                    m.diffuse_color = rgb
                    for k in ("Base Color", "Emission Color"):
                        shader.inputs[k].default_value = rgb
        ctx.scene.bel.title = "Foxfire " + self.look
        return {"FINISHED"}


classes = (
    bridge.classes
    + exchange.classes
    + lab.classes
    + logic_nodes.classes
    + logic_live.classes
    + looks.classes
    + (
        validation.Reference,
        studio_tools.Operate,
        responses.Response,
        take.Capture,
        map_bake.Bake,
        map_bake.Restore,
        BELPalette,
        BELPreferences,
        BELConfig,
        BELExport,
        BELAction,
        BELPanel,
    )
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Material.bel_response = bpy.props.PointerProperty(type=responses.Response)
    bpy.types.Scene.bel = bpy.props.PointerProperty(type=BELConfig)
    bpy.types.Object.bel_looks = bpy.props.PointerProperty(type=looks.Rack)
    logic_live.register()
    anchors.register()
    preview.register()
    live.register()


def unregister():
    bridge.stop()
    global job
    if bpy.app.timers.is_registered(poll):
        bpy.app.timers.unregister(poll)
    if job:
        job[1].kill()
        job[1].wait()
        job[2].close()
        job[3].close()
        job = None
    live.unregister()
    preview.unregister()
    logic_live.unregister()
    del bpy.types.Object.bel_looks
    anchors.unregister()
    del bpy.types.Material.bel_response
    del bpy.types.Scene.bel
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
