"""Vigyan Rahasya animated clip templates for Blender (run headless):

    Blender -b -P vr_templates.py -- <template> <out_dir> [seed] [seconds] [scale]

Renders PNG frames (1080x1920 @30fps by default) into out_dir. Everything is procedural and original.
Templates: blackhole, galaxy, planet.
"""

import contextlib
import math
import random
import sys

import bpy
from mathutils import Vector

FPS = 30


# ----------------------------------------------------------------------------- helpers
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    return sc


def setup_render(sc, out_dir, seconds, scale):
    sc.render.resolution_x, sc.render.resolution_y = 1080, 1920
    sc.render.resolution_percentage = int(scale * 100)
    sc.render.fps = FPS
    sc.frame_start, sc.frame_end = 1, int(seconds * FPS)
    sc.render.image_settings.file_format = "PNG"
    sc.render.filepath = out_dir.rstrip("/") + "/f_"
    with contextlib.suppress(AttributeError):
        sc.eevee.taa_render_samples = 24
    try:
        sc.view_settings.view_transform = "AgX"
        sc.view_settings.look = "AgX - Punchy"
    except TypeError:
        with contextlib.suppress(TypeError):
            sc.view_settings.view_transform = "Filmic"


def node(nt, kind, loc=(0, 0), **inputs):
    n = nt.nodes.new(kind)
    n.location = loc
    for k, v in inputs.items():
        n.inputs[k].default_value = v
    return n


def ramp(nt, stops, loc=(0, 0)):
    r = nt.nodes.new("ShaderNodeValToRGB")
    r.location = loc
    els = r.color_ramp.elements
    while len(els) > len(stops):
        els.remove(els[-1])
    while len(els) < len(stops):
        els.new(0.5)
    for el, (pos, col) in zip(els, stops, strict=False):
        el.position = pos
        el.color = (*col, 1.0) if len(col) == 3 else col
    return r


def emission_mat(name, color=(1, 1, 1), strength=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (400, 0))
    em = node(nt, "ShaderNodeEmission", (200, 0))
    em.inputs["Color"].default_value = (*color, 1)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs[0], out.inputs[0])
    return m, nt, em


def noise4d(n, seed):
    n.noise_dimensions = "4D"
    n.inputs["W"].default_value = float(seed) * 1.37


def blended(m):
    for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND")):
        with contextlib.suppress(AttributeError, TypeError):
            setattr(m, attr, val)


def starfield(sc, density=140.0, strength=9.0, tint=(0.02, 0.015, 0.05)):
    w = bpy.data.worlds.new("stars")
    sc.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputWorld", (800, 0))
    bg = node(nt, "ShaderNodeBackground", (600, 0))
    tc = node(nt, "ShaderNodeTexCoord", (-600, 0))
    vor = node(nt, "ShaderNodeTexVoronoi", (-400, 0))
    vor.inputs["Scale"].default_value = density
    with contextlib.suppress(TypeError):
        vor.feature = "F1"
    nt.links.new(tc.outputs["Generated"], vor.inputs["Vector"])
    # stars: tiny distance -> bright point
    r = ramp(nt, [(0.0, (1, 1, 1)), (0.05, (0.35, 0.35, 0.35)), (0.11, (0, 0, 0))], (-200, 0))
    nt.links.new(vor.outputs["Distance"], r.inputs[0])
    # keep only some cells
    cell = ramp(
        nt,
        [
            (0.0, (0, 0, 0)),
            (0.62, (0, 0, 0)),
            (0.63, (0.25, 0.28, 0.35)),
            (0.85, (0.6, 0.6, 0.6)),
            (0.95, (1, 0.95, 0.85)),
        ],
        (-200, -250),
    )
    nt.links.new(vor.outputs["Color"], cell.inputs[0])
    mul = nt.nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    mul.location = (100, 0)
    mul.inputs[0].default_value = 1.0
    nt.links.new(r.outputs[0], mul.inputs[6])
    nt.links.new(cell.outputs[0], mul.inputs[7])
    # faint nebula haze
    noi = node(nt, "ShaderNodeTexNoise", (-400, 300), Scale=2.2, Detail=8.0)
    nt.links.new(tc.outputs["Generated"], noi.inputs["Vector"])
    haze = ramp(nt, [(0.35, (0, 0, 0)), (0.75, tint)], (-200, 300))
    nt.links.new(noi.outputs["Fac"], haze.inputs[0])
    add = nt.nodes.new("ShaderNodeMix")
    add.data_type = "RGBA"
    add.blend_type = "ADD"
    add.location = (350, 100)
    add.inputs[0].default_value = 1.0
    stars_scaled = nt.nodes.new("ShaderNodeMix")
    stars_scaled.data_type = "RGBA"
    stars_scaled.blend_type = "MULTIPLY"
    stars_scaled.inputs[0].default_value = 1.0
    stars_scaled.inputs[7].default_value = (strength, strength, strength, 1)
    nt.links.new(mul.outputs[2], stars_scaled.inputs[6])
    nt.links.new(stars_scaled.outputs[2], add.inputs[6])
    nt.links.new(haze.outputs[0], add.inputs[7])
    nt.links.new(add.outputs[2], bg.inputs["Color"])
    nt.links.new(bg.outputs[0], out.inputs[0])


