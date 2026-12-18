# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated tracking helper. All output coordinates are in preview pixels, Y up, Z toward viewer."""

import base64
import cv2
import mediapipe as mp
import numpy as np

W, H = 450, 800


def detector(model):
    vision = mp.tasks.vision
    return vision.HandLandmarker.create_from_options(
        vision.HandLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.55,
            min_hand_presence_confidence=0.60,
            min_tracking_confidence=0.42,
        )
    )


def reach(p):
    # Projected pixels per cm. Z is relative to wrist, never absolute camera depth.
    return np.clip(
        np.median(
            [
                np.linalg.norm(p[i] - p[j]) / s
                for i, j, s in ((0, 9, 9.9), (5, 17, 7.0), (0, 5, 10.1), (0, 13, 9.6), (0, 17, 8.9))
            ]
        ),
        1.0,
        60.0,
    )


def silhouette(p, unit, rgb):
    # Construct a trimap from anatomical radii. Learn foreground/background appearance
    # anew from the current hand, so there is no assumed skin color or saved image.
    points = p.copy()
    points[:, 1] = H - points[:, 1]
    margin = unit * 4.3
    x, y = np.maximum(np.floor(points[:, :2].min(0) - margin), 0).astype(int)
    right, bottom = np.minimum(np.ceil(points[:, :2].max(0) + margin), [W, H]).astype(int)
    if right <= x or bottom <= y:
        return ""
    img = rgb[y:bottom, x:right]
    q = points[:, :2] - [x, y]
    mask = np.zeros(img.shape[:2], np.uint8)
    zmap = np.zeros_like(mask, dtype=np.float32)
    axis = q[9] - q[0]
    axis /= max(1, np.linalg.norm(axis))
    side = np.array([-axis[1], axis[0]])
    base = q[0] - axis * unit * 2.9
    hull = cv2.convexHull(
        np.rint(
            np.vstack((q[[1, 2, 5, 9, 13, 17]], q[0] + side * unit * 2.05, q[0] - side * unit * 2.05))
        ).astype("i")
    )
    cv2.fillConvexPoly(mask, hull, 255)
    cv2.polylines(mask, [hull], True, 255, max(1, round(2.33 * unit)))
    cv2.fillConvexPoly(
        mask,
        np.rint(
            [
                q[0] + side * unit * 3.0,
                base + side * unit * 2.72,
                base - side * unit * 2.72,
                q[0] - side * unit * 3.0,
            ]
        ).astype("i"),
        255,
    )
    zmap[:] = p[[0, 1, 5, 9, 13, 17], 2].mean() + unit * 1.1
    for j, rad in zip((1, 5, 9, 13, 17), (1.22, 1.0, 1.0, 0.97, 0.85)):
        for i in range(j, j + 3):
            u, v = q[i], q[i + 1]
            a, b = (u + 0.5).astype(int), (v + 0.5).astype(int)
            diam = max(2, round(2 * unit * rad * (1.16 - 0.105 * (i - j))))
            cv2.line(mask, a, b, 255, diam)
            cv2.line(
                zmap, a, b, float((p[i, 2] + p[i + 1, 2]) * 0.5 + unit * rad), diam + max(2, round(unit))
            )
    # Snap uncertain boundary pixels to local color edges. Keep the skeleton as
    # a fallback when the foreground has the same appearance as its surroundings.
    sigma = max(1, unit * 0.44)
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 3) - cv2.distanceTransform(255 - mask, cv2.DIST_L2, 3)
    inner = dist > unit * 0.47
    outer = dist < -unit * 0.64
    if inner.sum() > 16 and outer.sum() > 16:

        def average(region):
            f = region.astype("f")
            blurred = cv2.GaussianBlur(f, (0, 0), max(1.3, unit * 0.98))
            means = cv2.GaussianBlur(img * f[:, :, None], (0, 0), max(1.3, unit * 0.98))
            return means / np.maximum(blurred[:, :, None], 0.00001), blurred

        fg, a = average(inner)
        bg, b = average(outer)
        delta = fg - bg
        power = np.sum(delta * delta, axis=2)
        score = np.sum((img - 0.5 * (fg + bg)) * delta, axis=2) / (125 + power)
        weight = np.minimum(1, np.minimum(a, b) * 20)
        shift = np.clip(score * 1.85, -1, 1) * weight * unit * 0.83
        signed = cv2.GaussianBlur(dist + shift, (0, 0), max(0.5, unit * 0.085))
        # Keep the end of the wrist smooth and reject disconnected edge noise.
        dy, dx = np.ogrid[: mask.shape[0], : mask.shape[1]]
        wrist = (dx - q[0, 0]) * axis[0] + (dy - q[0, 1]) * axis[1]
        signed = np.where(wrist < -unit * 1.6, dist, signed)
        mask = cv2.morphologyEx(
            (signed > 0).astype("B"), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        )
        n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
        if n > 2:
            mask = (labels == 1 + np.argmax(stats[1:, 4])).astype("B")
    zmap = cv2.GaussianBlur(zmap, (0, 0), sigma)
    # Lossless scanline runs. Split long spans to preserve the fingers' Z profile.
    change = np.diff(np.pad(mask > 0, ((0, 0), (1, 1))))
    rows, xs = np.where(change)
    if not len(xs):
        return ""
    lo, hi = xs[::2], xs[1::2]
    rows = rows[::2]
    groups = []
    for k in range(0, int(max(hi - lo)), 24):
        use = hi > lo + k
        a, b, r = lo[use] + k, np.minimum(hi[use], lo[use] + k + 24), rows[use]
        groups.append(np.stack([x + a, x + b, H - 1 - y - r, zmap[r, a], zmap[r, b - 1]], axis=1))
    return base64.b64encode(np.rint(np.concatenate(groups)).astype("<i2").tobytes()).decode("ascii")


