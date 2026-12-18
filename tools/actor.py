# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the sample portrait in a clean Blender process. Run in an empty build folder."""

import bpy, math, json
from math import cos, sin, pi
from pathlib import Path
from mathutils import Matrix, Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 3
scene.cycles.max_bounces = 2
scene.cycles.use_denoising = True
scene.render.resolution_percentage = 100
scene.render.resolution_x = 270
scene.render.resolution_y = 480
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.world = bpy.data.worlds.new("Dusk")
scene.world.color = (0.28, 0.31, 0.49)


def xyz(x, y, z):
    return Vector((x, -z, y))


def mat(name, color, rough=0.58):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1)
    m.use_nodes = True
    p = m.node_tree.nodes.get("Principled BSDF")
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = rough
    return m


skin = mat("Toffee", (0.53, 0.206, 0.112))
ear = mat("Inner ear", (0.29, 0.075, 0.048))
ink = mat("Espresso", (0.023, 0.011, 0.023))
hair = mat("Curls", (0.038, 0.018, 0.026))
eye = mat("Eye", (0.90, 0.88, 0.77))
iris = mat("Hazel", (0.12, 0.043, 0.011), 0.3)
pupil = mat("Pupil", (0.006, 0.003, 0.008), 0.24)
lip = mat("Lip", (0.29, 0.054, 0.043))
mouth = mat("Mouth", (0.058, 0.003, 0.011))
yellow = mat("Jacket", (1.0, 0.46, 0.016))
rib = mat("Trim", (0.93, 0.19, 0.012))
bg = mat("Mint", (0.065, 0.61, 0.54))
rig = bpy.data.objects.new("Head", None)
scene.collection.objects.link(rig)


def ball(pos, size, m, parent=True, tilt=0):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=20)
    ob = bpy.context.object
    if parent:
        ob.parent = rig
    ob.location = xyz(*pos)
    ob.scale = xyz(size[0], size[1], -size[2])
    ob.rotation_euler[1] = tilt
    ob.data.materials.append(m)
    for p in ob.data.polygons:
        p.use_smooth = True
    return ob


ball((0, 11, 0), (8, 10.1, 8.6), skin)
ball((0, 5, 1.93), (6.34, 6.3, 6.36), hair)
ball((0, 7.55, 3), (6.75, 6.38, 5.86), skin)
ball((0, 3.22, 7.74), (3.1, 2.27, 0.82), skin)
ball((0, 7.46, 8.71), (1.48, 1.21, 1.38), skin)
ball((0, 6.1, 8.07), (1.03, 2.8, 1.05), skin)
ball((0, 16.92, -1), (8.55, 6.6, 8.42), ink)
for j in range(12):
    a = (j / 11 - 0.5) * 2.95
    ball(
        (7.4 * sin(a), 16.78 + 1.95 * cos(a) + 0.6 * sin(j * 4), 6.05 * cos(a)),
        (1.8 + sin(j) ** 2, 2.32, 2.18),
        hair if j % 3 else ink,
    )
for j in range(7):
    ball(
        ((j - 3) * 1.99, 21.8 - 0.16 * (j - 3) ** 2, 1.33 + sin(j)),
        (2.53, 2.01 + 0.5 * sin(7 * j), 3.29),
        hair,
    )
lids = []
brows = []
for sign in (-1, 1):
    ball((7.84 * sign, 8.45, 0), (1.86, 2.67, 1.34), skin)
    ball((8.25 * sign, 8.55, 1), (1.05, 1.74, 0.45), ear)
    ball((7.28 * sign, 13.23, 1.85), (0.77, 3.16, 2.21), ink)
    for z, m, size in [
        (7.79, eye, (2.19, 1.68, 1.26)),
        (8.8, iris, (1.005, 1.09, 0.33)),
        (9.02, pupil, (0.7, 0.81, 0.19)),
    ]:
        lids.append(ball((sign * 3.38, 9.37, z), size, m))
    lids.append(ball((sign * 3.38 - 0.24, 9.72, 9.21), (0.21, 0.24, 0.08), eye))
    brows.append(ball((sign * 3.48, 12.53, 7.78), (2.43, 0.52, 0.57), ink, tilt=sign * 0.07))
    ball((1.08 * sign, 5.33, 8.84), (1.55, 0.51, 0.52), hair, tilt=sign * 0.235)
    ball((sign * 6.52, 5.11, 3.25), (1.18, 4.16, 2.06), hair, tilt=sign * 0.23)
    ball((sign * 13.5, -16, 0), (6.2, 10.9, 5.7), yellow, False, -sign * 0.32)
    ball((sign * 6.3, -3.79, 0), (6.47, 4.37, 6.27), yellow, False, sign * -0.37)
