# SPDX-License-Identifier: GPL-3.0-or-later
"""Body poses, independently addressable performer slots and silhouette depth for the dock."""

import base64
import numpy as np
from mathutils import Matrix, Vector, Euler

W, H = 450, 800
COLORS = {"A": (0.31, 1.0, 0.82, 1.0), "B": (1.0, 0.36, 0.69, 1.0)}
PEOPLE = [
    ("A", "A", "First track"),
    ("B", "B", "Second track"),
    ("BOTH", "Both", "Instance on each visible person"),
]
NAMES = [
    "Nose",
    "Left eye inner",
    "Left eye",
    "Left eye outer",
    "Right eye inner",
    "Right eye",
    "Right eye outer",
    "Left ear",
    "Right ear",
    "Mouth left",
    "Mouth right",
] + [
    f"{side} {joint}"
    for joint in (
        "shoulder",
        "elbow",
        "wrist",
        "pinky",
        "index",
        "thumb",
        "hip",
        "knee",
        "ankle",
        "heel",
        "toe",
    )
    for side in ("Left", "Right")
]
CENTERS = {
    "CHEST": ("Chest", (11, 12, 23, 24), (0.38, 0.38, 0.12, 0.12)),
    "SHOULDERS": ("Shoulder center", (11, 12), (0.5, 0.5)),
    "HIPS": ("Hip center", (23, 24), (0.5, 0.5)),
    "HEAD": ("Head center", (7, 8), (0.5, 0.5)),
    "HANDS": ("Between wrists", (15, 16), (0.5, 0.5)),
}
JOINTS = [(k, n, n) for k, (n, _, _) in CENTERS.items()] + [(str(i), n, n) for i, n in enumerate(NAMES)]
DIRECTIONS = [
    ("TORSO", "Torso", "Follow the shoulder line"),
    ("TILT", "3D tilt", "Estimate body yaw and pitch"),
    ("BONE", "Limb", "Align Rig +Y to the limb in screen space"),
    ("SCREEN", "Screen", "Stay upright"),
]
CUES = [
    ("ALL", "Always", "Show whenever tracked"),
    ("HIGH", "Hands up", "Both wrists above shoulders"),
    ("WIDE", "Arms out", "Both arms spread"),
    ("LEFT", "Left up", "Left wrist above shoulder"),
    ("RIGHT", "Right up", "Right wrist above shoulder"),
]
EDGES = [
    (0, 2),
    (0, 5),
    (2, 7),
    (5, 8),
    (11, 12),
    (11, 23),
    (12, 24),
    (23, 24),
    (11, 13),
    (13, 15),
    (12, 14),
    (14, 16),
    (23, 25),
    (25, 27),
    (24, 26),
    (26, 28),
    (27, 29),
    (29, 31),
    (27, 31),
    (28, 30),
    (30, 32),
    (28, 32),
    (15, 19),
    (16, 20),
]


def unpack(items):
    if not isinstance(items, list) or len(items) > 2:
        raise ValueError("Invalid body count")
    keys = set()
    for entry in items:
        slot = entry["slot"]
        if slot not in COLORS or slot in keys:
            raise ValueError("Invalid person slot")
        keys.add(slot)
        p = np.asarray(entry["p"], dtype="f")
        if (
            p.shape != (33, 4)
            or not np.isfinite(p).all()
            or abs(p).max() > 15000
            or p[:, 3].min() < 0
            or p[:, 3].max() > 1
            or not 0.3 <= entry["unit"] <= 60
        ):
            raise ValueError("Invalid pose data")
        if len(entry.get("mask", "")) > 160000:
            raise ValueError("Invalid silhouette size")
        mask = np.frombuffer(base64.b64decode(entry.get("mask", ""), validate=True), "<u2").reshape(-1, 3)
        if len(mask) and ((mask[:, 0] >= mask[:, 1]).any() or mask[:, 1].max() > W or mask[:, 2].max() >= H):
            raise ValueError("Invalid silhouette data")
        if "face" in entry:
            face = entry["face"]
            if len(face) != 36 or not all(isinstance(x, (int, float)) and abs(x) < 100000 for x in face):
                raise ValueError("Invalid face pose")
        if "mesh" in entry:
            if len(entry["mesh"]) != 3744:
                raise ValueError("Invalid face mesh")
            entry["mesh"] = (
                np.frombuffer(base64.b64decode(entry["mesh"], validate=True), "<i2")
                .reshape(468, 3)
                .astype("f")
                * 0.25
            )
        entry.update(p=p, mask=mask)
    return items


def selected(people, slot):
    return [p for p in people if slot == "BOTH" or p["slot"] == slot]


def visible(p, threshold):
    return (p[:, 3] >= threshold) & (p[:, 0] >= 0) & (p[:, 0] < W) & (p[:, 1] >= 0) & (p[:, 1] < H)


def cue(person, condition, threshold):
    if condition == "ALL":
        return True
    p = person["p"]
    ok = visible(p, threshold)
    u = person["unit"]
    high = [ok[j] and ok[j + 4] and p[j + 4, 1] > p[j, 1] + 4 * u for j in (11, 12)]
    if condition == "HIGH":
        return all(high)
    if condition == "LEFT":
        return high[0]
    if condition == "RIGHT":
        return high[1]
    return (
        ok[[11, 12, 15, 16]].all() and abs(p[15, 0] - p[16, 0]) > 98 * u and abs(p[15, 1] - p[16, 1]) < 30 * u
    )