def camera(sc, loc, target, lens=35):
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = lens
    cam_data.clip_end = 500
    cam = bpy.data.objects.new("cam", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.location = loc
    tgt = bpy.data.objects.new("target", None)
    sc.collection.objects.link(tgt)
    tgt.location = target
    c = cam.constraints.new("TRACK_TO")
    c.target = tgt
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    return cam, tgt


def key(obj, frame, **props):
    for k, v in props.items():
        setattr(obj, k, v)
        obj.keyframe_insert(k, frame=frame)


def smooth_keys(obj, linear=False):
    ad = obj.animation_data
    if not ad or not ad.action:
        return
    fcurves = getattr(ad.action, "fcurves", None)
    if fcurves is None:  # Blender 5 layered actions
        try:
            fcurves = [
                fc
                for layer in ad.action.layers
                for strip in layer.strips
                for bag in strip.channelbags
                for fc in bag.fcurves
            ]
        except AttributeError:
            return
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR" if linear else "SINE"
            if not linear:
                kp.easing = "EASE_IN_OUT"


def annulus(name, r_in, r_out, seg=256):
    import bmesh

    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    inner = [
        bm.verts.new((r_in * math.cos(a), r_in * math.sin(a), 0))
        for a in (2 * math.pi * i / seg for i in range(seg))
    ]
    outer = [
        bm.verts.new((r_out * math.cos(a), r_out * math.sin(a), 0))
        for a in (2 * math.pi * i / seg for i in range(seg))
    ]
    for i in range(seg):
        j = (i + 1) % seg
        bm.faces.new((inner[i], outer[i], outer[j], inner[j]))
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def sphere(name, r, loc=(0, 0, 0), seg=96):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=seg, ring_count=seg // 2)
    ob = bpy.context.active_object
    ob.name = name
    bpy.ops.object.shade_smooth()
    return ob


# ----------------------------------------------------------------------------- black hole
def mth(nt, op, a=None, b=None, loc=(0, 0), va=None, vb=None):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.location = loc
    for i, (sock, val) in enumerate(((a, va), (b, vb))):
        if sock is not None:
            nt.links.new(sock, n.inputs[i])
        elif val is not None:
            n.inputs[i].default_value = val
    return n.outputs[0]


def polar(nt, loc=(-900, 0)):
    """(radius, angle) sockets from the object's own coordinates."""
    tc = node(nt, "ShaderNodeTexCoord", loc)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    r = mth(
        nt,
        "SQRT",
        mth(
            nt,
            "ADD",
            mth(nt, "MULTIPLY", sep.outputs[0], sep.outputs[0]),
            mth(nt, "MULTIPLY", sep.outputs[1], sep.outputs[1]),
        ),
    )
    th = mth(nt, "ARCTAN2", sep.outputs[1], sep.outputs[0])
    return r, th


def disk_material(name, strength, r_in, r_out, seed=0, streak=18.0):
    """Accretion disk: hot white-gold inner edge, streaky turbulent gas swirling outward to deep red."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (1400, 0))
    r, th = polar(nt)
    # normalised radius 0 (inner edge) .. 1 (outer edge)
    t = mth(nt, "MULTIPLY", mth(nt, "SUBTRACT", r, vb=r_in), vb=1.0 / (r_out - r_in))
    # streaks: noise stretched along the orbit (angle) direction
    cx = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(mth(nt, "MULTIPLY", r, vb=streak), cx.inputs[0])
    nt.links.new(mth(nt, "MULTIPLY", th, vb=1.6), cx.inputs[1])
    noi = node(nt, "ShaderNodeTexNoise", (0, -300), Scale=1.0, Detail=12.0, Roughness=0.62)
    noise4d(noi, seed)
    nt.links.new(cx.outputs[0], noi.inputs["Vector"])
    gas = mth(nt, "POWER", noi.outputs["Fac"], vb=2.2)
    fall = ramp(
        nt,
        [
            (0.0, (0, 0, 0)),
            (0.015, (1, 1, 1)),
            (0.18, (0.55, 0.55, 0.55)),
            (0.6, (0.12, 0.12, 0.12)),
            (1.0, (0, 0, 0)),
        ],
        (200, 200),
    )
    nt.links.new(t, fall.inputs[0])
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(fall.outputs[0], sep.inputs[0])
    bright = mth(nt, "MULTIPLY", mth(nt, "MULTIPLY", gas, vb=2.4), sep.outputs[0])
    col = ramp(
        nt,
        [
            (0.0, (0.55, 0.04, 0.0)),
            (0.35, (1.0, 0.35, 0.04)),
            (0.7, (1.0, 0.75, 0.38)),
            (1.0, (1.0, 0.97, 0.9)),
        ],
        (600, 200),
    )
    nt.links.new(mth(nt, "SUBTRACT", va=1.0, b=t), col.inputs[0])
    em = node(nt, "ShaderNodeEmission", (900, 100))
    nt.links.new(col.outputs[0], em.inputs["Color"])
    nt.links.new(mth(nt, "MULTIPLY", bright, vb=strength), em.inputs["Strength"])
    tr = node(nt, "ShaderNodeBsdfTransparent", (900, -100))
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(mth(nt, "MINIMUM", mth(nt, "MULTIPLY", bright, vb=3.0), vb=1.0), mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(em.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs[0])
    blended(m)
    return m


def blackhole(sc, seconds, seed):
    rnd = random.Random(seed)
    starfield(sc, density=rnd.uniform(110, 160), tint=(0.03, 0.01, 0.05))
    R = 1.0
    hole = sphere("hole", R)
    hm, _, _hem = emission_mat("void", (0, 0, 0), 0.0)
    hole.data.materials.append(hm)
    tilt = math.radians(rnd.uniform(4, 9))
    disk = annulus("disk", 1.45 * R, 7.0 * R)
    disk.data.materials.append(disk_material("diskmat", 14.0, 1.45 * R, 7.0 * R, seed=seed))
    disk.rotation_euler = (tilt, 0, 0)
    # lensed far side of the disk: a halo ring standing up behind the hole
    halo = annulus("halo", 1.06 * R, 2.6 * R)
    halo.data.materials.append(disk_material("halomat", 9.0, 1.06 * R, 2.6 * R, seed=seed + 3, streak=26.0))
    halo.rotation_euler = (math.radians(90), 0, 0)
    halo.location = (0, 0.4, 0)
    # photon ring
    bpy.ops.mesh.primitive_torus_add(
        major_radius=1.03 * R,
        minor_radius=0.006,
        major_segments=256,
        minor_segments=12,
        location=(0, 0, 0),
        rotation=(math.radians(90), 0, 0),
    )
    ring = bpy.context.active_object
    rm, _, _ = emission_mat("photon", (1.0, 0.7, 0.4), 6.0)
    ring.data.materials.append(rm)
    n = int(seconds * FPS)
    spin = math.radians(rnd.uniform(25, 45)) * (1 if rnd.random() < 0.5 else -1)
    for ob, z in ((disk, spin), (halo, 0)):
        key(ob, 1, rotation_euler=ob.rotation_euler.copy())
        e = ob.rotation_euler.copy()
        if ob is disk:
            e.z += z
        key(ob, n, rotation_euler=e)
        smooth_keys(ob, linear=True)
    # halo shimmer via its own spin around its axis (y in world after the 90° tilt)
    key(halo, 1, rotation_euler=(math.radians(90), 0, 0))
    key(halo, n, rotation_euler=(math.radians(90), spin * 0.6, 0))
    smooth_keys(halo, linear=True)
    cam, _tgt = camera(sc, (0, -16, 1.7), (0, 0, 0.15), lens=30)
    key(cam, 1, location=Vector((rnd.uniform(-0.6, 0.6), -17, 1.9)))
    key(cam, n, location=Vector((rnd.uniform(-0.3, 0.3), -11.5, 1.25)))
    smooth_keys(cam)


# ----------------------------------------------------------------------------- galaxy
def galaxy(sc, seconds, seed):
    import bmesh

    rnd = random.Random(seed)
    starfield(sc, density=170, strength=6.0, tint=(0.01, 0.01, 0.03))
    me = bpy.data.meshes.new("galaxy")
    bm = bmesh.new()
    col_layer = bm.verts.layers.float_color.new("Col")
    arms = rnd.choice([2, 2, 3, 4])
    twist = rnd.uniform(3.2, 4.4)
    count = 60000
    core = (1.0, 0.72, 0.38)
    arm_col = (0.3, 0.48, 1.0)
    pink = (1.0, 0.35, 0.6)
    for _ in range(count):
        r = min(10.0, rnd.expovariate(1 / 2.6))
        arm = rnd.randrange(arms)
        th = arm * 2 * math.pi / arms + twist * math.log(1 + r) + rnd.gauss(0, 0.32 / (0.4 + r * 0.15))
        x, y = r * math.cos(th), r * math.sin(th)
        z = rnd.gauss(0, 0.12 * math.exp(-r / 4) + 0.03)
        t = min(1.0, r / 4.0)
        c = tuple(core[i] * (1 - t) + arm_col[i] * t for i in range(3))
        if r > 1.5 and rnd.random() < 0.035:
            c = pink
        s = rnd.uniform(0.006, 0.02) * (1.5 if r < 1 else 1.0)
        # octahedron
        vs = [
            bm.verts.new((x + dx * s, y + dy * s, z + dz * s))
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
        ]
        for v in vs:
            v[col_layer] = (*c, 1.0)
        px, nx, py, ny, pz, nz = vs
        for a, b in ((px, py), (py, nx), (nx, ny), (ny, px)):
            bm.faces.new((a, b, pz))
            bm.faces.new((b, a, nz))
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("galaxy", me)
    sc.collection.objects.link(ob)
    m = bpy.data.materials.new("stars")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (400, 0))
    em = node(nt, "ShaderNodeEmission", (200, 0))
    at = nt.nodes.new("ShaderNodeAttribute")
    at.attribute_name = "Col"
    nt.links.new(at.outputs["Color"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 3.2
    nt.links.new(em.outputs[0], out.inputs[0])
    ob.data.materials.append(m)
    galaxy_twist, galaxy_arms = twist, arms
    # glowing core + soft disk haze
    c = sphere("core", 0.55, seg=48)
    cm, _, _ = emission_mat("core", (1.0, 0.8, 0.55), 14.0)
    c.data.materials.append(cm)
    c.scale = (1, 1, 0.45)
    haze = annulus("haze", 0.2, 9.0, seg=128)
    hm = bpy.data.materials.new("haze")
    hm.use_nodes = True
    nt = hm.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (1400, 0))
    r, th = polar(nt)
    # spiral arm glow: cos(arms * (theta - twist*ln(1+r)))
    phase = mth(
        nt,
        "MULTIPLY",
        mth(
            nt,
            "SUBTRACT",
            th,
            mth(
                nt,
                "MULTIPLY",
                mth(nt, "LOGARITHM", mth(nt, "ADD", r, vb=1.0), vb=2.718281828),
                vb=galaxy_twist,
            ),
        ),
        vb=float(galaxy_arms),
    )
    arm = mth(
        nt, "POWER", mth(nt, "MULTIPLY", mth(nt, "ADD", mth(nt, "COSINE", phase), vb=1.0), vb=0.5), vb=3.0
    )
    radial = mth(nt, "EXPONENT", mth(nt, "MULTIPLY", r, vb=-0.42))
    core = mth(nt, "EXPONENT", mth(nt, "MULTIPLY", r, vb=-2.2))
    glow = mth(
        nt,
        "ADD",
        mth(nt, "MULTIPLY", mth(nt, "MULTIPLY", arm, radial), vb=2.6),
        mth(nt, "MULTIPLY", core, vb=6.0),
    )
    edge = ramp(nt, [(0.0, (1, 1, 1)), (0.55, (0.6, 0.6, 0.6)), (0.95, (0, 0, 0))], (400, -200))
    nt.links.new(mth(nt, "DIVIDE", r, vb=9.0), edge.inputs[0])
    esep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(edge.outputs[0], esep.inputs[0])
    glow = mth(nt, "MULTIPLY", glow, esep.outputs[0])
    tint = ramp(
        nt, [(0.0, (0.25, 0.35, 0.9)), (0.35, (0.55, 0.5, 0.85)), (1.0, (1.0, 0.82, 0.55))], (600, 200)
    )
    nt.links.new(core, tint.inputs[0])
    em = node(nt, "ShaderNodeEmission", (900, 0))
    nt.links.new(tint.outputs[0], em.inputs["Color"])
    nt.links.new(glow, em.inputs["Strength"])
    tr = node(nt, "ShaderNodeBsdfTransparent", (900, -200))
    add = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(em.outputs[0], add.inputs[0])
    nt.links.new(tr.outputs[0], add.inputs[1])
    nt.links.new(add.outputs[0], out.inputs[0])
    blended(hm)
    haze.data.materials.append(hm)
    group = bpy.data.objects.new("galaxy_rig", None)
    sc.collection.objects.link(group)
    for o in (ob, c, haze):
        o.parent = group
    group.rotation_euler = (math.radians(rnd.uniform(-8, 8)), math.radians(rnd.uniform(-8, 8)), 0)
    n = int(seconds * FPS)
    spin = math.radians(rnd.uniform(14, 22))
    key(group, 1, rotation_euler=group.rotation_euler.copy())
    e = group.rotation_euler.copy()
    e.z -= spin
    key(group, n, rotation_euler=e)
    smooth_keys(group, linear=True)
    elev = rnd.uniform(0.55, 0.9)
    cam, _ = camera(sc, (0, -15, 9), (0, 0, 0), lens=28)
    key(cam, 1, location=Vector((0, -18 * math.cos(elev * 0.6), 18 * math.sin(elev))))
    key(cam, n, location=Vector((1.5, -12 * math.cos(elev * 0.6), 10.5 * math.sin(elev))))
    smooth_keys(cam)


# ----------------------------------------------------------------------------- planet
PALETTES = {
    "gas": [
        (0.0, (0.55, 0.38, 0.25)),
        (0.3, (0.92, 0.82, 0.65)),
        (0.55, (0.75, 0.5, 0.3)),
        (0.8, (0.95, 0.9, 0.8)),
        (1.0, (0.6, 0.42, 0.3)),
    ],
    "ice": [
        (0.0, (0.15, 0.35, 0.6)),
        (0.4, (0.45, 0.7, 0.9)),
        (0.7, (0.75, 0.9, 1.0)),
        (1.0, (0.3, 0.55, 0.8)),
    ],
    "mars": [
        (0.0, (0.35, 0.12, 0.06)),
        (0.45, (0.72, 0.32, 0.15)),
        (0.75, (0.85, 0.55, 0.35)),
        (1.0, (0.5, 0.2, 0.1)),
    ],
}


def planet(sc, seconds, seed):
    rnd = random.Random(seed)
    starfield(sc, density=140, strength=8.0, tint=(0.015, 0.01, 0.04))
    kind = rnd.choice(list(PALETTES))
    P = 3.0
    pl = sphere("planet", P, seg=192)
    m = bpy.data.materials.new("surface")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    tc = node(nt, "ShaderNodeTexCoord", (-900, 0))
    noi = node(nt, "ShaderNodeTexNoise", (-700, -200), Scale=1.6, Detail=12.0)
    noise4d(noi, seed)
    nt.links.new(tc.outputs["Object"], noi.inputs["Vector"])
    if kind == "mars":
        tex = node(nt, "ShaderNodeTexNoise", (-500, 0), Scale=2.5, Detail=15.0, Roughness=0.62)
        nt.links.new(tc.outputs["Object"], tex.inputs["Vector"])
        fac = tex.outputs["Fac"]
    else:
        wave = node(
            nt,
            "ShaderNodeTexWave",
            (-500, 0),
            Scale=0.9 if kind == "gas" else 0.6,
            Distortion=3.5,
            Detail=3.0,
            **{"Detail Scale": 1.5},
        )
        wave.bands_direction = "Z"
        nt.links.new(tc.outputs["Object"], wave.inputs["Vector"])
        fac = wave.outputs["Fac"]
    col = ramp(nt, PALETTES[kind], (-250, 0))
    nt.links.new(fac, col.inputs[0])
    nt.links.new(col.outputs[0], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.85
    pl.data.materials.append(m)
    # atmosphere rim
    atm = sphere("atmo", P * 1.035, seg=128)
    am = bpy.data.materials.new("atmo")
    am.use_nodes = True
    nt = am.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (700, 0))
    lw = node(nt, "ShaderNodeLayerWeight", (-200, 0), Blend=0.35)
    em = node(nt, "ShaderNodeEmission", (200, 100))
    em.inputs["Color"].default_value = (0.35, 0.6, 1.0, 1) if kind != "mars" else (1.0, 0.55, 0.35, 1)
    em.inputs["Strength"].default_value = 3.0
    tr = node(nt, "ShaderNodeBsdfTransparent", (200, -100))
    mix = nt.nodes.new("ShaderNodeMixShader")
    mix.location = (450, 0)
    nt.links.new(mth(nt, "POWER", lw.outputs["Facing"], vb=4.0), mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(em.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs[0])
    blended(am)
    atm.data.materials.append(am)
    if kind == "gas" or rnd.random() < 0.3:
        rings = annulus("rings", P * 1.35, P * 2.3)
        rm = bpy.data.materials.new("rings")
        rm.use_nodes = True
        nt = rm.node_tree
        nt.nodes.clear()
        out = node(nt, "ShaderNodeOutputMaterial", (800, 0))
        rr_, _ = polar(nt)
        w = node(nt, "ShaderNodeTexNoise", (-400, 0), Scale=1.0, Detail=6.0)
        w.noise_dimensions = "1D"
        w.inputs["W"].default_value = 0.0
        nt.links.new(mth(nt, "ADD", mth(nt, "MULTIPLY", rr_, vb=3.5), vb=float(seed)), w.inputs["W"])
        rr = ramp(
            nt, [(0.3, (0.2, 0.17, 0.13)), (0.5, (0.75, 0.66, 0.52)), (0.62, (0.92, 0.85, 0.72))], (-150, 0)
        )
        nt.links.new(w.outputs["Fac"], rr.inputs[0])
        d = node(nt, "ShaderNodeBsdfDiffuse", (200, 100))
        nt.links.new(rr.outputs[0], d.inputs["Color"])
        tr = node(nt, "ShaderNodeBsdfTransparent", (200, -100))
        mix = nt.nodes.new("ShaderNodeMixShader")
        mix.location = (500, 0)
        alpha = ramp(nt, [(0.35, (0, 0, 0)), (0.6, (0.85, 0.85, 0.85))], (300, -250))
        nt.links.new(w.outputs["Fac"], alpha.inputs[0])
        nt.links.new(alpha.outputs[0], mix.inputs[0])
        nt.links.new(tr.outputs[0], mix.inputs[1])
        nt.links.new(d.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs[0])
        blended(rm)
        rings.data.materials.append(rm)
        rings.rotation_euler = (math.radians(rnd.uniform(12, 22)), math.radians(rnd.uniform(-10, 10)), 0)
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy = 4.5
    sun_ob = bpy.data.objects.new("sun", sun)
    sc.collection.objects.link(sun_ob)
    sun_ob.rotation_euler = Vector((1.0, -0.35, -0.15)).normalized().to_track_quat("-Z", "Y").to_euler()
    n = int(seconds * FPS)
    key(pl, 1, rotation_euler=(math.radians(rnd.uniform(-15, 15)), 0, 0))
    key(pl, n, rotation_euler=(pl.rotation_euler.x, 0, math.radians(rnd.uniform(10, 18))))
    smooth_keys(pl, linear=True)
    side = rnd.choice([-1, 1])
    cam, tgt = camera(sc, (0, -16, 1), (0, 0, 0), lens=35)
    key(cam, 1, location=Vector((side * 7, -19, 2.5)))
    key(cam, n, location=Vector((side * 2.5, -11, 0.6)))
    smooth_keys(cam)
    key(tgt, 1, location=Vector((side * 1.5, 0, 0)))
    key(tgt, n, location=Vector((0, 0, 0)))
    smooth_keys(tgt)


TEMPLATES = {"blackhole": blackhole, "galaxy": galaxy, "planet": planet}

if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    name, out_dir = argv[0], argv[1]
    seed = int(argv[2]) if len(argv) > 2 else 1
    seconds = float(argv[3]) if len(argv) > 3 else 5.0
    scale = float(argv[4]) if len(argv) > 4 else 1.0
    sc = reset()
    TEMPLATES[name](sc, seconds, seed)
    setup_render(sc, out_dir, seconds, scale)
    bpy.ops.render.render(animation=True)
