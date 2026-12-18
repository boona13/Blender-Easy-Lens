# SPDX-License-Identifier: GPL-3.0-or-later
"""Live material draw calls. GPU resources never leave the Blender window."""

from pathlib import Path
import math
import numpy as np
from mathutils import Matrix, Vector
from .surface_nodes import Material, linked
from . import responses

FRAGMENT = Path(__file__).with_name("lighting.glsl").read_text()
MODES = ["PBR", "BASE", "UV", "ALPHA", "NORMAL", "ROUGH", "METAL", "EMIT"]


def program(code, images):
    import gpu

    info = gpu.types.GPUShaderCreateInfo()
    io = gpu.types.GPUStageInterfaceInfo("belSurface")
    for i, (kind, attr, varying) in enumerate(
        [
            ("VEC3", "pos", "eyePoint"),
            ("VEC3", "norm", "eyeNormal"),
            ("VEC2", "uv0", "fUV0"),
            ("VEC2", "uv1", "fUV1"),
        ]
    ):
        info.vertex_in(i, kind, attr)
        io.smooth(kind, varying)
    info.vertex_out(io)
    info.push_constant("MAT4", "projection")
    info.typedef_source("struct BelMaterial { vec4 p[81]; };\nstruct BelLight { vec4 d[22]; };\n")
    info.uniform_buf(0, "BelMaterial", "matProp")
    info.uniform_buf(1, "BelLight", "lightProp")
    for i in range(images):
        info.sampler(i, "FLOAT_2D", "map%d" % i)
    info.sampler(images, "FLOAT_2D", "envTex")
    info.fragment_out(0, "VEC4", "frag")
    info.vertex_source(
        "void main(){eyePoint=pos;eyeNormal=norm;fUV0=uv0;fUV1=uv1;gl_Position=projection*vec4(pos,1.0);}"
    )
    info.fragment_source(FRAGMENT.replace("// MATERIAL", code))
    return gpu.shader.create_from_info(info)


def uniform(data):
    import gpu

    return gpu.types.GPUUniformBuf(data)


def setup_lights(ctx, bank):
    c = ctx.scene.bel
    d = np.zeros((22, 4), "f")
    d[0] = (2**c.ev, c.environment, 0, MODES.index(c.inspect))
    d[2, 3] = c.cutoff if c.blend == "CUT" else -1
    d[3, 3] = c.azimuth / (2 * math.pi)
    lights = []
    rotation = Matrix.Rotation(c.azimuth, 3, "Y")
    if c.light == "SCENE":
        world = ctx.scene.world
        color = tuple(world.color) if world else (0.05,) * 3
        if world and world.node_tree and world.use_nodes:
            out = next(
                (n for n in world.node_tree.nodes if n.type == "OUTPUT_WORLD" and n.is_active_output), None
            )
            bg = linked(out.inputs["Surface"]) if out else None
            if bg and bg.node.type == "BACKGROUND":
                s = bg.node.inputs
                strength = s["Strength"].default_value
                col = linked(s["Color"])
                if col and col.node.type == "TEX_ENVIRONMENT" and col.node.image:
                    bank.environment = col.node.image
                    color = (strength,) * 3
                    d[1, 3] = 1.0
                elif col:
                    bank.warn("Use Background color or Environment Texture")
                else:
                    color = tuple(x * strength for x in s["Color"].default_value[:3])
        d[1, :3] = color
        d[2, :3] = color
        for obj in ctx.scene.objects:
            if obj.type != "LIGHT" or not obj.visible_get():
                continue
            if len(lights) == 6:
                bank.warn("First 6 visible lights")
                break
            src = obj.evaluated_get(ctx.evaluated_depsgraph_get())
            l = src.data
            axis = src.matrix_world.to_quaternion() @ Vector((0, 0, 1))
            axis = Vector((axis.x, axis.z, -axis.y))
            rgb = np.asarray(l.color) * l.energy * c.key
            if l.type == "SUN":
                lights.append(((*axis, 0), (*rgb, min(0.5, l.angle * 0.4)), (0, 0, 0, -1)))
            else:
                # Scene lights use the same object-space fit as the first instance.
                local = bank.light_fit @ src.matrix_world.translation
                radius = l.size * 0.5 if l.type == "AREA" else l.shadow_soft_size
                radius *= bank.light_fit.to_scale().x
                direction = bank.light_fit.to_3x3() @ (src.matrix_world.to_quaternion() @ Vector((0, 0, -1)))
                cone = (
                    math.cos(l.spot_size * 0.5)
                    if l.type == "SPOT"
                    else (-0.001 if l.type == "AREA" else -1.0)
                )
                lights.append(
                    ((*local, 1), (*(rgb * 10000 / (4 * math.pi)), radius), (*direction.normalized(), cone))
                )
    else:
        sky, floor, strip, lamps = PRESETS[c.light]
        d[1, :3] = sky
        d[2, :3] = floor
        d[3, :3] = strip
        for v, color, radius in lamps:
            axis = rotation @ Vector(v).normalized()
            lights.append(((*axis, 0), (*(np.array(color) * c.key), radius), (0, 0, 0, -1)))
    d[0, 2] = len(lights)
    for i, light in enumerate(lights):
        d[4 + 3 * i : 7 + 3 * i] = light
    return d


