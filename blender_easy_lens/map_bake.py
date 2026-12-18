# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluate a procedural input in Cycles without changing the original graph or scene."""

import bpy
from .surface_nodes import linked, output

CHANNELS = ["Base Color", "Roughness", "Metallic", "Alpha", "Emission Color", "Coat Weight"]


def source(mat, name):
    shader = output(mat)
    if not shader or shader.node.type != "BSDF_PRINCIPLED":
        raise ValueError("Connect Principled BSDF directly to Material Output.")
    return shader.node.inputs[name]


def bake_map(ctx, obj, channel, res):
    if not obj or obj.type != "MESH" or obj.mode != "OBJECT" or not obj.active_material:
        raise ValueError("Select a mesh with an active material in Object Mode.")
    old = obj.active_material
    if not linked(source(old, channel)):
        raise ValueError("Choose a linked Principled input to bake.")
    evaluated = obj.evaluated_get(ctx.evaluated_depsgraph_get())
    if not evaluated.data.uv_layers.active:
        raise ValueError("Unwrap this mesh first.")
    index = obj.active_material_index
    if not any(p.material_index == index for p in evaluated.data.polygons):
        raise ValueError("Choose a material used by the mesh.")
    scene = mesh = proxy = material = image = new = None
    try:
        scene = bpy.data.scenes.new("Easy Lens | UV bake")
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 1
        scene.cycles.device = "CPU"
        scene.render.bake.use_selected_to_active = False
        scene.render.bake.target = "IMAGE_TEXTURES"
        scene.frame_set(ctx.scene.frame_current, subframe=ctx.scene.frame_subframe)
        mesh = bpy.data.meshes.new_from_object(
            evaluated, preserve_all_data_layers=True, depsgraph=ctx.evaluated_depsgraph_get()
        )
        if len(mesh.materials) > 1:
            import bmesh

            data = bmesh.new()
            try:
                data.from_mesh(mesh)
                bmesh.ops.delete(
                    data, geom=[p for p in data.faces if p.material_index != index], context="FACES_ONLY"
                )
                data.to_mesh(mesh)
            finally:
                data.free()
        mesh.materials.clear()
        for face in mesh.polygons:
            face.material_index = 0
        proxy = bpy.data.objects.new("Easy Lens | UV proxy", mesh)
        proxy.matrix_world = evaluated.matrix_world
        scene.collection.objects.link(proxy)
        material = old.copy()
        mesh.materials.append(material)
        tree = material.node_tree
        original = linked(source(material, channel))
        terminal = tree.get_output_node("ALL")
        emitter = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(original, emitter.inputs["Color"])
        tree.links.new(emitter.outputs[0], terminal.inputs["Surface"])
        image = bpy.data.images.new(
            old.name + " • " + channel, width=res, height=res, alpha=False, float_buffer=True
        )
        image.colorspace_settings.name = "Non-Color"
        dest = tree.nodes.new("ShaderNodeTexImage")
        dest.image = image
        tree.nodes.active = dest
        dest.select = True
        layer = scene.view_layers[0]
        layer.objects.active = proxy
        proxy.select_set(True, view_layer=layer)
        with ctx.temp_override(
            scene=scene,
            view_layer=layer,
            object=proxy,
            active_object=proxy,
            selected_objects=[proxy],
            selected_editable_objects=[proxy],
        ):
            result = bpy.ops.object.bake(type="EMIT", margin=min(16, res // 16), use_clear=True)
        if "FINISHED" not in result:
            raise ValueError("Cycles could not bake this surface.")
        image.pack()
        new = old.copy()
        new.name = old.name + " • UV"
        inp = source(new, channel)
        node = new.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.label = channel + " • baked"
        node.location = (inp.node.location.x - 345, inp.node.location.y + 260)
        new.node_tree.links.new(node.outputs["Color"], inp)
        new.node_tree.nodes.active = node
        slot = obj.material_slots[index]
        new["bel_previous"] = old
        new["bel_link"] = slot.link
        slot.link = "OBJECT"
        slot.material = new
        return new
    finally:
        if proxy:
            bpy.data.objects.remove(proxy, do_unlink=True)
        if mesh:
            bpy.data.meshes.remove(mesh)
        if material:
            bpy.data.materials.remove(material)
        if scene:
            bpy.data.scenes.remove(scene)
        if new and new.users == 0:
            bpy.data.materials.remove(new)
        if image and image.users == 0:
            bpy.data.images.remove(image)


class Bake(bpy.types.Operator):
    bl_idname = "bel.bake_input"
    bl_label = "Bake input to UV"
    bl_description = "Use Cycles to bake this input into a packed map on a material copy"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, ctx):
        from .live import studio

        c = ctx.scene.bel
        try:
            baked = bake_map(ctx, ctx.active_object, c.bake_channel, int(c.bake_size))
            self.report({"INFO"}, "Baked " + baked.name)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        studio.cache.clear()
        studio.invalidate()
        return {"FINISHED"}


class Restore(bpy.types.Operator):
    bl_idname = "bel.restore_input"
    bl_label = "Restore previous material"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, ctx):
        from .live import studio

        obj = ctx.active_object
        current = getattr(obj, "active_material", None)
        if not current or not current.get("bel_previous"):
            return {"CANCELLED"}
        slot = obj.material_slots[obj.active_material_index]
        slot.material = current["bel_previous"]
        if (
            current.get("bel_link") == "DATA"
            and obj.data.materials[obj.active_material_index] == current["bel_previous"]
        ):
            slot.link = "DATA"
        studio.cache.clear()
        studio.invalidate()
        return {"FINISHED"}


def controls(box, c, ctx):
    box.prop(c, "baking", icon="TRIA_DOWN" if c.baking else "TRIA_RIGHT", emboss=False)
    if not c.baking:
        return
    o = ctx.active_object
    if not o or o.type != "MESH" or not o.active_material:
        box.label(text="Select a mesh with a material")
        return
    box.label(text=o.active_material.name, icon="MATERIAL")
    box.prop(c, "bake_channel")
    box.prop(c, "bake_size")
    box.operator("bel.bake_input", icon="IMAGE_DATA")
    if o.active_material.get("bel_previous"):
        box.operator("bel.restore_input", icon="LOOP_BACK")
