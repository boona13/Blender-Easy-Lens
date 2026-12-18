# SPDX-License-Identifier: GPL-3.0-or-later
"""Local body analysis. Tracker memory belongs to one clip or camera session."""

import base64, itertools
import cv2, numpy as np, mediapipe as mp

W, H = 450, 800


def engine(path):
    v = mp.tasks.vision
    return v.PoseLandmarker.create_from_options(
        v.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(path)),
            num_poses=2,
            running_mode=v.RunningMode.VIDEO,
            min_pose_detection_confidence=0.40,
            min_pose_presence_confidence=0.43,
            min_tracking_confidence=0.49,
            output_segmentation_masks=True,
        )
    )


def recovery(path):
    v = mp.tasks.vision
    return v.PoseLandmarker.create_from_options(
        v.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(path)),
            num_poses=1,
            running_mode=v.RunningMode.IMAGE,
            min_pose_detection_confidence=0.40,
            min_pose_presence_confidence=0.50,
            output_segmentation_masks=True,
        )
    )


def surface(mask):
    # Hysteresis around the silhouette is intentionally spatial only. No stale masks on a seek.
    bw = (mask > 0.55).astype("B")
    bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    rows, xs = np.nonzero(np.diff(np.pad(bw, ((0, 0), (1, 1))), axis=1))
    lo, hi = xs[::2], xs[1::2]
    spans = np.stack((lo, hi, H - 1 - rows[::2]), axis=1)[hi - lo >= 2]
    return base64.b64encode(spans.astype("<u2").tobytes()).decode("ascii") if len(spans) < 20000 else ""


def describe(points, world, rgb):
    p = np.array(
        [[k.x * W, (1 - k.y) * H, -w.z * 100, min(k.visibility, k.presence)] for k, w in zip(points, world)]
    )
    q = np.array([[w.x * 100, w.y * 100] for w in world])
    if (
        p.shape != (33, 4)
        or not np.isfinite(p).all()
        or not np.isfinite(q).all()
        or np.max(np.abs(p)) > 15000
    ):
        return
    top = p[11:13, :2].mean(0)
    scale = []
    for i, j in ((11, 12), (11, 23), (12, 24), (23, 24), (11, 13), (12, 14), (23, 25), (24, 26)):
        cm = np.linalg.norm(q[i] - q[j])
        if cm > 12 and min(p[i, 3], p[j, 3]) > 0.44:
            scale.append(np.linalg.norm(p[i, :2] - p[j, :2]) / cm)
    if max(p[11:13, 3]) < 0.45 or not (-12 < top[0] < W + 12 and -40 < top[1] < H + 24):
        return
    u = float(np.median(scale)) if scale else np.linalg.norm(p[11, :2] - p[12, :2]) / 37
    if not 0.32 < u < 60:
        return
    # Sample a small patch of shirt. Only keep this in RAM for short-term data association.
    chest = top * 0.76 + p[23:25, :2].mean(0) * 0.24
    x, y = np.clip(np.rint([chest[0], H - chest[1]]).astype(int), [0, 0], [W - 1, H - 1])
    r = min(28, max(4, int(6 * u)))
    patch = rgb[max(0, y - r) : y + r, max(0, x - r) : x + r].reshape(-1, 3)
    color = np.median(patch[::3], axis=0)
    return dict(p=p, u=u, center=top, shirt=color)


def score(prev, d, dt):
    prediction = prev["center"] + prev["velocity"] * min(dt, 8)
    step = max(24, prev["u"] * 26)
    distance = np.linalg.norm(prediction - d["center"]) / step
    if dt < 5 and distance > 2.6 + dt * 0.44:
        return 100.0
    color = np.linalg.norm(prev["shirt"] - d["shirt"]) / 110.0
    shape = abs(np.log(prev["u"] / d["u"]))
    return min(3.5, distance / (1 + dt * 0.13)) + min(3.0, color) * 1.27 + shape * 0.8