PRESETS = {
    "STUDIO": (
        (0.52, 0.62, 0.79),
        (0.12, 0.10, 0.16),
        (1.75, 1.75, 1.85),
        [
            ((-0.62, 0.77, 0.76), (2.85, 2.65, 2.48), 0.105),
            ((0.9, 0.15, 0.42), (0.87, 1.22, 1.8), 0.18),
            ((0.34, 0.82, -0.72), (2.4, 2.6, 3.2), 0.075),
        ],
    ),
    "SUN": (
        (0.49, 0.75, 1.12),
        (0.31, 0.18, 0.11),
        (0.62, 0.52, 0.39),
        [((0.73, 0.92, 0.76), (4.3, 3.36, 2.1), 0.014), ((-0.81, 0.07, 0.36), (0.38, 0.62, 1.1), 0.18)],
    ),
    "NEON": (
        (0.17, 0.15, 0.45),
        (0.14, 0.024, 0.096),
        (1.4, 0.58, 1.95),
        [
            ((-0.88, 0.49, 0.41), (0.03, 3.6, 5.2), 0.083),
            ((0.82, 0.3, 0.51), (5.1, 0.14, 1.72), 0.076),
            ((0.13, 0.89, -0.6), (2.67, 1.3, 4.4), 0.06),
        ],
    ),
    "SOFT": (
        (0.85, 0.85, 0.85),
        (0.42, 0.42, 0.42),
        (0.56, 0.56, 0.56),
        [((-0.5, 0.52, 0.86), (1.95, 1.95, 1.95), 0.24), ((0.78, 0.35, 0.75), (0.55, 0.55, 0.55), 0.29)],
    ),
}

POST = """
vec4 lookupBel(vec2 uv, bool before){
    return before ? texture(savedLayer,uv) : texture(overlay,uv);
}
vec3 halo(vec2 uv, bool before){
    vec3 total=vec3(0.);
    for(int j=0;j<24;j++){
        float phi=float(j)*2.39996323;
        float k=(.5+float(j))/24.;
        vec2 delta=vec2(cos(phi),sin(phi))*k*18.0/vec2(textureSize(overlay,0));
        vec3 value=lookupBel(clamp(uv+delta,vec2(.001),vec2(.999)),before).rgb;
        total+=min(vec3(12.),max(vec3(0.),value-1.0))*(1.-k);
    }
    return total*.0833333;
}
vec4 displayLayer(bool before){
    float gain=before?settings.y:bloom;
    vec4 sampleColor=lookupBel(coord,before);
    vec3 rgb=sampleColor.rgb/max(.00001,sampleColor.a);
    vec3 lo=12.92*rgb;
    vec3 hi=1.055*pow(max(rgb,vec3(0.)),vec3(1./2.4))-.055;
    vec3 srgb=mix(lo,hi,step(vec3(.0031308),rgb));
    vec3 glow=gain>0.0?gain*halo(coord,before):vec3(0.);
    return vec4(clamp(srgb,vec3(0.),vec3(1.))*sampleColor.a+glow,sampleColor.a);
}
void main(){
    if(settings.z>2.5){
        vec4 layer=displayLayer(false);
        vec3 src=texture(actorPlate,coord).rgb;
        vec3 bg=mix(src/12.92,pow((src+.055)/1.055,vec3(2.4)),step(vec3(.04045),src));
        vec3 lin=clamp(layer.rgb+(1.-layer.a)*bg,vec3(0.),vec3(1.));
        vec3 liveRGB=mix(lin*12.92,1.055*pow(lin,vec3(1./2.4))-.055,step(vec3(.0031308),lin));
        vec3 snapRGB=texture(snapPlate,coord).rgb;
        {
            vec3 d=abs(liveRGB-snapRGB);
            float m=clamp((max(max(d.r,d.g),d.b)-.045)*2.5,0.,1.);
            vec3 heat=mix(vec3(.05,.045,.11),vec3(.92,.09,.46),min(1.,m*2.));
            frag=vec4(mix(heat,vec3(1.,.87,.18),max(0.,m*2.-1.)),1.);
        }
        return;
    }
    if(settings.z<1.5){frag=displayLayer(coord.x<settings.x);return;}
    vec4 diff=abs(displayLayer(false)-displayLayer(true));
    float mag=clamp(max(max(diff.r,diff.g),max(diff.b,diff.a))*4.,0.,1.);
    vec3 heat=mix(vec3(.06,.05,.13),vec3(.92,.09,.46),min(1.,mag*2.));
    frag=vec4(mix(heat,vec3(1.,.87,.18),max(0.,mag*2.-1.)),1.);
}
"""


