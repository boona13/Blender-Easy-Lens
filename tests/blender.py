# SPDX-License-Identifier: GPL-3.0-or-later
"""Run via Blender factory startup in a scratch folder. No network or credentials."""

import bpy, json, tempfile, io, zipfile, numpy as np
from pathlib import Path
from types import SimpleNamespace
import blender_easy_lens as a

ctx = bpy.context
before = ctx.scene


def test():
    # Blender persists enum ordinals. Never insert new options in front of legacy IDs.
    prop = a.anchors.Part.bl_rna.properties["target"]
    assert [v.identifier for v in prop.enum_items][:4] == ["RIG", "HAND", "FACE", "BODY"]
    prop = a.logic_nodes.Trigger.bl_rna.properties["event"]
    assert prop.enum_items["WIDE"].value == 16
    for kind, _, _ in a.lab.EXAMPLES:
        parts = a.lab.example(ctx, kind)
        cfg = ctx.scene.bel
        expected = a.logic_nodes.compile_graph(cfg.graph, parts)
        doc = a.exchange.dump(cfg.graph)
        graph = a.exchange.load(cfg, json.loads(json.dumps(doc)))
        assert a.logic_nodes.compile_graph(graph, parts) == expected
        if kind == "PAIR":
            try:
                a.logic_nodes.compile_graph(graph, parts, True)
            except ValueError as e:
                assert "node 1" in str(e)
            else:
                raise AssertionError("Double pinch must be Live only")
        if kind != "STAR":
            continue
        assert len(parts) == 11 and "BELMachine" in a.package(ctx)
        original = cfg.graph
        try:
            a.exchange.load(cfg, dict(doc, links=[[77, 0, 0, 0]]))
        except IndexError:
            pass
        assert cfg.graph == original
        cfg.trace_strip = True
        assert "traceStrip" in a.package(ctx)
        actor = a.live.studio.actor
        actor.select(cfg.clip)
        assert actor.count == 96 and actor.portrait.shape == (8, 480, 12, 270, 4)
        engine = a.logic_core.Engine(expected)
        engine.step({}, [(0.5, 0.5)])
        assert engine.score == 1 and engine.state == "Charged"
        for i in range(35):
            engine.step({}, [(0.5, 0.5)] if i == 12 else [])
        assert engine.score == 1
        engine.step({}, [(0.5, 0.5)])
        assert engine.score == 2
        actor.close()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "demo.glb"
            assert "FINISHED" in bpy.ops.bel.glb(filepath=str(path))
            a.comfy_client.check_glb(path.read_bytes())
            assert "FINISHED" in a.bridge.glb(path)
            obj = parts[1]
            piece = a.live.meshdata(obj, ctx.evaluated_depsgraph_get(), True)
            data = SimpleNamespace(frames=[[(obj, piece, obj.matrix_world, False)]], start=1, fps=24)
            cache = Path(d) / "motion.zip"
            a.lab.archive(data, cache)
            with zipfile.ZipFile(cache) as z:
                assert np.array_equal(
                    piece[0], np.load(io.BytesIO(z.read("f0_g0_p.npy")), allow_pickle=False)
                )
    pic = bpy.data.images.new("Depth", width=2, height=2, float_buffer=True)
    pic.pixels = [0, 0, 0, 1, 0.5, 0.5, 0.5, 1] * 2
    z = a.lab.registered_depth(pic, 810, 100)
    assert z.shape == (12, 3) and np.all(z[:, 2] == -50)
    fingers = [dict(p=np.tile([x, 400, 0], (21, 1)), unit=10, gesture="Pinch") for x in (105, 345)]
    mat = a.hands.span(fingers, 810)
    assert abs(mat[0][0] - 1) < 0.001 and mat[2][3] == -81
    assert a.hands.span(fingers[:1], 810) is None
    signals = a.logic_live.signals(SimpleNamespace(track=[], fingers=[fingers], bodies=[]), 0)
    assert signals["PAIR"] == signals["GRAB"] == 1
    raw = io.BytesIO()
    for k in (0, 1, 1):
        pixels = np.zeros((800, 450, 4), "u1")
        for j, bit in enumerate([1, 0, 1, 1, 0, k]):
            x = int((0.05 + (j + 0.5) * 0.03) * 450)
            if bit:
                pixels[131:141, x - 4 : x + 4] = 255
        raw.write(pixels.tobytes())
    assert a.exchange.trace(SimpleNamespace(raw=raw, count=3))["events"] == [
        dict(frame=1, input="TAP", count=1)
    ]
    assert before.name in bpy.data.scenes
    print("All Blender Easy Lens tests passed")


test()
