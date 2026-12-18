# SPDX-License-Identifier: GPL-3.0-or-later
"""Queue trusted API workflows in a separate process. Only the JSON leaves Blender."""

import sys, bpy, tempfile, subprocess
from pathlib import Path
from bpy_extras.io_utils import ImportHelper
from bpy.props import StringProperty, EnumProperty
from . import comfy_client as job, looks

proc = root = None
status = ""


def refresh():
    global proc, status
    if proc is None:
        return
    code = proc.poll()
    lines = (root / "log").read_text(encoding="utf-8", errors="replace").splitlines()
    if lines:
        status = lines[-1][:120]
    if code is not None:
        if code and not lines:
            status = "Worker stopped. Check Python installation."
        proc = None
    for win in bpy.context.window_manager.windows:
        for a in win.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    if proc:
        return 0.45


def stop():
    global proc
    if bpy.app.timers.is_registered(refresh):
        bpy.app.timers.unregister(refresh)
    if proc:
        proc.terminate()
        proc.wait()
        proc = None


class Queue(bpy.types.Operator, ImportHelper):
    bl_idname = "bel.comfy"
    bl_label = "Send workflow to ComfyUI"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def draw(self, ctx):
        self.layout.label(text="Send trusted API JSON only")
        self.layout.label(text=ctx.preferences.addons[__package__].preferences.endpoint)

    def execute(self, ctx):
        global proc, root, status
        if proc:
            return {"CANCELLED"}
        try:
            endpoint = job.endpoint(ctx.preferences.addons[__package__].preferences.endpoint)
            path = Path(self.filepath)
            job.workflow(path)
            root = Path(tempfile.mkdtemp(prefix="BEL-output-"))
            with (root / "log").open("wb") as output:
                proc = subprocess.Popen(
                    [sys.executable, "-I", "-X", "utf8", job.__file__, endpoint, str(path), str(root)],
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                )
            status = "Submitting…"
            bpy.app.timers.register(refresh, first_interval=0.3)
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


def glb(path):
    if path.stat().st_size > 64 * 1024**2:
        raise ValueError("Use a GLB under 64 MiB.")
    job.check_glb(path.read_bytes())
    return bpy.ops.import_scene.gltf(filepath=str(path))


class Asset(bpy.types.Operator, ImportHelper):
    bl_idname = "bel.asset"
    bl_label = "Import trusted GLB"
    bl_options = {"UNDO"}
    filename_ext = ".glb"
    filter_glob: StringProperty(default="*.glb", options={"HIDDEN"})

    def execute(self, ctx):
        try:
            return glb(Path(self.filepath))
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}


class Result(bpy.types.Operator):
    bl_idname = "bel.result"
    bl_label = "ComfyUI output"
    bl_options = {"UNDO"}
    action: EnumProperty(items=[(k, k, "") for k in ("CANCEL", "LOOK", "MASK", "GLB", "FOLDER")])
    name: StringProperty()

    def execute(self, ctx):
        try:
            if self.action == "CANCEL":
                (root / "cancel").touch()
                return {"FINISHED"}
            if self.action == "FOLDER":
                return bpy.ops.wm.path_open(filepath=str(root))
            path = root / self.name
            if path not in root.glob("result-*") or path.is_symlink():
                raise ValueError("Choose an output from this job.")
            if self.action == "GLB":
                return glb(path)
            looks.add_images(ctx.active_object, [path], self.action == "MASK")
        except Exception as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


def panel(b):
    b.label(text="ComfyUI · API workflow")
    if proc:
        b.operator("bel.result", text="Cancel queued / stop tracking").action = "CANCEL"
    else:
        b.operator("bel.comfy", text="Send API JSON…")
    if status:
        for i in range(0, len(status), 32):
            b.label(text=status[i : i + 32])
    if root and not proc:
        b.operator("bel.result", text="Open temporary results").action = "FOLDER"
        for i, path in enumerate(sorted(root.glob("result-*"))):
            row = b.row(align=True)
            row.label(text=str(i + 1))
            for action in ["GLB"] if path.suffix == ".glb" else ["LOOK", "MASK"]:
                op = row.operator("bel.result", text=action.title())
                op.name = path.name
                op.action = action
    b.operator("bel.asset", icon="IMPORT")


classes = (Queue, Asset, Result)