class Hands:
    def __init__(self):
        self.last = {}
        self.serial = 0
        self.frame = 0

    def find(self, engine, rgb, ms):
        res = engine.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), ms
        )
        self.frame += 1
        candidates = []
        for lm, labels in zip(res.hand_landmarks, res.handedness):
            points = np.asarray([[l.x * W, (1 - l.y) * H, -l.z * W] for l in lm])
            if not np.isfinite(points).all() or abs(points).max() > 2400:
                continue
            unit = reach(points)
            if unit < 1.6:
                continue
            candidates.append((points, unit, labels[0].category_name, labels[0].score))
        if len(candidates) == 2:
            u, v = candidates
            if np.median(np.linalg.norm(u[0][:, :2] - v[0][:, :2], axis=1)) < min(u[1], v[1]) * 3:
                candidates = [max(candidates, key=lambda entry: entry[3])]
        # Associate by wrist and knuckle motion, never by the detector's list order.
        costs = []
        matches = {}
        for i, (p, u, side, _) in enumerate(candidates):
            for key, (t, q, scale, label) in self.last.items():
                d = np.linalg.norm((p[[0, 5, 17], :2] - q[[0, 5, 17], :2]).mean(0))
                if d < max(48, 10 * max(u, scale)) * (self.frame - t) ** 0.5:
                    costs.append((d / max(u, scale) + (side != label) * 2.5, i, key))
        for _, i, key in sorted(costs):
            if i not in matches and key not in matches.values():
                matches[i] = key
        out = []
        for i, (p, unit, side, score) in enumerate(candidates):
            if i in matches:
                key = matches[i]
                t, q, scale, label = self.last[key]
                if t == self.frame - 1:
                    unit = 0.6 * unit + 0.4 * scale
                    motion = np.linalg.norm(p[:, :2] - q[:, :2], axis=1, keepdims=True)
                    p[:, :2] += np.clip(0.36 - motion / unit * 0.33, 0, 0.36) * (q[:, :2] - p[:, :2])
                    p[:, 2] = 0.66 * p[:, 2] + 0.34 * q[:, 2]
                    if side != label and score < 0.94:
                        side = label
            else:
                self.serial += 1
                key = self.serial
            self.last[key] = (self.frame, p, unit, side)
            out.append(
                dict(
                    id=key,
                    side=side,
                    unit=round(float(unit), 4),
                    p=p.round(2).tolist(),
                    runs=silhouette(p, unit, rgb),
                )
            )
        self.last = {k: v for k, v in self.last.items() if self.frame - v[0] < 4}
        return sorted(out, key=lambda h: h["id"])