def display_shader():
    import gpu

    i = gpu.types.GPUShaderCreateInfo()
    io = gpu.types.GPUStageInterfaceInfo("belDisplay")
    io.smooth("VEC2", "coord")
    i.vertex_in(0, "VEC2", "xy")
    i.vertex_in(1, "VEC2", "st")
    i.vertex_out(io)
    i.push_constant("MAT4", "projection")
    i.push_constant("FLOAT", "bloom")
    i.push_constant("VEC3", "settings")
    i.sampler(1, "FLOAT_2D", "savedLayer")
    i.sampler(2, "FLOAT_2D", "actorPlate")
    i.sampler(3, "FLOAT_2D", "snapPlate")
    i.sampler(0, "FLOAT_2D", "overlay")
    i.fragment_out(0, "VEC4", "frag")
    i.vertex_source("void main(){coord=st;gl_Position=projection*vec4(xy,0.,1.);}")
    i.fragment_source(POST)
    return gpu.shader.create_from_info(i)


def attributes_normals(v, original, matrix):
    if original is not None and matrix is not None:
        try:
            out = original @ np.linalg.inv(matrix[:3, :3])
            return np.ascontiguousarray(out, dtype="f")
        except np.linalg.LinAlgError:
            pass
    n = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    return np.repeat(n[:, None, :], 3, axis=1)


