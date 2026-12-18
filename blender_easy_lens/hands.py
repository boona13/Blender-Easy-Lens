# SPDX-License-Identifier: GPL-3.0-or-later
"""Landmark poses and a depth-only triangle surface for the live preview."""

import numpy as np, base64
from mathutils import Matrix, Vector

W, H = 450, 800
JOINTS = (
    "Wrist",
    "Thumb base",
    "Thumb MCP",
    "Thumb IP",
    "Thumb tip",
    "Index MCP",
    "Index PIP",
    "Index DIP",
    "Index tip",
    "Middle MCP",
    "Middle PIP",
    "Middle DIP",
    "Middle tip",
    "Ring MCP",
    "Ring PIP",
    "Ring DIP",
    "Ring tip",
    "Pinky MCP",
    "Pinky PIP",
    "Pinky DIP",
    "Pinky tip",
)
BONES = [(0, 1), (0, 5), (0, 17), (5, 9), (9, 13), (13, 17)] + [
    (i, i + 1) for j in (1, 5, 9, 13, 17) for i in range(j, j + 3)
]


def unpack(items):
    if not isinstance(items, list) or len(items) > 2:
        raise ValueError("Invalid hand count")
    for item in items:
        pts = np.asarray(item["p"], np.float32)
        if (
            pts.shape != (21, 3)
            or not np.isfinite(pts).all()
            or abs(pts).max() > 2400
            or not 1 <= item["unit"] <= 60
            or item["side"] not in ("Left", "Right")
        ):
            raise ValueError("Invalid hand landmarks")
        if len(item["runs"]) > 750000:
            raise ValueError("Hand surface is too large")
        spans = np.frombuffer(base64.b64decode(item["runs"], validate=True), "<i2").reshape(-1, 5)
        if len(spans) and (
            spans[:, 0].min() < 0
            or spans[:, 1].max() > W
            or (spans[:, 0] >= spans[:, 1]).any()
            or spans[:, 2].min() < 0
            or spans[:, 2].max() >= H
            or np.abs(spans[:, 3:].astype("i")).max() > 2600
        ):
            raise ValueError("Invalid hand surface")
        item.update(p=pts, runs=spans, gesture=gesture(pts, item["unit"]))
    return items


def gesture(p, scale):
    def d(i, j=0):
        return np.linalg.norm(p[i] - p[j])

    extended = [d(i + 3) > d(i + 1) * 1.10 and d(i + 3, i) > d(i + 1, i) * 1.52 for i in (5, 9, 13, 17)]
    if d(4, 8) < 2.65 * scale and d(8) > scale * 8:
        return "Pinch"
    if sum(extended) == 4 and d(4, 5) > 3.7 * scale:
        return "Palm"
    if sum(extended) == 0:
        return "Fist"
    if sum(extended) == 1 and extended[0]:
        return "Point"
    return "Tracking"


def choose(items, side):
    return next((h for h in items if side == "AUTO" or h["side"] == side), None)


def pivot(h, c):
    p = h["p"]
    if c.joint == "PALM":
        return 0.45 * p[0] + 0.55 * p[[5, 9, 13, 17]].mean(0)
    return p[int(c.joint)]


def pose(h, c, focal):
    if not h:
        return None
    p = h["p"]
    unit = h["unit"]
    x, y, z = pivot(h, c)
    depth = max(3, (focal - z) / unit)
    center = Vector(((x - W * 0.5) * depth / focal, (y - H * 0.5) * depth / focal, -depth))
    up = Vector(p[9] - p[0])
    if c.orient == "BONE" and c.joint not in ("PALM", "0"):
        i = int(c.joint)
        up = Vector(p[i] - p[0 if i in (1, 5, 9, 13, 17) else i - 1])
    if c.orient == "SCREEN":
        up = Vector((0, 1, 0))
    up.z = 0
    if up.length < 0.001:
        up = Vector((0, 1, 0))
    up.normalize()
    right = Vector((up.y, -up.x, 0))
    normal = Vector((0, 0, 1))
    if c.orient == "TILT":
        normal = Vector(p[5] - p[17]).cross(Vector(p[9] - p[0]))
        if normal.z < 0:
            normal.negate()
        if normal.length < 0.001:
            normal = Vector((0, 0, 1))
        normal.normalize()
        normal.z = max(0.32, normal.z)
        normal.normalize()
        right = up.cross(normal).normalized()
        up = normal.cross(right).normalized()
    return Matrix.Translation(center) @ Matrix((right, up, normal)).transposed().to_4x4()


