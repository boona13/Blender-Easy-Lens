# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview action channels without setting scene.frame_current or writing to objects."""

from mathutils import Matrix, Vector, Quaternion, Euler


def fit(config):
    return (
        Matrix.Translation(config.offset)
        @ Euler(config.turn[:]).to_matrix().to_4x4()
        @ Matrix.Scale(config.fit, 4)
    )


def curves(obj):
    ad = obj.animation_data
    if not ad or not ad.action:
        return
    a = ad.action
    if hasattr(a, "layers"):
        for layer in a.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    if bag.slot_handle == ad.action_slot_handle:
                        yield from bag.fcurves
    else:
        yield from a.fcurves


def pose(o, frame, cache):
    if o in cache:
        return cache[o]
    if not o.animation_data and not o.parent:
        return o.matrix_world
    attrs = {
        "location": o.location.copy(),
        "scale": o.scale.copy(),
        "rotation_quaternion": o.rotation_quaternion.copy(),
        "rotation_euler": o.rotation_euler.copy(),
    }
    animated = False
    for f in curves(o):
        if f.data_path in attrs and not f.mute and f.array_index < len(attrs[f.data_path]):
            attrs[f.data_path][f.array_index] = f.evaluate(frame)
            animated = True
    if animated:
        rotation = (
            attrs["rotation_quaternion"].normalized()
            if o.rotation_mode == "QUATERNION"
            else attrs["rotation_euler"]
        )
        local = Matrix.LocRotScale(attrs["location"], rotation, attrs["scale"])
    else:
        local = o.matrix_basis
    cache[o] = pose(o.parent, frame, cache) @ o.matrix_parent_inverse @ local if o.parent else local
    return cache[o]


def strength(d, key):
    if d is None or key == "TAP":
        return 0.0
    return d[{"MOUTH": 12, "SMILE": 13, "BROWS": 14}[key]]


def events(rows, trigger, sensitivity):
    high = {"MOUTH": 0.135, "SMILE": 0.56, "BROWS": 0.52, "TAP": 1.1}[trigger] * sensitivity
    active = False
    last = -100
    for i, d in enumerate(rows):
        v = strength(d, trigger)
        if v < 0.52 * high:
            active = False
        if v > high and not active:
            active = True
            if i - last >= 10:
                last = i
                yield i


def advance(pos, elapsed, enabled, c, s, e):
    if c.action == "REVEAL":
        loop = max(s, min(e - 1, c.loop))
        if not enabled:
            return max(s, min(pos, loop) - elapsed * 1.45)
        pos += elapsed
        return loop + (pos - e) % (e - loop) if pos > e else pos
    if c.action == "POSE":
        return max(s, min(e, pos + (elapsed if enabled else -elapsed)))
    if c.action == "PAUSE" and enabled:
        return pos
    return s + (pos + elapsed - s) % (e - s + 1)


def hand_edges(frames, config):
    from .hands import choose

    held = False
    last = -100
    hits = miss = 0
    for i, items in enumerate(frames):
        h = choose(items, config.which_hand)
        if h and h["gesture"] == config.hand_trigger:
            hits += 1
            miss = 0
            if hits >= 2 and not held:
                held = True
                if config.hold_hand or i - last >= 10:
                    last = i
                    yield i
        else:
            miss += 1
            hits = 0
            if miss >= 3 and held:
                held = False
                if config.hold_hand:
                    yield i


def sample(scene, actor):
    c = scene.bel
    actor.pulse = 0
    actor.progress = 0
    actor.spin = 0
    if c.driver in ("EDIT", "TAKE"):
        return None
    s, e = scene.frame_start, scene.frame_end
    if e <= s:
        e = s + 1
    fps = scene.render.fps / scene.render.fps_base
    if c.logic and c.driver == "AUTO" and not c.animate:
        return None
    if c.driver == "LOOP" or (c.logic and c.driver == "AUTO"):
        return s + ((actor.clock if actor.stream else actor.cursor / 24) * fps) % (e - s + 1)
    if c.driver == "MANUAL":
        actor.progress = c.mix
        return s + (e - s) * c.mix if c.animate else None
    if actor.stream:
        now = actor.clock
        event_key = (c.hand_trigger, c.which_hand, c.hold_hand, c.trigger)
        if actor.event_key != event_key:
            actor.event_key = event_key
            actor.event_on = False
            actor.event_held = False
            actor.last_cue = -100
            actor.hits = actor.miss = 0
        v = strength(actor.row(), c.trigger)
        high = {"MOUTH": 0.135, "SMILE": 0.56, "BROWS": 0.52, "TAP": 1.1}[c.trigger] * c.response
        if c.hand_trigger != "NONE":
            from .hands import choose

            h = choose(actor.hands(), c.which_hand)
            active = h and h["gesture"] == c.hand_trigger
            if actor.elapsed > 0:
                actor.hits = getattr(actor, "hits", 0) + 1 if active else 0
                actor.miss = 0 if active else getattr(actor, "miss", 0) + 1
            v = 1 if getattr(actor, "hits", 0) >= 2 else (0.45 if getattr(actor, "miss", 0) < 3 else 0)
            high = 0.6
        if v < high * 0.52:
            actor.event_held = False
        if v > high and not actor.event_held:
            actor.event_held = True
            if now - actor.last_cue >= 0.40:
                actor.last_cue = now
                actor.event_on = not actor.event_on
        if c.hand_trigger != "NONE" and c.hold_hand:
            if actor.event_held and not actor.event_on:
                actor.last_cue = now
            actor.event_on = actor.event_held
        pos = advance(getattr(actor, "position", s), actor.elapsed * fps, actor.event_on, c, s, e)
        actor.elapsed = 0
        actor.position = pos
        actor.pulse = min(1, max(0, (now - actor.last_cue) / 0.72))
        actor.progress = float(actor.event_on)
        actor.spin = now
        return pos if c.animate else None
    key = (
        id(actor.track),
        c.mode,
        c.hand_trigger,
        c.hold_hand,
        c.which_hand,
        c.trigger,
        c.response,
        s,
        e,
        c.loop,
        c.action,
        fps,
        tuple(actor.cues),
    )
    if getattr(actor, "event_key", None) != key:
        actor.event_key = key
        marks = set(
            hand_edges(actor.fingers, c)
            if c.hand_trigger != "NONE"
            else events(actor.track, c.trigger, c.response)
            if c.mode == "WEAR"
            else ()
        ) ^ (set() if c.hand_trigger != "NONE" and c.hold_hand else set(actor.cues))
        actor.samples = []
        on = False
        pos = s
        last = -500
        progress = 0
        for i in range(len(actor.track)):
            if i in marks:
                on = not on
                last = i
            pos = advance(pos, fps / 24, on, c, s, e)
            progress += (float(on) - progress) * 0.25298
            actor.samples.append((pos, progress, min(1, (i - last) / (24 * 0.72)), on))
    if not actor.count:
        return s if c.animate else None
    pos, actor.progress, actor.pulse, _ = actor.samples[actor.cursor]
    actor.spin = actor.cursor / 24
    return pos if c.animate else None
