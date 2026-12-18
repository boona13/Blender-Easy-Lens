# SPDX-License-Identifier: GPL-3.0-or-later
"""Local, non-destructive material responses. Graph inputs stay connected."""

import math, bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from . import motion, hands


def changed(self, ctx):
    from .live import studio

    if studio.on:
        studio.invalidate()


class Response(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Live response", default=False, update=changed)
    source: EnumProperty(
        name="Drive with",
        items=[
            ("MANUAL", "Slider", "Set the effect manually"),
            ("TURN", "Head turn", "Rotation away from the camera"),
            ("MOUTH", "Mouth open", "Jaw opening"),
            ("SMILE", "Smile", "Smile strength"),
            ("BROWS", "Eyebrows", "Raised eyebrows"),
            ("PINCH", "Pinch", "Finger pinch"),
            ("FIST", "Fist", "Closed fist"),
            ("DUO", "Two people", "Second person visible"),
            ("PULSE", "Pulse", "Loop at a fixed rate"),
        ],
        update=changed,
    )
    amount: FloatProperty(name="Amount", default=1, min=0, max=1, update=changed)
    start: FloatProperty(name="Start", default=0.08, min=0, max=0.99, update=changed)
    end: FloatProperty(name="Full effect", default=0.55, min=0.01, max=1, update=changed)
    speed: FloatProperty(name="Cycles / s", default=1.0, min=0.05, max=10, update=changed)
    hue: FloatProperty(name="Hue shift", default=0.25, min=-1, max=1, update=changed)
    opacity: FloatProperty(name="Opacity", default=1, min=0, max=1, update=changed)
    emit: FloatProperty(name="Emission gain", default=1, min=0, max=12, update=changed)


def sample(effect, actor, c):
    if not effect or not effect.enabled:
        return (0.0, 1.0, 1.0)
    k = effect.source
    if k == "MANUAL":
        t = effect.amount
    elif k == "PULSE":
        clock = actor.clock if actor.stream else actor.cursor / 24
        t = 0.5 - 0.5 * math.cos(clock * effect.speed * math.tau)
    elif k == "DUO":
        t = float(len(actor.people()) >= 2)
    elif k in ("PINCH", "FIST"):
        h = hands.choose(actor.hands(), c.which_hand)
        t = float(bool(h and h["gesture"] == k.title()))
    else:
        row = actor.row()
        if k == "TURN":
            t = abs(row[5]) if row else 0.0
        else:
            t = motion.strength(row, k)
        t = max(0.0, min(1.0, (t - effect.start) / max(0.001, effect.end - effect.start)))
        t = t * t * (3.0 - 2.0 * t)
    return (t * effect.hue, 1.0 + t * (effect.opacity - 1.0), 1.0 + t * (effect.emit - 1.0))


def controls(box, mat):
    fx = mat.bel_response
    box.prop(fx, "enabled")
    if fx.enabled:
        box.prop(fx, "source")
        if fx.source == "MANUAL":
            box.prop(fx, "amount", slider=True)
        if fx.source == "PULSE":
            box.prop(fx, "speed")
        if fx.source in ("TURN", "MOUTH", "SMILE", "BROWS"):
            row = box.row(align=True)
            row.prop(fx, "start")
            row.prop(fx, "end")
            if fx.start >= fx.end:
                box.label(text="Raise Full effect above Start", icon="INFO")
        for prop in ("hue", "opacity", "emit"):
            box.prop(fx, prop, slider=True)
