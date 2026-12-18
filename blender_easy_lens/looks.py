# SPDX-License-Identifier: GPL-3.0-or-later
"""Local still-image looks. Original Blender material slots are never reassigned."""

from pathlib import Path
import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty, PointerProperty, StringProperty
from .logic_nodes import dirty
from .surface_nodes import output


class Look(bpy.types.PropertyGroup):
    material: PointerProperty(type=bpy.types.Material, update=dirty)
    mask: PointerProperty(type=bpy.types.Image, update=dirty)


class Rack(bpy.types.PropertyGroup):
    items: CollectionProperty(type=Look)
    index: IntProperty(name="Starting look", min=0, update=dirty)
    slot: IntProperty(name="Slot", min=0, update=dirty)
    enabled: BoolProperty(name="Use looks in Live", default=True, update=dirty)
    opened: BoolProperty(name="ComfyUI looks")


def active(o):
    return o and o.type == "MESH" and o.bel_looks.enabled and len(o.bel_looks.items) > 0


def resolve(o, flow):
    if not active(o):
        return None
    rack = o.bel_looks
    e = flow.engine
    delta = e.parts.get(flow.index.get(o.session_uid), {}).get("look", 0) if e else 0
    i = (rack.index + delta) % len(rack.items)
    return rack.slot, rack.items[i].material, i


def load_image(path, mask=False):
    if not path.is_file() or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("Choose a PNG, JPEG or WebP file.")
    if path.stat().st_size > 33554432:
        raise ValueError("Choose a file smaller than 32 MiB.")
    im = bpy.data.images.load(str(path.resolve()), check_existing=False)
    if min(im.size) < 1 or max(im.size) > 4096:
        bpy.data.images.remove(im)
        raise ValueError("Use an image up to 4096 pixels per side.")
    im.colorspace_settings.name = "Non-Color" if mask else "sRGB"
    im.pack()
    return im


def material(source, im):
    m = source.copy() if source else bpy.data.materials.new("Look")
    m.name = "Look  /  " + Path(im.name).stem
    if not m.use_nodes:
        m.use_nodes = True
    tree = m.node_tree
    bs = output(m).node
    color = tree.nodes.new("ShaderNodeTexImage")
    color.name = "BEL look color"
    color.label = "Look color"
    color.image = im
    color.location = (bs.location.x - 360, bs.location.y + 190)
    tree.links.new(color.outputs["Color"], bs.inputs["Base Color"])
    if im.depth in (32, 64, 128):
        tree.links.new(color.outputs["Alpha"], bs.inputs["Alpha"])
    return m


def add_images(o, paths, mask):
    if not o or o.type != "MESH" or not o.data.uv_layers:
        raise ValueError("Select a UV-mapped mesh first.")
    r = o.bel_looks
    if not paths:
        raise ValueError("Choose images from a local output folder.")
    if not len(r.items):
        r.slot = o.active_material_index
    if r.slot >= len(o.material_slots):
        raise ValueError("Create a material slot on the mesh first.")
    if mask and (not len(r.items) or len(paths) != 1):
        raise ValueError("Choose one mask after adding looks.")
    if not mask and len(r.items) + len(paths) > 16:
        raise ValueError("Use at most 16 looks per object.")
    src = o.material_slots[r.slot].material
    if not mask and src and src.use_nodes and (not output(src) or output(src).node.type != "BSDF_PRINCIPLED"):
        raise ValueError("Use a material with Principled BSDF connected to Surface.")
    if mask:
        entry = r.items[r.index % len(r.items)]
        if not entry.material:
            raise ValueError("Restore a look material first.")
        surf = output(entry.material)
        if not surf or surf.node.type != "BSDF_PRINCIPLED":
            raise ValueError("Choose a Principled look.")
        im = load_image(paths[0], True)
        entry.mask = im
        tree = entry.material.node_tree
        bs = surf.node
        n = next((node for node in tree.nodes if node.get("bel_mask")), None) or tree.nodes.new(
            "ShaderNodeTexImage"
        )
        n["bel_mask"] = True
        n.image = im
        n.label = "Look opacity"
        n.location = (bs.location.x - 360, bs.location.y - 230)
        tree.links.new(n.outputs["Color"], bs.inputs["Alpha"])
    else:
        loaded = []
        mats = []
        try:
            for path in sorted(paths):
                im = load_image(path)
                loaded.append(im)
                mats.append(material(src, im))
        except Exception:
            for m in mats:
                bpy.data.materials.remove(m)
            for im in loaded:
                if not im.users:
                    bpy.data.images.remove(im)
            raise
        r.index = len(r.items)
        for m in mats:
            r.items.add().material = m
    r.enabled = True
    r.opened = True
    dirty()