ball((0, -17.4, 0), (14.8, 15.66, 8.1), yellow, False)
ball((0, -2.34, 0), (4.28, 5.13, 4.39), skin, False)
ball((0, -4.97, 0), (6.2, 2.4, 6.65), rib, False)
ball((0, 9, -41), (78, 95, 3.4), bg, False)
lower = ball((0, 3.5, 8.43), (1.82, 0.58, 0.42), lip)
gap = ball((0, 4, 8.53), (1.89, 0.65, 0.49), mouth)
teeth = ball((0, 4.1, 8.96), (1.49, 0.29, 0.12), eye)
base = [o.scale.copy() for o in lids]
bpy.ops.object.camera_add(location=xyz(0, 9.3, 69.6), rotation=(pi / 2, 0, 0))
cam = scene.camera = bpy.context.object
cam.data.sensor_fit = "HORIZONTAL"
cam.data.sensor_width = 36
cam.data.lens = 810 / 450 * 36
for pos, en, r, col in [
    ((-25, 37, 29), 32500, 29, (1, 0.92, 0.81)),
    ((26, 21, 21), 13000, 26, (0.69, 0.83, 1)),
    ((4, 35, -20), 44500, 21, (1, 0.73, 0.49)),
]:
    bpy.ops.object.light_add(type="AREA", location=xyz(*pos))
    ob = bpy.context.object
    ob.data.energy = en
    ob.data.shape = "DISK"
    ob.data.size = r
    ob.data.color = col
    ob.rotation_euler = (xyz(0, 9, 0) - ob.location).to_track_quat("-Z", "Y").to_euler()
track = []
for f in range(96):
    t = 2 * pi * f / 96
    opening = max(0, cos(t - 2.64)) ** 8
    eye_close = 1 - 0.92 * max(0, cos(t - 4.5)) ** 120
    for o, b in zip(lids, base):
        o.scale.z = b.z * eye_close
        o.location.z = 9.37 + (0.35 * eye_close if b.x < 0.3 else 0)
    for o in brows:
        o.location.z = 12.54 + 0.84 * opening
    lower.location.z = 3.81 - opening * 1.42
    gap.scale.z = 0.29 + opening * 0.94
    gap.location.z = 4.28 - 0.68 * opening
    teeth.scale.z = 0.086 + opening * 0.17
    rot = (
        Matrix.Rotation(0.23 * sin(t), 3, "Y")
        @ Matrix.Rotation(0.048 * sin(2 * t), 3, "Z")
        @ Matrix.Rotation(0.045 * cos(t), 3, "X")
    )
    trans = Vector((0.7 * sin(t), 0.44 * cos(2 * t), 0))
    C = Matrix.Rotation(-pi / 2, 3, "X")
    rig.rotation_euler = (C.inverted() @ rot @ C).to_euler()
    rig.location = C.inverted() @ trans
    mid = rot @ Vector((0, 9.3, 7.6)) + trans
    sc = 810 / (69.6 - mid.z)
    row = [
        225 + mid.x * sc,
        400 + (mid.y - 9.3) * sc,
        sc,
        *[a for b in rot for a in b],
        opening,
        0.3 + 0.28 * cos(t),
        opening * 0.75,
    ]
    for x, y, z in [
        (-3.38, 9.37, 8.9),
        (3.38, 9.37, 8.9),
        (0, 7.5, 10),
        (-8, 8.55, 1),
        (8, 8.55, 1),
        (0, 10.4, 8.7),
        (0, 0, 6.8),
    ]:
        v = rot @ Vector((x, y, z)) + trans
        k = 810 / (69.6 - v.z)
        row.extend((225 + v.x * k, 400 + (v.y - 9.3) * k, (v.z - mid.z) * sc))
    track.append([round(v, 6) for v in row])
    scene.render.filepath = str(Path.cwd() / ("avatar-%03d.png" % f))
    bpy.ops.render.render(write_still=True)
Path("portrait.json").write_text(json.dumps(track, separators=(",", ":")))