def point(person, key, threshold):
    p = person["p"]
    ok = visible(p, threshold)
    if key in CENTERS:
        _, ids, weights = CENTERS[key]
        if not ok[list(ids)].all():
            return
        return np.dot(weights, p[list(ids), :3])
    i = int(key)
    if ok[i]:
        return p[i, :3]


def pose(person, c, focal, threshold):
    p = person["p"]
    key = c.body_point
    if not cue(person, c.body_when, threshold):
        return
    pivot = point(person, key, threshold)
    if pivot is None:
        return
    u = person["unit"]
    x, y, z = pivot
    depth = max(6, focal / u - float(z))
    center = Matrix.Translation(((x - 225) * depth / focal, (y - 400) * depth / focal, -depth))
    if c.body_follow == "SCREEN":
        return center
    ok = visible(p, threshold)

    def direction(a, b):
        x, y, z = p[a, :3] - p[b, :3]
        return Vector((x / u, y / u, z))

    if c.body_follow == "BONE" and key.isdigit() and int(key) >= 13:
        j = int(key)
        if j <= 16 or 25 <= j <= 28:
            base = j - 2
        elif j <= 22:
            base = 15 if j % 2 else 16
        elif j <= 24:
            base = j - 12
        else:
            base = 27 if j % 2 else 28
        if not ok[base]:
            return
        up = direction(j, base)
        up.z = 0
        if up.length < 0.3:
            return
        up.normalize()
        side = Vector((up.y, -up.x, 0))
        normal = Vector((0, 0, 1))
    else:
        if not ok[11] or not ok[12]:
            return
        side = direction(11, 12)
        if side.x < 0:
            side.negate()
        if c.body_follow != "TILT":
            side.z = 0
        if side.length < 0.5:
            return
        side.normalize()
        if c.body_follow == "TILT" and ok[23] and ok[24]:
            up = direction(11, 23) + direction(12, 24)
            normal = side.cross(up)
            if normal.length < 0.1:
                return
            normal.normalize()
            if normal.z < 0:
                normal.negate()
        else:
            side.z = 0
            if side.length < 0.05:
                return
            side.normalize()
            normal = Vector((0, 0, 1))
        up = normal.cross(side).normalized()
    return center @ Matrix((side, up, normal)).transposed().to_4x4()


def surface(person, focal, front, offset):
    spans = person["mask"]
    if not len(spans):
        return
    a, b, y = spans.astype("f").T
    x = np.stack((a, b, b, a), axis=1) - 225
    y = np.stack((y, y, y + 1, y + 1), axis=1) - 400
    # A flat depth proxy per silhouette. Mesh attachments still have true relative Z.
    z = 1.15 if front else max(2, focal / person["unit"] - offset)
    quad = np.stack((x * z / focal, y * z / focal, np.full_like(x, -z)), axis=2)
    return quad[:, [0, 1, 2, 0, 2, 3], :].reshape(-1, 3)


def guides(items, c, x, y, w, h):
    import gpu, blf
    from gpu_extras.batch import batch_for_shader

    ink = (0.038, 0.025, 0.092, 1.0)
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")

    def draw(verts, color):
        if not len(verts):
            return
        xy = verts.reshape(-1, 2) * [w / W, h / H] + [x, y]
        shader.bind()
        shader.uniform_float("color", color)
        batch_for_shader(shader, "TRIS", {"pos": xy.astype("f")}).draw(shader)

    def dots(pts, r, color):
        a = np.linspace(0, 6.2831853, 13)
        circle = np.column_stack((np.cos(a), np.sin(a))) * r
        disc = np.stack((circle[:-1], circle[1:], circle[:-1] * 0), axis=1).reshape(-1, 2)
        draw(pts[:, None, :2] + disc, color)

    for person in items:
        p = person["p"]
        valid = visible(p, c.body_min)
        valid &= (p[:, 0] > 5) & (p[:, 0] < 445) & (p[:, 1] > 5) & (p[:, 1] < 795)
        color = COLORS[person["slot"]]
        if c.body_view == "BONES":
            edges = np.array(EDGES)
            a, b = p[edges[valid[edges].all(1)], :2].transpose(1, 0, 2)
            delta = a - b
            side = delta[:, ::-1] * [-1, 1] / np.maximum(0.1, np.linalg.norm(delta, axis=1, keepdims=True))
            for r, col in ((2.9, ink), (1.54, color)):
                v = side * r
                draw(np.stack([a - v, a + v, b + v, a - v, b + v, b - v], axis=1), col)
            dots(p[valid], 4.9, ink)
            dots(p[valid], 3.3, color)
            focus = point(person, c.body_point, c.body_min)
            if focus is not None:
                dots(focus[None, :], 5.8, (1, 0.85, 0.21, 1))
        if not valid.any():
            continue
        tx = np.clip(p[11:13, 0].mean(), 21, 429)
        ty = np.clip(p[valid, 1].max() + 26, 25, 774)
        dots(np.array([[tx, ty]]), 16, ink)
        dots(np.array([[tx, ty]]), 13, color)
        blf.size(0, max(9, int(17 * w / W)))
        blf.color(0, *ink)
        key = person["slot"]
        dx, dy = blf.dimensions(0, key)
        blf.position(0, x + tx * w / W - dx * 0.5, y + ty * h / H - dy * 0.5, 0)
        blf.draw(0, key)