class Tracks:
    def __init__(self):
        self.tracks = {}
        self.frame = 0
        self.pending = None

    def assign(self, det):
        # Multiple proposals can fit one close-up face. Keep the anatomically larger
        # proposal if the two projected noses coincide within about one eye spacing.
        if len(det) == 2:
            a, b = det
            if np.linalg.norm(a["p"][0, :2] - b["p"][0, :2]) < min(a["u"], b["u"]) * 7.5:
                det = [max(det, key=lambda t: t["u"])]
        self.frame += 1
        self.tracks = {k: v for k, v in self.tracks.items() if self.frame - v["t"] <= 48}
        det.sort(key=lambda d: d["center"][0])
        if len(det) == 2:
            a, b = det
            if np.linalg.norm(a["center"] - b["center"]) < min(a["u"], b["u"]) * 9:
                det = [max(det, key=lambda d: d["p"][[0, 11, 12, 23, 24], 3].sum())]

        def cost(keys):
            total = 0.0
            for k, d in zip(keys, det):
                if k is None:
                    total += 4.15
                    continue
                p = self.tracks.get(k)
                if p is None:
                    total += 3.15
                    continue
                total += score(p, d, self.frame - p["t"])
            return total

        choices = (
            ks
            for ks in itertools.product(("A", "B", None), repeat=len(det))
            if not (len(ks) == 2 and ks[0] == ks[1] and ks[0] is not None)
        )
        best = min(choices, key=cost)
        out = []
        pending = None
        had_one = len(self.tracks) == 1
        for k, d in zip(best, det):
            if k and k not in self.tracks and had_one and len(det) > 1:
                # A late entrant must be confirmed twice before replacing empty space.
                if self.pending is None or np.linalg.norm(d["center"] - self.pending) > max(55, d["u"] * 17):
                    pending = d["center"]
                    continue
            if not k:
                continue
            prev = self.tracks.get(k)
            d["velocity"] = np.zeros(2)
            if prev is not None:
                dt = self.frame - prev["t"]
                if dt == 1:
                    d["velocity"] = 0.54 * (d["center"] - prev["center"]) + 0.46 * prev["velocity"]
                    d["u"] = 0.32 * d["u"] + 0.68 * prev["u"]
                    p, q = d["p"], prev["p"]
                    delta = np.linalg.norm(p[:, :2] - q[:, :2], axis=1)
                    w = (
                        np.clip(0.49 - delta / (d["u"] * 10), 0.045, 0.47)
                        * (p[:, 3] > 0.37)
                        * (q[:, 3] > 0.37)
                    )
                    p[:, :2] += (q[:, :2] - p[:, :2]) * w[:, None]
                    p[:, 2] += (q[:, 2] - p[:, 2]) * 0.38
                d["shirt"] = 0.91 * prev["shirt"] + 0.09 * d["shirt"]
            d["t"] = self.frame
            self.tracks[k] = d
            out.append(
                dict(slot=k, unit=round(d["u"], 4), p=d["p"].round(3).tolist(), mask=d.get("mask", ""))
            )
        self.pending = pending
        return sorted(out, key=lambda item: item["slot"])

    def recover(self, extra, rgb, d):
        # Look on the visible side of the lone detection, with a fresh detector.
        # The fallback cannot synthesize landmarks or reuse an invisible person's pose.
        x = d["center"][0]
        if x < 180:
            lo, hi = round(x + d["u"] * 10), W
        elif x > 270:
            lo, hi = 0, round(x - d["u"] * 10)
        else:
            return
        if hi - lo < 100:
            return
        crop = np.ascontiguousarray(rgb[:, lo:hi])
        r = extra.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=crop))
        if not r.pose_landmarks:
            return
        pts = r.pose_landmarks[0]
        for pt in pts:
            pt.x = (lo + pt.x * (hi - lo)) / W
        found = describe(pts, r.pose_world_landmarks[0], rgb)
        if not found:
            return
        xx = found["center"][0]
        if (
            min(xx - lo, hi - xx) < 12
            or abs(xx - x) < max(d["u"], found["u"]) * 28
            or min(found["p"][[11, 12], 3]) < 0.58
            or found["p"][[23, 24], 3].mean() < 0.42
        ):
            return
        if r.segmentation_masks:
            mat = np.zeros((H, W), "f")
            mat[:, lo:hi] = r.segmentation_masks[0].numpy_view().reshape(H, -1)
            found["mask"] = surface(mat)
        return found

    def find(self, detector, rgb, ms, extra=None):
        res = detector.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), ms
        )
        items = []
        for i, (points, world) in enumerate(zip(res.pose_landmarks, res.pose_world_landmarks)):
            d = describe(points, world, rgb)
            if d:
                if res.segmentation_masks:
                    d["mask"] = surface(res.segmentation_masks[i].numpy_view().reshape(H, -1))
                items.append(d)
        if (
            len(items) == 2
            and np.linalg.norm(items[0]["center"] - items[1]["center"]) < min(d["u"] for d in items) * 10
        ):
            items = [max(items, key=lambda d: d["p"][[0, 11, 12, 23, 24], 3].sum())]
        if len(items) == 1 and extra is not None and (len(self.tracks) > 1 or self.frame % 10 == 0):
            second = self.recover(extra, rgb, items[0])
            if second is not None:
                items.append(second)
        return self.assign(items)
