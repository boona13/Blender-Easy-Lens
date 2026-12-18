# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic 24 Hz event evaluator. No Blender API or executable graph data."""

from collections import deque
from math import pi, sin

FPS = 24


def ticks(seconds):
    return max(0, int(seconds * FPS + 0.5))


def in_zone(rect, x, y):
    l, t, w, h = rect
    return l <= x and t <= y and (x < l + w or x == 1 == l + w) and (y < t + h or y == 1 == t + h)


def compare(a, b, op):
    if op == "EQ":
        return a == b
    if op == "NE":
        return a != b
    if op == "GE":
        return a >= b
    if op == "LE":
        return a <= b
    if op == "LT":
        return a < b
    return a > b


def validate(graph):
    nodes = graph["nodes"]
    if not nodes:
        raise ValueError("Add a trigger and connect an action.")
    if len(nodes) > 128:
        raise ValueError("Limit each graph to 128 nodes.")
    roots = [i for i, n in enumerate(nodes) if n["type"] == "ON"]
    roots.sort(key=lambda k: nodes[k]["src"] != "START")
    if not roots:
        raise ValueError("Add a trigger.")
    active = set()
    seen = set()

    def walk(i):
        if i in active:
            raise ValueError(
                "Loop detected at node " + str(i + 1) + ". Use an Interval trigger or Timer repeats."
            )
        if i in seen:
            return
        active.add(i)
        for outputs in nodes[i]["out"]:
            for k, _ in outputs:
                walk(k)
        active.remove(i)
        seen.add(i)

    for i in roots:
        walk(i)
    orphan = set(range(len(nodes))) - seen
    for k in orphan:
        walk(k)
    if orphan:
        raise ValueError("Connect node " + str(min(orphan) + 1) + " to a trigger.")
    if not any(n["type"] in ("ACT", "STATE", "SCORE") for n in nodes):
        raise ValueError("Connect an action, state or score.")
    # Bound immediate fan-out before the graph can run or be exported.
    # Timers queue work for a later tick and conditions follow only one port.
    weights = {}

    def cost(i):
        if i not in weights:
            n = nodes[i]
            weights[i] = 1 + (
                0 if n["type"] == "TIMER" else max(sum(cost(j) for j, _ in out) for out in n["out"])
            )
        return weights[i]

    fanout = sum(sum(cost(j) for j, _ in n["out"][0]) for n in nodes if n["type"] in ("ON", "TIMER"))
    if fanout > 512:
        raise ValueError("Too many simultaneous events. Reduce branching.")
    return roots