class Renderer:
    def __init__(self):
        self.programs = {}
        self.display = None
        self.stats = ""
        self.reset()

    def reset(self):
        self.surfaces = {}
        self.calls = {}
        self.alpha_calls = []
        self.images = {}
        self.warnings = []
        self.environment = None
        self.light_fit = Matrix.Identity(4)

    def warn(self, note):
        if note not in self.warnings:
            self.warnings.append(note)

    def add(self, src, v, ix, normals, uv, transform, alternate, c, look=None):
        n = attributes_normals(v, normals, transform)
        for index in np.unique(ix):
            mat = src.material_slots[index].material if index < len(src.material_slots) else None
            if look and look[0] == index and look[1]:
                mat = look[1]
            if mat not in self.surfaces:
                self.surfaces[mat] = Material(mat)
            m = self.surfaces[mat]
            if m.warning:
                self.warn(m.name + ": " + m.warning)
            mask = ix == index
            texcoords = []
            for name in m.uv or [""]:
                if name not in uv:
                    if m.uv:
                        self.warn(src.name + " needs UV " + (name or "coordinates"))
                    texcoords.append(np.zeros((int(mask.sum()), 3, 2), "f"))
                else:
                    texcoords.append(uv[name][mask])
            if len(texcoords) == 1:
                texcoords *= 2
            block = (v[mask], n[mask], *texcoords)
            if m.alpha and c.blend == "BLEND" and c.inspect != "ALPHA":
                depth = block[0][:, :, 2].mean(axis=1)
                order = np.argsort(depth)
                self.alpha_calls.append((depth.mean(), m, alternate, [tuple(s[order] for s in block)]))
            else:
                self.calls.setdefault((m, alternate), []).append(block)

    def texture(self, image):
        import gpu

        if image not in self.images:
            self.images[image] = gpu.texture.from_image(image)
        return self.images[image]

    def draw(self, ctx, projection, actor):
        import gpu
        from gpu_extras.batch import batch_for_shader

        c = ctx.scene.bel
        if not self.calls and not self.alpha_calls:
            self.stats = ""
            return
        light = uniform(setup_lights(ctx, self))
        if self.environment:
            env = self.texture(self.environment)
        else:
            if not hasattr(self, "dummy"):
                self.dummy = gpu.types.GPUTexture((1, 1))
            env = self.dummy

        def render(m, alternate, blocks):
            key = m.code, len(m.tex)
            if key not in self.programs:
                if len(self.programs) >= 48:
                    self.programs.pop(next(iter(self.programs)))
                self.programs[key] = program(*key)
            sh = self.programs[key]
            attrs = {
                k: np.ascontiguousarray(np.concatenate(a).reshape(-1, a[0].shape[-1]), dtype="f")
                for k, a in zip(("pos", "norm", "uv0", "uv1"), zip(*blocks))
            }
            batch = batch_for_shader(sh, "TRIS", attrs)
            packed = np.zeros((81, 4), "f")
            if m.values:
                packed[: len(m.values)] = m.values
            packed[80, 0] = float(alternate)
            packed[80, 1:] = responses.sample(m.effect, actor, c)
            params = uniform(packed)
            sh.bind()
            sh.uniform_float("projection", projection)
            sh.uniform_block("matProp", params)
            sh.uniform_block("lightProp", light)
            sh.uniform_sampler("envTex", env)
            for i, image in enumerate(m.tex):
                sh.uniform_sampler("map%d" % i, self.texture(image))
            if m.back:
                gpu.state.face_culling_set("BACK")
            try:
                batch.draw(sh)
            finally:
                if m.back:
                    gpu.state.face_culling_set("NONE")

        for (m, alt), blocks in self.calls.items():
            render(m, alt, blocks)
        if self.alpha_calls:
            gpu.state.depth_mask_set(False)
            gpu.state.blend_set("ALPHA_PREMULT")
            for _, m, alt, blocks in sorted(self.alpha_calls, key=lambda v: v[0]):
                render(m, alt, blocks)
        size = sum(im.size[0] * im.size[1] * (16 if im.is_float else 4) for im in self.images) / 1048576
        self.stats = f"{len(self.surfaces)} mats  /  {len(self.images)} maps  /  ~{size:.1f} MiB"
        if size > c.budget:
            self.warn("Texture budget exceeded")
        self.images.clear()

    def present(self, c, tex, x, y, w, h, bench=None, snap=None, actor=None):
        import gpu
        from gpu_extras.batch import batch_for_shader

        if not self.display:
            self.display = display_shader()
        sh = self.display
        quad = batch_for_shader(
            sh,
            "TRI_STRIP",
            {"xy": [(x, y), (x + w, y), (x, y + h), (x + w, y + h)], "st": [(0, 0), (1, 0), (0, 1), (1, 1)]},
        )
        sh.bind()
        sh.uniform_float(
            "projection", gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
        )
        sh.uniform_float("bloom", float(c.bloom if c.inspect == "PBR" else 0))
        mode = c.inspect_compare if bench else "B"
        settings = (
            c.wipe if mode == "WIPE" else -1.0,
            bench.glow if bench else 0.0,
            2.0 if mode == "DIFF" else 0.0,
        )
        if snap is not None:
            settings = (-1.0, 0.0, 0.0 if c.compare_snap == "WIPE" else 4.0)
        sh.uniform_float("settings", settings)
        sh.uniform_sampler("actorPlate", actor if actor is not None else tex)
        sh.uniform_sampler("snapPlate", snap if snap is not None else tex)
        sh.uniform_sampler("savedLayer", bench.ref if bench else tex)
        sh.uniform_sampler("overlay", tex)
        gpu.state.blend_set("ALPHA_PREMULT")
        quad.draw(sh)
        gpu.state.blend_set("ALPHA")


def linear_premul(colors):
    c = colors.copy()
    rgb = c[:, :3]
    rgb[:] = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4) * c[:, 3:4]
    return c