def surface(h, focal, c):
    spans = h["runs"]
    if not len(spans):
        return None
    a, b, y, za, zb = spans.astype("f").T
    # Pixel edges are already in the bottom-up space used by the GPU.
    x = np.stack([a, b, b, a], axis=1) - W * 0.5
    y = np.stack([y, y, y + 1, y + 1], axis=1) - H * 0.5
    z = np.stack([za, zb, zb, za], axis=1)
    depth = np.maximum(1.25, (focal - z) / h["unit"] - c.occlusion_bias)
    if c.occlusion_mode == "FRONT":
        depth.fill(1.2)
    coords = np.stack([x * depth / focal, y * depth / focal, -depth], axis=2)
    return coords[:, [0, 1, 2, 0, 2, 3], :].reshape(-1, 3)


def guides(items, c, x, y, w, h):
    import gpu
    from gpu_extras.batch import batch_for_shader

    def draw(pts, color):
        if not len(pts):
            return
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        xy = pts[:, :2] * [w / W, h / H] + [x, y]
        shader.bind()
        shader.uniform_float("color", color)
        batch_for_shader(shader, "TRIS", {"pos": xy.astype("f")}).draw(shader)

    def dots(pts, r, col):
        ang = np.linspace(0, 2 * np.pi, 13)
        tip = np.column_stack((np.cos(ang), np.sin(ang))) * r
        disc = np.stack([tip[:-1], tip[1:], tip[:-1] * 0], axis=1).reshape(-1, 2)
        draw((pts[:, None, :2] + disc).reshape(-1, 2), col)

    for hand in items:
        p = hand["p"]
        ink = (0.04, 0.035, 0.1, 1)
        mint = (0.28, 1, 0.77, 1)
        pink = (1, 0.38, 0.65, 1)
        a, b = p[np.array(BONES), :2].transpose(1, 0, 2)
        delta = a - b
        side = delta[:, ::-1] * [-1, 1] / np.maximum(0.1, np.linalg.norm(delta, axis=1, keepdims=True))
        for r, color in [(2.4, ink), (1.3, mint)]:
            v = side * r
            draw(np.stack([a - v, a + v, b + v, a - v, b + v, b - v], axis=1).reshape(-1, 2), color)
        dots(p, 4.6, ink)
        dots(p, 3.2, mint)
        dots(p[[4, 8, 12, 16, 20]], 3.4, pink)
        if hand is choose(items, c.which_hand):
            center = pivot(hand, c)[None, :]
            dots(center, 7, ink)
            dots(center, 5.5, (1, 0.85, 0.25, 1))
            dots(center, 2.3, ink)


def span(items, focal):
    """Midpoint, roll and relative scale from two visible palms. One means 24 cm."""
    import math

    if len(items) != 2:
        return None
    centers = sorted(
        [(h["p"][[0, 5, 9, 13, 17], :2].mean(0), h["unit"]) for h in items], key=lambda p: p[0][0]
    )
    (a, u), (b, v) = centers
    x, y = (a + b) * 0.5
    z = 2 * focal / (u + v)
    dx, dy = b - a
    scale = min(4.0, max(0.1, math.hypot(dx, dy) * z / (24 * focal)))
    return (
        Matrix.Translation(((x - W / 2) * z / focal, (y - H / 2) * z / focal, -z))
        @ Matrix.Rotation(math.atan2(dy, dx), 4, "Z")
        @ Matrix.Scale(scale, 4)
    )
