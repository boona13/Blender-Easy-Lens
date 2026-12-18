# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the original Star Circuit model and interaction in an empty scene."""

import bpy, math
from math import pi, sin, cos, radians as rad
from mathutils import Vector, Matrix
from . import logic_live


def create(s):
    coll = vs = faces = indices = None

    def color(h):
        return tuple(((int(h[i : i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (0, 2, 4)) + (1.0,)

    materials = []

    def mat(name, h, metal=0.1, rough=0.28, glow=0):
        m = bpy.data.materials.new(name)
        m.diffuse_color = color(h)
        m.metallic = metal
        m.roughness = rough
        m.use_nodes = True
        bs = m.node_tree.nodes.get("Principled BSDF")
        for k, v in [
            ("Base Color", m.diffuse_color),
            ("Metallic", metal),
            ("Roughness", rough),
            ("Emission Color", m.diffuse_color),
            ("Emission Strength", glow),
        ]:
            bs.inputs[k].default_value = v
        materials.append(m)
        return len(materials) - 1

    iv = mat("Porcelain", "FFF4DF", 0.08, 0.23)
    pearl = mat("Mother of pearl", "E1CFE0")
    ice = mat("Silver", "9C93BB", 0.48)
    ink = mat("Midnight lacquer", "150C2B", 0.36)
    red = mat("Vermilion", "D91237", 0.3, 0.22)
    pink = mat("Flame", "FF3059", 0.1, 0.31, 0.28)
    g = mat("Brushed gold", "FFAD32", 0.65, 0.23)
    gl = mat("Sun edge", "FFDB73", 0.47, 0.17, 0.12)
    aqua = mat("Spirit light", "20FFE4", 0.1, 0.28, 1.25)
    lit = mat("Hot core", "E5FFFF", 0, 0.32, 1.5)
    rose = mat("Carmine", "8F003D", 0.26)
    navy = mat("Indigo", "362259", 0.2)
    ember = mat("Embers", "FF4E37", 0.05, 0.24, 0.85)

    def vec(x, y, z):
        return Vector((x, -z, y))

    def collection(name):
        nonlocal coll
        coll = bpy.data.collections.new(name)
        s.collection.children.link(coll)

    def start():
        nonlocal vs, faces, indices
        vs = []
        faces = []
        indices = []

    def face(points, m):
        if len(points) < 3:
            return
        faces.append(tuple(range(len(vs), len(vs) + len(points))))
        vs.extend(points)
        indices.append(m)

    def plate(points, m, peak=0.22, edge=None, thick=0.23, bevel=0.055, center=None):
        pts = [Vector(v) for v in points]
        n = len(pts)
        mid = Vector(center) if center else sum(pts, Vector()) / n
        if sum(pts[i].x * pts[(i + 1) % n].y - pts[i].y * pts[(i + 1) % n].x for i in range(n)) < 0:
            pts.reverse()
        inner = [p.lerp(mid, bevel) + Vector((0, 0, 0.07)) for p in pts]
        mid.z += peak + 0.075
        for i in range(n):
            a = pts[i - 1]
            b = pts[i]
            u = inner[i - 1]
            v = inner[i]
            t = Vector((0, 0, thick))
            face([u, v, mid], m[i % len(m)] if type(m) == list else m)
            if edge != None:
                face([a, b, v, u], edge)
            if thick > 0.01:
                face([a - t, b - t, b, a], ink if edge == None else edge)
        if thick > 0.01:
            face([j - Vector((0, 0, thick)) for j in reversed(pts)], ink)

    def tube(coords, r, m, count=6):
        rings = []
        for i, p in enumerate(coords):
            d = (Vector(coords[min(i + 1, len(coords) - 1)]) - Vector(coords[max(0, i - 1)])).normalized()
            a = d.cross(Vector((0, 0, 1)) if abs(d.z) < 0.89 else Vector((0, 1, 0))).normalized()
            b = d.cross(a)
            radius = r[i] if isinstance(r, list) else r
            ring = [
                Vector(p) + radius * (a * cos(j * 2 * pi / count) + b * sin(j * 2 * pi / count))
                for j in range(count)
            ]
            if rings:
                last = rings[-1]
                for j in range(count):
                    face([last[j - 1], last[j], ring[j], ring[j - 1]], m)
            rings.append(ring)

    def gem(x, y, z, w, h, m, depth=0.28):
        plate(
            [(x - w, y, z), (x, y + h, z), (x + w, y, z), (x, y - h, z)],
            m,
            depth,
            g if m != g else gl,
            0.06,
            0.14,
        )

    def sphere(x, y, z, r, m, n=10):
        for i in range(6):

            def at(k, j):
                a = pi * (k / 6 - 0.5)
                b = j * 2 * pi / n
                return (x + r * cos(b) * cos(a), y + r * sin(a), z + r * sin(b) * cos(a))

            for j in range(n):
                face([at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)], m)

    pieces = []

    def finish(name, origin=None, occlude=False):
        data = bpy.data.meshes.new(name)
        cen = vec(*origin) if origin else sum((vec(*v) for v in vs), Vector()) / len(vs)
        data.from_pydata([vec(*v) - cen for v in vs], [], faces)
        for k in sorted(set(indices)):
            data.materials.append(materials[k])
        slots = sorted(set(indices))
        for p, k in zip(data.polygons, indices):
            p.material_index = slots.index(k)
        data.update()
        o = bpy.data.objects.new(name, data)
        coll.objects.link(o)
        o.location = cen
        if occlude:
            o["bel_occluder"] = True
            o.display_type = "WIRE"
            o.hide_render = True
        pieces.append(o)
        start()
        return o

    start()
    collection("00  •  Head depth")
    last = []
    rows = [
        (-1.35, 0.28, 8.55, 8.45),
        (-1, 2.45, 9.1, 6.7),
        (0.1, 4, 9.2, 3.5),
        (1.85, 5.65, 9.17, -1),
        (3.3, 6.6, 9, -4.6),
        (5, 7.16, 8.9, -7.8),
        (6.8, 7.62, 8.9, -9.12),
        (8.5, 7.82, 8.8, -9.8),
        (10, 8, 8.94, -10.2),
        (11.6, 8.07, 9.42, -10.4),
        (13.53, 8.2, 9.45, -10.38),
        (15.5, 8.28, 9.25, -9.9),
        (17.72, 7.84, 8.56, -9.21),
        (19.5, 7.05, 7.29, -8.15),
        (21.2, 5.55, 5.44, -6.34),
        (22.3, 3.63, 3.52, -4.23),
        (23.2, 0.4, 0.1, -0.6),
    ]
    for i, (y, x, z, b) in enumerate(rows):
        ring = []
        for j in range(28):
            a = 2 * pi * j / 28
            u = x * sin(a)
            f = cos(a)
            d = (b + z) / 2 + (z - b) / 2 * (f**0.83 if f > 0 else f)
            if f > 0:
                d += 1.04 * math.exp(-u * u / 1.88 - (y - 6.9) ** 2 / 5.7)
            ring.append((u, y, d))
        if i:
            for j in range(28):
                face([last[j - 1], last[j], ring[j], ring[j - 1]], navy)
        last = ring
    occ = finish("Head • Depth only", (0, 0, 0), True)
    occ.show_wire = True
    purple = mat("Ultraviolet", "6925EE", 0.44, 0.23, 0.12)
    lemon = mat("Solar yellow", "FFF025", 0.28, 0.26, 0.46)
    mint = mat("Laser mint", "04D8FB", 0.3, 0.25, 0.54)
    blush = mat("Hyper pink", "FF147D", 0.3, 0.25, 0.4)
    collection("01   Orbit frames")

    def star(x, y, z, r, t, m, e, depth=0.4, points=5):
        a = []
        for j in range(points * 2):
            rad = r * (0.49 if j % 2 else 1)
            u = j * pi / points + t
            a.append((x + rad * sin(u), y + rad * cos(u), z))
        plate(a, m, depth, e, 0.2, 0.12)

    for sign in (-1, 1):

        def side(a):
            return [(sign * x, y, z) for x, y, z in a]

        rim = side(
            [
                (1, 10.9, 10.68),
                (1.35, 8.15, 10.65),
                (2.4, 7.12, 10.56),
                (5.3, 7.32, 9.98),
                (6.6, 8.42, 9.46),
                (7.8, 11.72, 8.48),
                (3.88, 11.44, 10.19),
            ]
        )
        for z, m, r in [(0, ink, 0.58), (0.26, purple, 0.47), (0.62, mint, 0.135)]:
            tube([(x, y, d + z) for x, y, d in rim + [rim[0]]], r, m, 8)
        tube(side([(7.1, 10, 9), (8.35, 10, 6.2), (8.71, 9.8, -0.9), (8.4, 7.3, -4.3)]), 0.44, ink, 8)
        star(sign * 7.4, 10.53, 9.8, 1.5, sign * 0.3, lemon, g)
        finish("Orbit   " + ("L" if sign < 0 else "R"))
    tube([(-1.1, 10.1, 10.95), (0, 10.45, 11.24), (1.1, 10.1, 10.95)], 0.32, purple, 8)
    finish("Bridge")
    collection("02   Star power")
    power = coll
    for sign in (-1, 1):
        # Daylight shutters and large faceted star highlights
        plate(
            side(
                [
                    (0.96, 10.9, 10.7),
                    (1.35, 8.15, 10.65),
                    (2.4, 7.12, 10.56),
                    (5.3, 7.32, 9.98),
                    (6.6, 8.42, 9.46),
                    (7.8, 11.72, 8.48),
                    (3.88, 11.44, 10.19),
                ]
            ),
            [navy, ink, ink, navy, navy, purple, navy],
            0.22,
            purple,
        )
        star(sign * 3.83, 9.43, 11.36, 1.92, sign * 0.2, [gl, lemon, lemon, g], lemon, 0.32)
        star(sign * 5.57, 10.38, 11.52, 0.51, 0.31, aqua, iv, 0.12, 4)
        finish("Starlight " + ("L" if sign < 0 else "R"))
        for h in range(3):
            y = 11.1 - h * 1.34
            plate(
                side(
                    [
                        (6.89, y, 8.85),
                        (11.38 - h * 0.43, y + 3.7 - 0.97 * h, 7.2),
                        (10.36 - h * 0.56, y + 1.15 - 0.61 * h, 7.2),
                        (7.02, y - 0.9, 8.82),
                    ]
                ),
                [blush, purple, mint][h],
                0.33,
                ink,
                0.22,
                0.14,
            )
        finish("Comet fins " + ("L" if sign < 0 else "R"))
        for x, y, d, r, t, m in [
            (10, 18, 5, 1.63, 0.27, lemon),
            (13, 5.9, 4, 1.44, 0.31, blush),
            (9, 4, 7, 0.62, 0.18, mint),
            (14, 15, 6, 0.74, 0.11, aqua),
            (5.5, 20.7, 6, 0.86, 0.42, blush),
        ]:
            star(sign * x, y, d, r, sign * t, m, ink, r * 0.24, 4 if r < 1 else 5)
        finish("Sparks " + ("L" if sign < 0 else "R"))
    # Crown band
    p = [
        (-8.2, 16, 5),
        (-6.22, 15.38, 8.48),
        (-3.33, 14.82, 9.76),
        (0, 14.62, 10.17),
        (3.33, 14.82, 9.76),
        (6.22, 15.38, 8.48),
        (8.2, 16, 5),
    ]
    tube(p, 0.69, ink, 10)
    tube([(x, y, z + 0.42) for x, y, z in p], 0.48, lemon, 8)
    tube([(x, y - 0.62, z + 0.45) for x, y, z in p], 0.15, blush, 6)
    for sign in (-1, 1):
        plate(
            side(
                [
                    (0, 14.79, 10),
                    (4.4, 15, 9.25),
                    (7.9, 16.03, 5.72),
                    (9.14, 20.37, 5.06),
                    (5.01, 17.28, 8.6),
                    (4.48, 19.57, 8.35),
                    (2.04, 16.83, 9.8),
                    (0, 19, 10),
                ]
            ),
            [g, lemon, gl, g, g, gl, lemon],
            0.55,
            ink,
            0.4,
            0.1,
        )
        star(sign * 8.93, 20.46, 5.17, 0.76, 0.15, mint, ink, 0.14, 4)
    star(0, 17.43, 11.22, 3.95, 0, [lemon, g, gl], ink, 0.68)
    star(0, 17.43, 12.15, 2.37, 0, blush, rose, 0.35)
    star(0, 17.43, 12.67, 1.14, 0, lit, iv, 0.19, 4)
    finish("Supernova")
    cfg = s.bel
    cfg.title = "Star Circuit"
    cfg.mode = "WEAR"
    cfg.driver = "EDIT"
    cfg.action = "PAUSE"
    cfg.animate = False
    cfg.hand = False
    cfg.hand_occlusion = False
    cfg.trigger = "TAP"
    cfg.clip = "local-sample"
    cfg.pbr = True
    cfg.bloom = 0.23
    cfg.antialias = True
    cfg.depth = True
    tree = logic_live.starter(cfg, "GAME", power)
    tree.name = "Star Circuit"
    cfg.snap_hud = True
    cfg.snap_hint = "TAP OR OPEN YOUR MOUTH"
    cfg.preview = False
    return pieces