class Import(bpy.types.Operator):
    bl_idname = "bel.import_looks"
    bl_label = "Import local images"
    bl_options = {"UNDO"}
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH")
    filter_glob: StringProperty(default="*.jpg;*.jpeg;*.png;*.webp", options={"HIDDEN"})
    mask: BoolProperty(name="Single grayscale opacity mask", default=False)

    def invoke(self, ctx, event):
        ctx.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, ctx):
        try:
            paths = [Path(bpy.path.abspath(self.directory)) / f.name for f in self.files]
            add_images(ctx.active_object, paths, self.mask)
            return {"FINISHED"}
        except (RuntimeError, ValueError, OSError) as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}


class Browse(bpy.types.Operator):
    bl_idname = "bel.browse_looks"
    bl_label = "Browse looks"
    bl_options = {"UNDO"}
    step: IntProperty()

    def execute(self, ctx):
        from . import logic_live

        r = ctx.active_object.bel_looks
        if not r.items:
            return {"CANCELLED"}
        if self.step == 2:
            tree = logic_live.starter(ctx.scene.bel, "EMPTY")
            tree.name = "Product selector"
            a = logic_live.node(tree, "ON", 0, 0, cooldown=0.2)
            b = logic_live.node(tree, "ACT", 210, 0, action="LOOK", scope="ONE", target=ctx.active_object)
            logic_live.chain(tree, a, b)
            r.enabled = True
            try:
                logic_live.edit(ctx)
            except ValueError as ex:
                self.report({"WARNING"}, str(ex))
        elif self.step == 0:
            r.items.remove(r.index % len(r.items))
            r.index = min(r.index, max(0, len(r.items) - 1))
        else:
            r.index = (r.index + self.step) % len(r.items)
        dirty()
        return {"FINISHED"}


def panel(layout, ctx, st):
    o = ctx.active_object
    if not o or o.type != "MESH":
        return
    r = o.bel_looks
    layout.prop(r, "opened", icon="TRIA_DOWN" if r.opened else "TRIA_RIGHT", emboss=False)
    if not r.opened:
        return
    b = layout.column(align=True)
    if not ctx.scene.bel.pbr:
        b.label(text="Enable Live materials", icon="INFO")
    if o.session_uid not in st.objects:
        b.label(text="Rebind to include this object", icon="INFO")
    if not o.data.uv_layers:
        b.label(text="UV unwrap the mesh first", icon="INFO")
        return
    b.label(text="Packed copies  /  Live only")
    b.operator("bel.import_looks", text="Add output images", icon="FILE_FOLDER").mask = False
    if not r.items:
        return
    b.prop(r, "enabled")
    shown = resolve(o, st.flow)
    i = r.index % len(r.items)
    b.label(text=f"Slot {r.slot + 1}   /   {len(r.items)} looks")
    if shown:
        b.label(text="Live   " + str(shown[2] + 1) + "   " + (shown[1].name if shown[1] else "Missing"))
    row = b.row(align=True)
    row.operator("bel.browse_looks", text="", icon="TRIA_LEFT").step = -1
    row.label(text="Start   " + str(i + 1))
    row.operator("bel.browse_looks", text="", icon="TRIA_RIGHT").step = 1
    row.operator("bel.browse_looks", text="", icon="X").step = 0
    b.prop(r.items[i], "material", text="")
    b.operator("bel.import_looks", text="Mask starting look", icon="IMAGE_ALPHA").mask = True
    b.operator("bel.browse_looks", text="New tap selector graph", icon="NODETREE").step = 2


classes = (Look, Rack, Import, Browse)