class Engine:
    def __init__(self, g):
        self.roots = validate(g)
        self.nodes = g["nodes"]
        self.state = g["initial"]
        self.score = 0
        self.frame = -1
        self.entered = 0
        self.due = {}
        self.gates = {}
        self.prev = {}
        self.streak = {}
        self.trace = deque(maxlen=64)
        self.hits = {}
        self.parts = {}
        self.last = {}
        self.signals = {}
        self.work = 0

    def step(self, signals, taps=()):
        self.frame += 1
        f = self.frame
        self.signals = signals
        self.work = 0
        # Timers expire before new inputs on the same tick. Each has its own clock.
        for i in sorted(self.due):
            if i not in self.due:
                continue
            when, left = self.due[i]
            if when > f:
                continue
            if left > 1:
                self.due[i] = (when + self.nodes[i]["wait"], left - 1)
            else:
                del self.due[i]
            self.hit(i, "Fired")
            self.send(i)
        for i in self.roots:
            n = self.nodes[i]
            src = n["src"]
            times = 0
            if src == "START":
                times = int(f == 0)
            elif src == "TAP":
                times = sum(in_zone(n["rect"], u, v) for u, v in taps)
            elif src == "EVERY":
                times = int(f > 0 and f % n["period"] == 0)
            else:
                value = signals.get(src, 0)
                before = self.prev.get(i, False)
                now = value >= n["limit"] * (0.78 if before else 1.0)
                self.streak[i] = self.streak.get(i, 0) + 1 if now != before else 0
                if self.streak[i] >= n["hold"]:
                    self.prev[i] = now
                    self.streak[i] = 0
                    times = int(n["edge"] == "BOTH" or (n["edge"] == "RISE") == now)
            for _ in range(times):
                if f - self.last.get(i, -1000000) < n["cool"]:
                    continue
                self.last[i] = f
                self.hit(i, src)
                self.send(i)

    def tap(self, x, y):
        # Used by live streams or a second input on an already evaluated frame.
        self.work = 0
        for i in self.roots:
            n = self.nodes[i]
            if n["src"] != "TAP":
                continue
            if in_zone(n["rect"], x, y) and self.frame - self.last.get(i, -1000000) >= n["cool"]:
                self.last[i] = self.frame
                self.hit(i, "TAP")
                self.send(i)

    def hit(self, i, event):
        self.trace.append((self.frame, i, str(event)))
        self.hits[i] = self.frame

    def send(self, source, port=0):
        queue = deque(self.nodes[source]["out"][port])
        while queue:
            self.work += 1
            if self.work > 512:
                raise ValueError("Over 512 events in a tick. Reduce branching.")
            i, inlet = queue.popleft()
            n = self.nodes[i]
            kind = n["type"]
            port = 0
            event = kind
            if kind == "IF":
                key = n["test"]
                if key == "STATE":
                    value = self.state
                elif key == "SCORE":
                    value = self.score
                elif key == "TIME":
                    value = self.frame / FPS
                elif key == "AGE":
                    value = (self.frame - self.entered) / FPS
                else:
                    value = self.signals.get(key, 0)
                port = 0 if compare(value, n["value"], n["op"]) else 1
                event = "Yes" if not port else "No"
            elif kind == "STATE":
                self.state = n["name"]
                self.entered = self.frame
                event = self.state
            elif kind == "SCORE":
                self.score = min(999999, max(-999999, (self.score if n["add"] else 0) + n["amount"]))
                event = "Score " + str(self.score)
            elif kind == "TIMER":
                if inlet == 1:
                    self.due.pop(i, None)
                    self.hit(i, "Cancel")
                elif n["restart"] or i not in self.due:
                    self.due[i] = (self.frame + n["wait"], n["count"])
                    self.hit(i, "Armed")
                else:
                    self.hit(i, "Busy")
                continue
            elif kind == "GATE":
                if self.frame < self.gates.get(i, 0):
                    self.hit(i, "Blocked")
                    continue
                self.gates[i] = self.frame + n["wait"]
                event = "Passed"
            elif kind == "ACT":
                event = n["action"]
                for k in n["targets"]:
                    p = self.parts.setdefault(k, {})
                    if event == "RESET":
                        p.clear()
                    elif event in ("HIDE", "SHOW", "TOGGLE"):
                        p["hidden"] = not p.get("hidden", False) if event == "TOGGLE" else event == "HIDE"
                    elif event == "LOOK":
                        p["look"] = p.get("look", 0) + 1
                    elif event == "SIZE":
                        p["scale"] = n["value"]
                    elif event == "SHIFT":
                        p["offset"] = n["xyz"]
                    elif event in ("SPIN", "PULSE", "JUMP"):
                        p[event] = (self.frame, n["wait"], n["value"])
            self.hit(i, event)
            queue.extend(n["out"][port])

    def transform(self, k):
        p = self.parts.get(k, {})
        scale = p.get("scale", 1.0)
        x, y, z = p.get("offset", (0.0, 0.0, 0.0))
        angle = 0.0
        for op in ("SPIN", "PULSE", "JUMP"):
            if op not in p:
                continue
            start, span, value = p[op]
            u = (self.frame - start) / span
            if u >= 1:
                continue
            if op == "SPIN":
                angle = 2 * pi * value * u * u * (3 - 2 * u)
            elif op == "JUMP":
                y += value * 4 * u * (1.0 - u)
            else:
                scale *= 1.0 + (value - 1.0) * sin(pi * u)
        return (p.get("hidden", False), scale, angle, (x, y, z))
