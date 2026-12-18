# SPDX-License-Identifier: GPL-3.0-or-later
"""Translate a bounded subset of Blender material nodes into GPU operations.
Only fixed expressions and validated integer offsets can enter shader source.
Values are uniforms so dragging a color or a threshold never recompiles a shader.
"""

import numpy as np
from mathutils import Euler


class Unsupported(ValueError):
    pass


def linked(socket):
    if socket is None or not socket.is_linked:
        return None
    out = next((l.from_socket for l in socket.links if l.is_valid and not l.is_muted), None)
    depth = 0
    while out and out.node.type == "REROUTE":
        depth += 1
        if depth > 16:
            raise Unsupported("Reroute chain too long")
        first = out.node.inputs[0]
        out = first.links[0].from_socket if first.is_linked else None
    return out


def output(mat):
    if not mat or not mat.node_tree or not mat.use_nodes:
        return None
    node = mat.node_tree.get_output_node("ALL")
    if node is None:
        node = next(
            (n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None
        )
    return linked(node.inputs.get("Surface")) if node else None


def export_check(mat):
    if not mat:
        return
    if mat.bel_response.enabled:
        raise ValueError(f"{mat.name} has a Live only material response. Disable before export.")
    out = output(mat)
    if out:
        n = out.node
        if n.type != "BSDF_PRINCIPLED" or any(s.is_linked for s in n.inputs):
            raise ValueError(
                f"{mat.name} uses shader links. Live only. Use solid Principled values for Snap export."
            )
        if n.inputs["Alpha"].default_value < 0.9999 or any(
            n.inputs.get(k) and n.inputs[k].default_value > 0.0001
            for k in ("Transmission Weight", "Coat Weight")
        ):
            raise ValueError(
                f"{mat.name} uses transparency or coat. Live only. Use opaque uncoated materials for Snap export."
            )
    elif mat.diffuse_color[3] < 0.9999:
        raise ValueError(f"{mat.name} is transparent. Live only. Use opaque materials for Snap export.")


class Material:
    def __init__(self, mat):
        self.name = mat.name if mat else "No material"
        self.warning = ""
        self.alpha = False
        self.uv = []
        self.tex = []
        self.values = []
        self.lines = []
        self.memo = {}
        self.visits = 0
        self.back = bool(mat and mat.use_backface_culling)
        self.normal_uv = 0
        try:
            self.compile(mat)
        except Unsupported as e:
            self.warning = str(e)
            self.uv.clear()
            self.tex.clear()
            self.values.clear()
            self.lines.clear()
            self.alpha = False
            self.normal_uv = 0
            self.flat(mat)
        self.effect = mat.bel_response if mat else None
        self.alpha = self.alpha or bool(self.effect and self.effect.enabled and self.effect.opacity < 1.0)
        self.code = "\n".join(self.lines)

    def param(self, v):
        if len(self.values) >= 80:
            raise Unsupported("Node value limit")
        v = (v,) * 4 if isinstance(v, (int, float)) else tuple(v)
        self.values.append((*v, *([1.0] * (4 - len(v)))))
        return "matProp.p[%d]" % (len(self.values) - 1)

    def var(self, text):
        name = "v%d" % len(self.lines)
        self.lines.append(f"vec4 {name}={text};")
        return name

    def coord(self, out):
        if not out:
            name = ""
        elif out.node.type == "TEX_COORD" and out.name == "UV":
            name = ""
        elif out.node.type == "UVMAP":
            name = out.node.uv_map
        else:
            return self.expr(out)
        if name not in self.uv:
            self.uv.append(name)
        if len(self.uv) > 2:
            raise Unsupported("Use at most two UV layers")
        return f"vec4(fUV{self.uv.index(name)},0.0,1.0)"

    def inp(self, socket):
        out = linked(socket)
        if not out:
            return self.param(socket.default_value)
        return self.expr(out)

    def scalar(self, socket):
        v = self.inp(socket)
        out = linked(socket)
        return f"dot({v}.rgb,vec3(0.2126,0.7152,0.0722))" if out and out.type == "RGBA" else v + ".x"

    def image(self, n):
        im = n.image
        if not im or im.source not in ("FILE", "GENERATED") or not im.size[0]:
            raise Unsupported("Missing image or unsupported source")
        if n.projection != "FLAT":
            raise Unsupported("Use Flat image projection")
        if im not in self.tex:
            self.tex.append(im)
        if len(self.tex) > 8:
            raise Unsupported("Over 8 material images")
        unit = self.tex.index(im)
        uv = self.coord(linked(n.inputs[0])) + ".xy"
        uv = self.var(f"vec4({uv},0.0,1.0)") + ".xy"
        loc = {"EXTEND": f"clamp({uv},vec2(0.0),vec2(1.0))", "MIRROR": f"1.0-abs(mod({uv},2.0)-1.0)"}.get(
            n.extension, f"fract({uv})"
        )
        size = f"textureSize(map{unit},0)"
        if n.interpolation == "Closest":
            read = f"texelFetch(map{unit},clamp(ivec2(({loc})*vec2({size})),ivec2(0),{size}-ivec2(1)),0)"
        else:
            read = f"texture(map{unit},clamp({loc},vec2(0.5)/vec2({size}),vec2(1.0)-vec2(0.5)/vec2({size})))"
        if n.extension == "CLIP":
            read = f"(any(lessThan({uv},vec2(0.0)))||any(greaterThan({uv},vec2(1.0)))?vec4(0.0):{read})"
        v = self.var(read)
        if im.alpha_mode == "PREMUL":
            v = self.var(f"vec4({v}.rgb/max(0.00001,{v}.a),{v}.a)")
        return v

    def expr(self, out):
        key = out.as_pointer()
        if key in self.memo:
            return self.memo[key]
        n = out.node
        self.visits += 1
        if self.visits > 64:
            raise Unsupported("Graph exceeds 64 sockets")
        if n.mute:
            raise Unsupported("Muted node")
        typ = n.type
        if typ in ("UVMAP", "TEX_COORD"):
            if typ == "TEX_COORD" and out.name != "UV":
                raise Unsupported("Use UV coordinates")
            v = self.coord(out)
        elif typ in ("RGB", "VALUE"):
            v = self.param(out.default_value)
        elif typ == "TEX_IMAGE":
            if n.as_pointer() not in self.memo:
                self.memo[n.as_pointer()] = self.image(n)
            v = self.memo[n.as_pointer()]
            if out.name == "Alpha":
                v = self.var("vec4(" + v + ".a)")
        elif typ == "MAPPING":
            if n.vector_type not in ("POINT", "TEXTURE", "VECTOR") or any(s.is_linked for s in n.inputs[1:]):
                raise Unsupported("Use constant Mapping controls")
            mat = np.eye(4)
            mat[:3, :3] = np.asarray(Euler(n.inputs[2].default_value[:]).to_matrix()) @ np.diag(
                n.inputs[3].default_value[:]
            )
            if n.vector_type != "VECTOR":
                mat[:3, 3] = n.inputs[1].default_value[:]
            if n.vector_type == "TEXTURE":
                mat = np.linalg.pinv(mat)
            f = self.inp(n.inputs[0])
            v = self.var(
                "vec4(" + ",".join(f"dot({self.param(row)},vec4({f}.xyz,1.0))" for row in mat[:3]) + ",1.0)"
            )
        elif typ in ("SEPARATE_COLOR", "SEPRGB", "SEPXYZ"):
            if typ == "SEPARATE_COLOR" and n.mode != "RGB":
                raise Unsupported("Use Separate Color in RGB")
            f = self.inp(n.inputs[0])
            idx = list(n.outputs).index(out)
            v = self.var(f"vec4({f}[{idx}])")
        elif typ in ("MIX", "MIX_RGB"):
            if typ == "MIX" and n.data_type not in ("RGBA", "FLOAT"):
                raise Unsupported("Use Float or Color Mix")
            if typ == "MIX":
                i = 6 if n.data_type == "RGBA" else 2
                a, b = n.inputs[i], n.inputs[i + 1]
            else:
                a, b = n.inputs[1], n.inputs[2]
            t = self.scalar(n.inputs[0])
            if getattr(n, "clamp_factor", True):
                t = f"clamp({t},0.0,1.0)"
            x, y = self.inp(a), self.inp(b)
            method = n.blend_type if typ != "MIX" or n.data_type == "RGBA" else "MIX"
            val = {
                "MIX": y,
                "MULTIPLY": x + "*" + y,
                "ADD": x + "+" + y,
                "SUBTRACT": x + "-" + y,
                "SCREEN": "1.0-(1.0-" + x + ")*(1.0-" + y + ")",
            }.get(method)
            if val is None:
                raise Unsupported("Unsupported Mix operation")
            line = f"mix({x},{val},{t})"
            if getattr(n, "clamp_result", getattr(n, "use_clamp", False)):
                line = f"clamp({line},0.0,1.0)"
            v = self.var(line)
        elif typ == "MATH":
            x, y = self.scalar(n.inputs[0]), self.scalar(n.inputs[1])
            func = {
                "MULTIPLY": f"{x}*{y}",
                "ADD": f"{x}+{y}",
                "SUBTRACT": f"{x}-{y}",
                "GREATER_THAN": f"float({x}>{y})",
                "LESS_THAN": f"float({x}<{y})",
                "MAXIMUM": f"max({x},{y})",
                "MINIMUM": f"min({x},{y})",
                "ABSOLUTE": f"abs({x})",
                "SINE": f"sin({x})",
                "FRACT": f"fract({x})",
            }.get(n.operation)
            if func is None:
                raise Unsupported("Unsupported Math operation")
            if n.use_clamp:
                func = f"clamp({func},0.0,1.0)"
            v = self.var(f"vec4({func})")
        elif typ == "TEX_CHECKER":
            coord = self.coord(linked(n.inputs[0]))
            if not n.inputs[0].is_linked:
                raise Unsupported("Connect UV to Checker")
            f = self.var(
                f"vec4(mod(dot(floor({coord}.xyz*{self.scalar(n.inputs[3])}+0.00001),vec3(1.0)),2.0))"
            )
            v = (
                f
                if out.name == "Fac"
                else self.var(f"mix({self.inp(n.inputs[2])},{self.inp(n.inputs[1])},{f}.x)")
            )
        elif typ == "VALTORGB":
            ramp = n.color_ramp
            if ramp.color_mode != "RGB" or ramp.interpolation not in ("LINEAR", "CONSTANT", "EASE"):
                raise Unsupported("Use a linear RGB ramp")
            x = self.scalar(n.inputs[0])
            v = self.param(ramp.elements[0].color)
            for prev, curr in zip(ramp.elements, ramp.elements[1:]):
                a, b = self.param(prev.position) + ".x", self.param(curr.position) + ".x"
                t = f"clamp(({x}-{a})/max({b}-{a},0.00001),0.0,1.0)"
                if ramp.interpolation == "CONSTANT":
                    t = f"step({b},{x})"
                if ramp.interpolation == "EASE":
                    t = f"smoothstep({a},{b},{x})"
                v = self.var(f"mix({v},{self.param(curr.color)},{t})")
            if out.name == "Alpha":
                v = self.var(f"vec4({v}.a)")
        else:
            raise Unsupported("Bake " + n.bl_label)
        self.memo[key] = v
        return v

    def flat(self, mat):
        base = self.param(mat.diffuse_color if mat else (0.55, 0.54, 0.61, 1))
        info = self.param((mat.metallic, mat.roughness, 0, 0) if mat else (0, 0.5, 0, 0))
        self.lines.append(f"baseColor={base}.rgb;opacity={base}.a;metalness={info}.x;rough={info}.y;")
        self.alpha = bool(mat and mat.diffuse_color[3] < 1)

    def compile(self, mat):
        out = output(mat)
        if not out:
            return self.flat(mat)
        n = out.node
        if n.type == "MIX_SHADER":
            a, b = linked(n.inputs[1]), linked(n.inputs[2])
            if not a or not b or "BSDF_TRANSPARENT" not in (a.node.type, b.node.type):
                raise Unsupported("Use Transparent + Principled")
            t = self.scalar(n.inputs[0])
            if a.node.type == "BSDF_TRANSPARENT":
                n = b.node
            else:
                n = a.node
                t = "1.0-" + t
            self.lines.append(f"opacity={t};")
            self.alpha = True
        if n.type == "BSDF_TRANSPARENT":
            self.lines.append("opacity=0.0;")
            self.alpha = True
            return
        if n.type == "EMISSION":
            self.lines.append(
                f"baseColor=vec3(0.0);emissive={self.inp(n.inputs[0])}.rgb*{self.scalar(n.inputs[1])};luminous=true;"
            )
            return
        if n.type != "BSDF_PRINCIPLED":
            raise Unsupported("Use Principled BSDF")
        s = n.inputs
        self.alpha = self.alpha or s["Alpha"].is_linked or s["Alpha"].default_value < 1
        self.lines.append(f"baseColor={self.inp(s['Base Color'])}.rgb;")
        for key, target in [
            ("Alpha", "opacity*"),
            ("Metallic", "metalness"),
            ("Roughness", "rough"),
            ("IOR", "eta"),
            ("Coat Weight", "coat"),
            ("Coat Roughness", "coatRough"),
            ("Specular IOR Level", "specularPower"),
        ]:
            if s.get(key):
                self.lines.append(f"{target}={self.scalar(s[key])};")
        self.lines.append(
            f"emissive={self.inp(s['Emission Color'])}.rgb*{self.scalar(s['Emission Strength'])};"
        )
        normal = linked(s["Normal"])
        if normal:
            nm = normal.node
            if nm.type != "NORMAL_MAP" or nm.space != "TANGENT":
                raise Unsupported("Use a tangent Normal Map")
            index = len(self.uv)
            tex = self.inp(nm.inputs["Color"])
            layer = nm.uv_map if nm.uv_map else (self.uv[-1] if self.uv else "")
            if layer not in self.uv:
                self.uv.append(layer)
            if len(self.uv) > 2:
                raise Unsupported("Use at most two UV layers")
            self.normal_uv = self.uv.index(layer)
            self.lines.append(
                f"N=perturb(N,fUV{self.normal_uv},{tex}.rgb,{self.scalar(nm.inputs['Strength'])});"
            )
        used = {
            "Base Color",
            "Metallic",
            "Roughness",
            "Alpha",
            "Normal",
            "IOR",
            "Emission Color",
            "Emission Strength",
            "Specular IOR Level",
            "Coat Weight",
            "Coat Roughness",
        }
        ignored = next((s.name for s in n.inputs if s.name not in used and s.is_linked), None)
        if ignored:
            self.warning = ignored + " ignored"
        if s.get("Transmission Weight") and s["Transmission Weight"].default_value > 0:
            self.warning = "Use Alpha for clear layers"


def controls(box, c, ctx):
    obj = ctx.active_object
    if not obj or obj.type != "MESH" or not obj.active_material:
        return
    box.prop(c, "material_edit", icon="TRIA_DOWN" if c.material_edit else "TRIA_RIGHT", emboss=False)
    if not c.material_edit:
        return
    sub = box.box()
    if len(obj.material_slots) > 1:
        sub.template_list(
            "MATERIAL_UL_matslots",
            "bel",
            obj,
            "material_slots",
            obj,
            "active_material_index",
            rows=2,
            maxrows=3,
        )
    mat = obj.active_material
    if mat is None:
        return
    sub.label(text=mat.name, icon="MATERIAL")
    from .responses import controls as response_controls

    response_controls(sub, mat)
    sub.label(text="Edits the Blender material")
    out = output(mat)
    if not out or out.node.type != "BSDF_PRINCIPLED":
        sub.label(text="Edit in Shader Editor")
        return
    for key in (
        "Base Color",
        "Metallic",
        "Roughness",
        "Alpha",
        "Emission Color",
        "Emission Strength",
        "Coat Weight",
    ):
        socket = out.node.inputs.get(key)
        if socket is None:
            continue
        node = linked(socket)
        if node:
            if node.node.type == "TEX_IMAGE":
                sub.prop(node.node, "image", text=key)
            else:
                sub.label(text=key + " · " + node.node.bl_label)
        else:
            sub.prop(socket, "default_value", text=key, slider=True)
