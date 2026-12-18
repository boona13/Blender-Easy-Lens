# SPDX-License-Identifier: GPL-3.0-or-later
"""Follow a small, textured, approximately flat patch in a decoded Live clip.
The parent shares its temporary, flipped RGBA frames. pread never moves its playback cursor.
"""

import cv2, numpy as np, sys, json, os, hashlib, math

cv2.setNumThreads(1)
W, H = 450, 800
N = W * H * 4


def read_at(fd, i):
    if isinstance(fd, int):
        return os.pread(fd, N, i * N)
    fd.seek(i * N)
    return fd.read(N)


def image(fd, index):
    frame = np.frombuffer(read_at(fd, index), np.uint8).reshape(H, W, 4)
    return cv2.cvtColor(frame[::-1], cv2.COLOR_RGBA2GRAY)


def features(gray, at):
    mask = np.zeros_like(gray)
    cv2.circle(mask, tuple(np.rint(at).astype(int)), 79, 255, -1)
    return cv2.goodFeaturesToTrack(gray, 130, 0.015, 5, mask=mask, blockSize=5)


def solve(fd, count, base, x, y):
    output = [None] * count
    ref = image(fd, base)
    seed = np.array((x, y), float)
    output[base] = [x, y, 1.0, 0.0]
    for step in (1, -1):
        prior = ref
        at = seed.copy()
        points = features(prior, at)
        origin = points
        transform = np.eye(3)
        for i in range(base + step, count if step > 0 else -1, step):
            if points is None or len(points) < 12:
                break
            now = image(fd, i)
            nxt, ok, err = cv2.calcOpticalFlowPyrLK(prior, now, points, None, winSize=(19, 19), maxLevel=3)
            back, rev, _ = cv2.calcOpticalFlowPyrLK(now, prior, nxt, None, winSize=(19, 19), maxLevel=3)
            passed = (
                ((ok & rev).ravel() > 0)
                & (err.ravel() < 26)
                & (np.linalg.norm(back - points, axis=2).ravel() < 1.2)
            )
            if passed.sum() < 10:
                break
            model, keep = cv2.estimateAffinePartial2D(points[passed], nxt[passed], ransacReprojThreshold=1.65)
            if model is None or keep.sum() < max(9, 0.56 * passed.sum()):
                break
            ratio = math.hypot(model[0, 0], model[1, 0])
            if not 0.84 < ratio < 1.17 or abs(model[1, 0]) > 0.2:
                break
            transform[:2] = model @ transform
            # Refit against the reference patch when it is still recognizable to bound drift.
            if abs(i - base) % 4 == 0:
                init = cv2.transform(origin, transform[:2])
                match, valid, error = cv2.calcOpticalFlowPyrLK(
                    ref, now, origin, init, winSize=(15, 15), maxLevel=1, flags=cv2.OPTFLOW_USE_INITIAL_FLOW
                )
                good = (valid.ravel() > 0) & (error.ravel() < 22)
                if good.sum() > 16:
                    fixed, votes = cv2.estimateAffinePartial2D(
                        origin[good], match[good], ransacReprojThreshold=1.7
                    )
                    if (
                        fixed is not None
                        and votes.sum() > 0.7 * good.sum()
                        and np.linalg.norm((fixed - transform[:2]) @ np.append(seed, 1)) < 5
                    ):
                        transform[:2] = fixed
            pt = transform[:2] @ np.append(seed, 1)
            if np.linalg.norm(at - pt) > 67 or not (2 < pt[0] < W - 2 and 2 < pt[1] < H - 2):
                break
            at = pt
            scale = math.hypot(transform[0, 0], transform[1, 0])
            if not 0.25 < scale < 4:
                break
            output[i] = [
                round(float(n), 6) for n in (*at, scale, math.atan2(transform[1, 0], transform[0, 0]))
            ]
            points = nxt[passed][keep.ravel() > 0]
            if len(points) < 55:
                points = features(now, at)
            prior = now
    return output


if __name__ == "__main__":
    fd = open(sys.argv[1], "rb") if os.name == "nt" else int(sys.argv[1])
    count, base = map(int, sys.argv[2:4])
    assert 0 <= base < count <= 720
    track = solve(fd, count, base, *map(float, sys.argv[4:6]))
    # Bind the track to this edited source and timing. No frame pixels are saved.
    digest = hashlib.sha256()
    for i in (0, count // 2, count - 1):
        digest.update(read_at(fd, i))
    json.dump(dict(clip=digest.hexdigest(), rows=track), sys.stdout, allow_nan=False, separators=(",", ":"))
