"""Scene composer for Blender: builds one animated scene from a validated JSON spec (see scene_spec.py).

    Blender -b -P composer.py -- <spec.json> <out_dir> [scale]

The spec places building blocks by meaning ("left", "large", "flows from star to planet"), never raw code.
Colours of real bodies are fixed here (Mars is red, Neptune-like ice giants blue), so the LLM can't get them wrong.
"""

import json
import math
import os
import random
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contextlib

import vr_templates as T

FPS = 30
CAM_DIST = 15.0
# visible half-extent at depth 0 for lens 30 on a 9:16 frame (sensor 36 mm on the long side)
HALF_H = CAM_DIST * 18 / 30
HALF_W = HALF_H * 1080 / 1920
PLACES = {
    "center": (0, 0, 0),
    "left": (-0.55, 0, 0),
    "right": (0.55, 0, 0),
    "top": (0, 0, 0.5),
    "bottom": (0, 0, -0.5),
    "top_left": (-0.5, 0, 0.45),
    "top_right": (0.5, 0, 0.45),
    "bottom_left": (-0.5, 0, -0.45),
    "bottom_right": (0.5, 0, -0.45),
    "far_left": (-1.15, 6, 0.1),
    "far_right": (1.15, 6, 0.1),
    "background": (0, 25, 0.25),
}
SIZES = {"tiny": 0.35, "small": 0.8, "medium": 1.5, "large": 2.5, "huge": 4.2}


def place(p):
    fx, dy, fz = PLACES[p]
    return Vector((fx * HALF_W, dy, fz * HALF_H))


# --------------------------------------------------------------------------- small helpers
def drive(socket, expr, index=-1):
    """Animate a node socket with a simple frame expression (safe: no Python execution needed)."""
    fc = socket.driver_add("default_value", index) if index >= 0 else socket.driver_add("default_value")
    fc.driver.type = "SCRIPTED"
    fc.driver.expression = expr
    return fc


def new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = T.node(nt, "ShaderNodeOutputMaterial", (1400, 0))
    return m, nt, out


def glow_out(nt, out, color_sock, strength_sock, alpha_sock):
    em = T.node(nt, "ShaderNodeEmission", (900, 100))
    if isinstance(color_sock, tuple):
        em.inputs["Color"].default_value = (*color_sock, 1)
    else:
        nt.links.new(color_sock, em.inputs["Color"])
    if isinstance(strength_sock, (int, float)):
        em.inputs["Strength"].default_value = strength_sock
    else:
        nt.links.new(strength_sock, em.inputs["Strength"])
    tr = T.node(nt, "ShaderNodeBsdfTransparent", (900, -100))
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(alpha_sock, mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(em.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs[0])


def aim(ob, direction):
    ob.rotation_euler = Vector(direction).normalized().to_track_quat("Z", "Y").to_euler()


def spin(ob, n, deg, axis=2):
    e0 = ob.rotation_euler.copy()
    T.key(ob, 1, rotation_euler=e0)
    e1 = e0.copy()
    e1[axis] += math.radians(deg)
    T.key(ob, n, rotation_euler=e1)
    T.smooth_keys(ob, linear=True)


def no_shadow(*obs):
    """Glowing things must not block the key light (a star would shadow its own planet)."""
    for ob in obs:
        for attr in ("visible_shadow",):
            with contextlib.suppress(AttributeError):
                setattr(ob, attr, False)


def link(ob):
    if ob.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(ob)
    return ob


# --------------------------------------------------------------------------- building blocks
STAR_COLORS = {
    "yellow": (1.0, 0.78, 0.4),
    "orange": (1.0, 0.5, 0.18),
    "red": (1.0, 0.28, 0.12),
    "white": (1.0, 0.95, 0.9),
    "blue": (0.55, 0.7, 1.0),
}


def b_star(o, ctx):
    r, pos = o["r"], o["pos"]
    s = T.sphere(o["id"], r, pos, seg=96)
    col = STAR_COLORS[o.get("color", "yellow")]
    m, nt, out = new_mat("star")
    tc = T.node(nt, "ShaderNodeTexCoord", (-900, 0))
    noi = T.node(nt, "ShaderNodeTexNoise", (-700, 0), Scale=4.0, Detail=10.0, Roughness=0.6)
    T.noise4d(noi, o["seed"])
    drive(noi.inputs["W"], f"frame*0.006+{o['seed']}")
    nt.links.new(tc.outputs["Object"], noi.inputs["Vector"])
    cr = T.ramp(
        nt,
        [(0.25, tuple(c * 0.45 for c in col)), (0.55, col), (0.8, tuple(min(1, c * 1.25) for c in col))],
        (-400, 0),
    )
    nt.links.new(noi.outputs["Fac"], cr.inputs[0])
    em = T.node(nt, "ShaderNodeEmission", (300, 0), Strength=1.7)
    nt.links.new(cr.outputs[0], em.inputs["Color"])
    nt.links.new(em.outputs[0], out.inputs[0])
    s.data.materials.append(m)
    # corona: a larger shell glowing at its silhouette
    c = T.sphere(o["id"] + "_corona", r * 1.5, pos, seg=64)
    cm, nt, out = new_mat("corona")
    lw = T.node(nt, "ShaderNodeLayerWeight", (-300, 0), Blend=0.5)
    a = T.mth(nt, "POWER", T.mth(nt, "SUBTRACT", va=1.0, b=lw.outputs["Facing"]), vb=5.0)
    glow_out(nt, out, col, T.mth(nt, "MULTIPLY", a, vb=2.5), T.mth(nt, "MULTIPLY", a, vb=0.7))
    T.blended(cm)
    c.data.materials.append(cm)
    no_shadow(s, c)
    spin(s, ctx["n"], 12)


PLANET_KINDS = {
    "gas": T.PALETTES["gas"],
    "ice": T.PALETTES["ice"],
    "mars": T.PALETTES["mars"],
    "barren": [
        (0.0, (0.22, 0.2, 0.19)),
        (0.45, (0.42, 0.38, 0.34)),
        (0.75, (0.58, 0.53, 0.47)),
        (1.0, (0.3, 0.27, 0.25)),
    ],
    "lava": [(0.0, (0.05, 0.04, 0.04)), (0.6, (0.12, 0.09, 0.08)), (1.0, (0.2, 0.15, 0.12))],
    "earth": None,
}
ATMO = {
    "gas": (0.9, 0.75, 0.55),
    "ice": (0.4, 0.7, 1.0),
    "mars": (1.0, 0.55, 0.35),
    "barren": (0.6, 0.6, 0.65),
    "lava": (1.0, 0.35, 0.1),
    "earth": (0.35, 0.6, 1.0),
}


def b_planet(o, ctx):
    kind, r, pos = o.get("kind", "barren"), o["r"], o["pos"]
    pl = T.sphere(o["id"], r, pos, seg=160)
    m = bpy.data.materials.new("surface")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.85
    tc = T.node(nt, "ShaderNodeTexCoord", (-1100, 0))
    if kind == "earth":
        land = T.node(nt, "ShaderNodeTexNoise", (-800, 0), Scale=0.8, Detail=14.0, Roughness=0.6)
        T.noise4d(land, o["seed"])
        nt.links.new(tc.outputs["Object"], land.inputs["Vector"])
        col = T.ramp(
            nt,
            [
                (0.0, (0.02, 0.07, 0.25)),
                (0.52, (0.04, 0.16, 0.42)),
                (0.535, (0.2, 0.32, 0.12)),
                (0.62, (0.36, 0.38, 0.18)),
                (0.72, (0.5, 0.42, 0.3)),
            ],
            (-500, 0),
        )
        nt.links.new(land.outputs["Fac"], col.inputs[0])
        cl = T.node(nt, "ShaderNodeTexNoise", (-800, -300), Scale=3.0, Detail=10.0)
        T.noise4d(cl, o["seed"] + 7)
        nt.links.new(tc.outputs["Object"], cl.inputs["Vector"])
        cmask = T.ramp(nt, [(0.5, (0, 0, 0)), (0.68, (1, 1, 1))], (-500, -300))
        nt.links.new(cl.outputs["Fac"], cmask.inputs[0])
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        nt.links.new(cmask.outputs[0], mix.inputs[0])
        nt.links.new(col.outputs[0], mix.inputs[6])
        mix.inputs[7].default_value = (0.95, 0.95, 0.97, 1)
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    else:
        if kind in ("gas", "ice"):
            tex = T.node(
                nt,
                "ShaderNodeTexWave",
                (-700, 0),
                Scale=0.9 / r * 3 if kind == "gas" else 0.6 / r * 3,
                Distortion=3.5,
                Detail=3.0,
                **{"Detail Scale": 1.5},
            )
            tex.bands_direction = "Z"
        else:
            tex = T.node(nt, "ShaderNodeTexNoise", (-700, 0), Scale=2.5 / r * 3, Detail=15.0, Roughness=0.62)
            T.noise4d(tex, o["seed"])
        nt.links.new(tc.outputs["Object"], tex.inputs["Vector"])
        col = T.ramp(nt, PLANET_KINDS[kind], (-400, 0))
        nt.links.new(tex.outputs["Fac"], col.inputs[0])
        nt.links.new(col.outputs[0], bsdf.inputs["Base Color"])
        if kind in ("barren", "mars", "lava"):  # craters
            vor = T.node(nt, "ShaderNodeTexVoronoi", (-700, -350), Scale=6.0 / r * 3)
            nt.links.new(tc.outputs["Object"], vor.inputs["Vector"])
            bump = T.node(nt, "ShaderNodeBump", (-200, -350), Strength=0.35)
            nt.links.new(vor.outputs["Distance"], bump.inputs["Height"])
            nt.links.new(bump.outputs[0], bsdf.inputs["Normal"])
        if kind == "lava":  # glowing cracks
            vor2 = T.node(nt, "ShaderNodeTexVoronoi", (-700, -600), Scale=1.6 / r * 3)
            vor2.feature = "DISTANCE_TO_EDGE"
            nt.links.new(tc.outputs["Object"], vor2.inputs["Vector"])
            crack = T.ramp(nt, [(0.0, (1.0, 0.35, 0.05)), (0.012, (0, 0, 0))], (-400, -600))
            nt.links.new(vor2.outputs["Distance"], crack.inputs[0])
            nt.links.new(crack.outputs[0], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 6.0
    pl.data.materials.append(m)
    if not o.get("no_atmosphere"):
        atm = T.sphere(o["id"] + "_atmo", r * 1.035, pos, seg=96)
        am, nt, out = new_mat("atmo")
        lw = T.node(nt, "ShaderNodeLayerWeight", (-200, 0), Blend=0.35)
        glow_out(
            nt,
            out,
            ATMO[kind],
            3.0 if kind != "barren" else 1.2,
            T.mth(nt, "POWER", lw.outputs["Facing"], vb=4.0),
        )
        T.blended(am)
        atm.data.materials.append(am)
        no_shadow(atm)
    if o.get("rings"):
        rings = T.annulus(o["id"] + "_rings", r * 1.35, r * 2.3)
        rings.location = pos
        rm, nt, out = new_mat("rings")
        rr_, _ = T.polar(nt)
        w = T.node(nt, "ShaderNodeTexNoise", (-400, 0), Scale=1.0, Detail=6.0)
        w.noise_dimensions = "1D"
        nt.links.new(
            T.mth(nt, "ADD", T.mth(nt, "MULTIPLY", rr_, vb=3.5 * 3 / r), vb=float(o["seed"])), w.inputs["W"]
        )
        rr = T.ramp(
            nt, [(0.3, (0.2, 0.17, 0.13)), (0.5, (0.75, 0.66, 0.52)), (0.62, (0.92, 0.85, 0.72))], (-150, 0)
        )
        nt.links.new(w.outputs["Fac"], rr.inputs[0])
        d = T.node(nt, "ShaderNodeBsdfDiffuse", (200, 100))
        nt.links.new(rr.outputs[0], d.inputs["Color"])
        tr = T.node(nt, "ShaderNodeBsdfTransparent", (200, -100))
        mix = nt.nodes.new("ShaderNodeMixShader")
        alpha = T.ramp(nt, [(0.35, (0, 0, 0)), (0.6, (0.85, 0.85, 0.85))], (300, -250))
        nt.links.new(w.outputs["Fac"], alpha.inputs[0])
        nt.links.new(alpha.outputs[0], mix.inputs[0])
        nt.links.new(tr.outputs[0], mix.inputs[1])
        nt.links.new(d.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs[0])
        T.blended(rm)
        rings.data.materials.append(rm)
        rings.rotation_euler = (math.radians(18), math.radians(-6), 0)
    pl.rotation_euler = (math.radians(o["seed"] % 20 - 10), 0, 0)
    spin(pl, ctx["n"], 16 if kind != "gas" else 24)


def b_moon(o, ctx):
    o = dict(o, kind="barren", no_atmosphere=True)
    b_planet(o, ctx)


def b_black_hole(o, ctx):
    R, pos, seed = o["r"] * 0.5, o["pos"], o["seed"]
    rig = link(bpy.data.objects.new(o["id"], None))
    rig.location = pos
    hole = T.sphere(o["id"] + "_hole", R)
    hm, _, _ = T.emission_mat("void", (0, 0, 0), 0.0)
    hole.data.materials.append(hm)
    disk = T.annulus(o["id"] + "_disk", 1.45 * R, 7.0 * R)
    disk.data.materials.append(T.disk_material("diskmat", 14.0, 1.45 * R, 7.0 * R, seed=seed))
    disk.rotation_euler = (math.radians(6), 0, 0)
    halo = T.annulus(o["id"] + "_halo", 1.06 * R, 2.6 * R)
    halo.data.materials.append(T.disk_material("halomat", 9.0, 1.06 * R, 2.6 * R, seed=seed + 3, streak=26.0))
    halo.rotation_euler = (math.radians(90), 0, 0)
    halo.location = (0, 0.4 * R, 0)
    bpy.ops.mesh.primitive_torus_add(
        major_radius=1.03 * R,
        minor_radius=0.006 * R,
        major_segments=256,
        minor_segments=12,
        rotation=(math.radians(90), 0, 0),
    )
    ring = bpy.context.active_object
    ring.data.materials.append(T.emission_mat("photon", (1.0, 0.7, 0.4), 6.0)[0])
    for ob in (hole, disk, halo, ring):
        ob.parent = rig
    spin(disk, ctx["n"], 40)


def b_galaxy(o, ctx):
    before = set(bpy.data.objects)
    world = bpy.context.scene.world
    T.galaxy(bpy.context.scene, ctx["seconds"], o["seed"])
    bpy.context.scene.world = world
    # T.galaxy adds its own camera: remove it, keep the rig, then place and scale the rig
    for ob in set(bpy.data.objects) - before:
        if ob.type == "CAMERA" or ob.name.startswith("target"):
            bpy.data.objects.remove(ob)
    rig = bpy.data.objects["galaxy_rig"]
    rig.name = o["id"]
    s = o["r"] / 9.0
    rig.scale = (s, s, s)
    rig.location = o["pos"]
    base = rig.rotation_euler.copy()
    base.x += math.radians(62)
    ad = rig.animation_data
    if ad:
        rig.animation_data_clear()
    rig.rotation_euler = base
    spin(rig, ctx["n"], -18)


NEBULA = {
    "blue": [(0.15, 0.35, 1.0), (0.55, 0.2, 0.9)],
    "red": [(1.0, 0.25, 0.2), (1.0, 0.55, 0.25)],
    "purple": [(0.6, 0.2, 1.0), (1.0, 0.3, 0.6)],
    "green": [(0.2, 0.9, 0.6), (0.2, 0.5, 1.0)],
}


def b_nebula(o, ctx):
    cols = NEBULA[o.get("color", "blue")]
    rnd = random.Random(o["seed"])
    for i in range(3):
        bpy.ops.mesh.primitive_plane_add(
            size=1,
            location=(rnd.uniform(-4, 4), 30 + i * 12, rnd.uniform(-6, 6)),
            rotation=(math.radians(90), 0, rnd.uniform(-0.3, 0.3)),
        )
        p = bpy.context.active_object
        p.scale = (60 + i * 15, 60 + i * 15, 1)
        m, nt, out = new_mat("neb")
        tc = T.node(nt, "ShaderNodeTexCoord", (-1100, 0))
        mp = T.node(nt, "ShaderNodeMapping", (-900, 0))
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        drive(mp.inputs["Location"], f"frame*0.0006*({i}+1)", 0)
        noi = T.node(
            nt, "ShaderNodeTexNoise", (-700, 0), Scale=2.2 + i, Detail=12.0, Roughness=0.62, Distortion=0.6
        )
        T.noise4d(noi, o["seed"] + i)
        nt.links.new(mp.outputs[0], noi.inputs["Vector"])
        den = T.mth(
            nt,
            "POWER",
            T.mth(nt, "MAXIMUM", T.mth(nt, "SUBTRACT", noi.outputs["Fac"], vb=0.45), vb=0.0),
            vb=1.6,
        )
        # fade towards the plane edges
        r, _ = T.polar(nt, (-1100, -400))
        edge = T.mth(nt, "MAXIMUM", T.mth(nt, "SUBTRACT", va=1.0, b=T.mth(nt, "MULTIPLY", r, vb=2.0)), vb=0.0)
        den = T.mth(nt, "MULTIPLY", den, edge)
        cr = T.ramp(nt, [(0.0, cols[i % 2]), (1.0, cols[(i + 1) % 2])], (-300, 300))
        nt.links.new(noi.outputs["Color"], cr.inputs[0])
        glow_out(
            nt,
            out,
            cr.outputs[0],
            T.mth(nt, "MULTIPLY", den, vb=9.0 * o.get("strength", 1.0)),
            T.mth(nt, "MINIMUM", T.mth(nt, "MULTIPLY", den, vb=6.0), vb=1.0),
        )
        T.blended(m)
        p.data.materials.append(m)
        no_shadow(p)


def rock_mesh(name, r, seed):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=r)
    ob = bpy.context.active_object
    ob.name = name
    rnd = random.Random(seed)
    for v in ob.data.vertices:
        v.co *= 1 + rnd.uniform(-0.18, 0.18)
    ob.scale = (rnd.uniform(0.7, 1.3), rnd.uniform(0.7, 1.3), rnd.uniform(0.6, 1.1))
    return ob


def rock_mat():
    m = bpy.data.materials.new("rock")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (0.32, 0.29, 0.26, 1)
    bsdf.inputs["Roughness"].default_value = 0.95
    tc = T.node(nt, "ShaderNodeTexCoord", (-700, -300))
    noi = T.node(nt, "ShaderNodeTexNoise", (-500, -300), Scale=6.0, Detail=12.0)
    nt.links.new(tc.outputs["Object"], noi.inputs["Vector"])
    bump = T.node(nt, "ShaderNodeBump", (-200, -300), Strength=0.6)
    nt.links.new(noi.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs[0], bsdf.inputs["Normal"])
    return m


def b_asteroids(o, ctx):
    rnd = random.Random(o["seed"])
    m = rock_mat()
    c = o["pos"]
    for i in range(o.get("count", 14)):
        p = c + Vector(
            (rnd.uniform(-1, 1) * HALF_W * 1.1, rnd.uniform(-5, 6), rnd.uniform(-1, 1) * HALF_H * 0.6)
        )
        rk = rock_mesh(f"{o['id']}_{i}", rnd.uniform(0.12, 0.55) * o["r"] / 1.5, o["seed"] + i)
        rk.location = p
        rk.data.materials.append(m)
        bpy.ops.object.shade_smooth()
        T.key(rk, 1, location=p, rotation_euler=(rnd.random() * 6, rnd.random() * 6, rnd.random() * 6))
        T.key(
            rk,
            ctx["n"],
            location=p + Vector((rnd.uniform(-1.5, -0.5), rnd.uniform(-1, 1), 0)),
            rotation_euler=(rnd.random() * 9, rnd.random() * 9, rnd.random() * 9),
        )
        T.smooth_keys(rk, linear=True)


def tail_material(name, col, strength, flow, seed):
    """A cone that streams outward (local +Z): moving streaks that fade with length and radius."""
    m, nt, out = new_mat(name)
    tc = T.node(nt, "ShaderNodeTexCoord", (-1300, 0))
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    mp = T.node(nt, "ShaderNodeMapping", (-1100, 300))
    mp.inputs["Scale"].default_value = (3.2, 3.2, 0.45)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    drive(mp.inputs["Location"], f"-frame*{flow}", 2)
    noi = T.node(nt, "ShaderNodeTexNoise", (-800, 300), Scale=1.6, Detail=3.0, Roughness=0.5)
    T.noise4d(noi, seed)
    nt.links.new(mp.outputs[0], noi.inputs["Vector"])
    streak = T.mth(
        nt, "POWER", T.mth(nt, "MAXIMUM", T.mth(nt, "SUBTRACT", noi.outputs["Fac"], vb=0.42), vb=0.0), vb=1.5
    )
    # z: 0 at the planet end (cone base is at local -Z => Generated z = 0) -> 1 far end
    along = T.ramp(
        nt,
        [(0.0, (0.0, 0, 0)), (0.06, (1, 1, 1)), (0.45, (0.45, 0.45, 0.45)), (1.0, (0, 0, 0))],
        (-800, -100),
    )
    nt.links.new(sep.outputs[2], along.inputs[0])
    asep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(along.outputs[0], asep.inputs[0])
    lw = T.node(nt, "ShaderNodeLayerWeight", (-800, -400), Blend=0.5)
    soft = T.mth(nt, "POWER", T.mth(nt, "SUBTRACT", va=1.0, b=lw.outputs["Facing"]), vb=1.2)
    den = T.mth(nt, "MULTIPLY", T.mth(nt, "MULTIPLY", streak, asep.outputs[0]), soft)
    den = T.mth(nt, "MULTIPLY", den, vb=2.5)
    glow_out(
        nt,
        out,
        col,
        T.mth(nt, "MULTIPLY", den, vb=strength),
        T.mth(nt, "MINIMUM", T.mth(nt, "MULTIPLY", den, vb=6.0), vb=1.0),
    )
    T.blended(m)
    m.use_backface_culling = False
    return m


def cone_between(name, base, direction, r1, r2, length):
    d = Vector(direction).normalized()
    bpy.ops.mesh.primitive_cone_add(
        vertices=96,
        radius1=r1,
        radius2=r2,
        depth=length,
        end_fill_type="NOTHING",
        location=base + d * (length / 2),
    )
    ob = bpy.context.active_object
    ob.name = name
    aim(ob, d)
    bpy.ops.object.shade_smooth()
    no_shadow(ob)
    return ob


def b_atmosphere_escape(o, ctx):
    tgt = ctx["objs"][o["target"]]
    src = ctx["objs"].get(o.get("away_from"))
    away = (tgt["pos"] - src["pos"]) if src else Vector((1, 0.3, 0.2))
    r = tgt["r"]
    cone = cone_between(o["id"], tgt["pos"], away, r * 1.02, r * 2.6, r * 6)
    col = {"blue": (0.35, 0.65, 1.0), "orange": (1.0, 0.55, 0.25), "white": (0.85, 0.9, 1.0)}[
        o.get("color", "blue")
    ]
    cone.data.materials.append(tail_material("escape", col, 5.0 * o.get("strength", 1.0), 0.035, o["seed"]))


def b_comet(o, ctx):
    r, pos = o["r"] * 0.35, o["pos"]
    nuc = rock_mesh(o["id"], r, o["seed"])
    nuc.location = pos
    nuc.data.materials.append(rock_mat())
    coma = T.sphere(o["id"] + "_coma", r * 1.5, pos, seg=48)
    cm, nt, out = new_mat("coma")
    lw = T.node(nt, "ShaderNodeLayerWeight", (-300, 0), Blend=0.5)
    a = T.mth(nt, "POWER", T.mth(nt, "SUBTRACT", va=1.0, b=lw.outputs["Facing"]), vb=3.0)
    glow_out(nt, out, (0.7, 0.9, 1.0), T.mth(nt, "MULTIPLY", a, vb=5.0), a)
    no_shadow(coma)
    T.blended(cm)
    coma.data.materials.append(cm)
    src = ctx["objs"].get(o.get("away_from"))
    away = (pos - src["pos"]) if src else Vector((1.0, 0.6, 0.35))
    tail = cone_between(o["id"] + "_tail", pos, away, r * 2.2, r * 9, r * 40)
    tail.data.materials.append(tail_material("ctail", (0.7, 0.85, 1.0), 4.0, 0.05, o["seed"]))
    rig = link(bpy.data.objects.new(o["id"] + "_rig", None))
    for ob in (nuc, coma, tail):
        ob.parent = rig
        ob.matrix_parent_inverse = rig.matrix_world.inverted()
    move = -away.normalized() * 1.6
    T.key(rig, 1, location=Vector((0, 0, 0)))
    T.key(rig, ctx["n"], location=move)
    T.smooth_keys(rig, linear=True)


def b_stellar_wind(o, ctx):
    a, b = ctx["objs"][o["from"]], ctx["objs"][o["to"]]
    d = b["pos"] - a["pos"]
    start = a["pos"] + d.normalized() * a["r"] * 1.1
    length = max(0.5, d.length - a["r"] * 1.1 - b["r"] * 0.2)
    rad = b["r"] * 1.9
    cone = cone_between(o["id"], start, d, rad * 0.55, rad, length)
    cone.data.materials.append(
        tail_material("wind", (1.0, 0.7, 0.35), 3.5 * o.get("strength", 1.0), 0.06, o["seed"])
    )


def curve_obj(name, pts_list, bevel, mat):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = bevel
    cu.bevel_resolution = 3
    for pts in pts_list:
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for p, q in zip(sp.points, pts, strict=False):
            p.co = (*q, 1)
    ob = link(bpy.data.objects.new(name, cu))
    ob.data.materials.append(mat)
    return ob


def b_magnetic_field(o, ctx):
    tgt = ctx["objs"][o["target"]]
    R, c = tgt["r"], tgt["pos"]
    col = {"cyan": (0.3, 0.9, 1.0), "blue": (0.3, 0.5, 1.0), "green": (0.3, 1.0, 0.6)}[o.get("color", "cyan")]
    m, nt, out = new_mat("field")
    tc = T.node(nt, "ShaderNodeTexCoord", (-900, 0))
    mp = T.node(nt, "ShaderNodeMapping", (-700, 0))
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    drive(mp.inputs["Location"], "frame*0.04", 2)
    wave = T.node(nt, "ShaderNodeTexWave", (-500, 0), Scale=1.2, Distortion=0.0)
    wave.bands_direction = "Z"
    nt.links.new(mp.outputs[0], wave.inputs["Vector"])
    pulse = T.mth(nt, "ADD", T.mth(nt, "MULTIPLY", wave.outputs["Fac"], vb=0.8), vb=0.35)
    glow_out(nt, out, col, T.mth(nt, "MULTIPLY", pulse, vb=5.0), T.mth(nt, "MINIMUM", pulse, vb=1.0))
    T.blended(m)
    lines = []
    for L in (1.7, 2.4, 3.3):
        th0 = math.asin(min(1.0, math.sqrt(1.02 / L)))
        for k in range(8):
            ph = 2 * math.pi * k / 8 + L
            pts = []
            for i in range(81):
                th = th0 + (math.pi - 2 * th0) * i / 80
                rr = L * R * math.sin(th) ** 2
                pts.append(
                    (rr * math.sin(th) * math.cos(ph), rr * math.sin(th) * math.sin(ph), rr * math.cos(th))
                )
            lines.append(pts)
    ob = curve_obj(o["id"], lines, 0.012 * R, m)
    ob.location = c
    no_shadow(ob)
    ob.rotation_euler = (math.radians(12), math.radians(8), 0)
    spin(ob, ctx["n"], 25)
    if o.get("shield"):
        src = ctx["objs"].get(o.get("facing"))
        d = (src["pos"] - c).normalized() if src else Vector((-1, 0, 0))
        bs = T.sphere(o["id"] + "_bow", R * 3.2, c + d * R * 0.6, seg=96)
        bs.scale = (1, 1, 1)
        sm, nt, out = new_mat("bow")
        lw = T.node(nt, "ShaderNodeLayerWeight", (-300, 0), Blend=0.25)
        tcb = T.node(nt, "ShaderNodeTexCoord", (-700, -300))
        dp = nt.nodes.new("ShaderNodeVectorMath")
        dp.operation = "DOT_PRODUCT"
        dp.inputs[1].default_value = tuple(d)
        nt.links.new(tcb.outputs["Normal"], dp.inputs[0])
        front = T.mth(nt, "POWER", T.mth(nt, "MAXIMUM", dp.outputs["Value"], vb=0.0), vb=1.5)
        a = T.mth(nt, "MULTIPLY", T.mth(nt, "POWER", lw.outputs["Facing"], vb=2.5), front)
        glow_out(
            nt,
            out,
            col,
            T.mth(nt, "MULTIPLY", a, vb=6.0),
            T.mth(nt, "MINIMUM", T.mth(nt, "MULTIPLY", a, vb=2.0), vb=1.0),
        )
        T.blended(sm)
        bs.data.materials.append(sm)
        no_shadow(bs)


def b_orbit(o, ctx):
    tgt = ctx["objs"].get(o.get("center"))
    c = tgt["pos"] if tgt else o["pos"]
    R = o["r"] * 2.2
    bpy.ops.mesh.primitive_torus_add(
        major_radius=R,
        minor_radius=0.015,
        major_segments=256,
        minor_segments=8,
        location=c,
        rotation=(math.radians(72), 0, 0),
    )
    ring = bpy.context.active_object
    ring.name = o["id"]
    ring.data.materials.append(T.emission_mat("orbit", (0.6, 0.8, 1.0), 2.5)[0])
    body = T.sphere(o["id"] + "_body", 0.18 * max(1, o["r"] / 1.5), seg=32)
    body.data.materials.append(T.emission_mat("ob", (1.0, 0.95, 0.85), 6.0)[0])
    piv = link(bpy.data.objects.new(o["id"] + "_piv", None))
    piv.location = c
    piv.rotation_euler = (math.radians(72), 0, 0)
    body.parent = piv
    body.location = (R, 0, 0)
    spin(piv, ctx["n"], 120)


def metal(color=(0.75, 0.76, 0.78), rough=0.3):
    m = bpy.data.materials.new("metal")
    m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Metallic"].default_value = 1.0
    b.inputs["Roughness"].default_value = rough
    return m


def satin(color, metallic=0.25):
    m = metal(color, 0.4)
    m.node_tree.nodes.get("Principled BSDF").inputs["Metallic"].default_value = metallic
    return m


def panel_mat():
    m = bpy.data.materials.new("panel")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes.get("Principled BSDF")
    tc = T.node(nt, "ShaderNodeTexCoord", (-700, 0))
    br = T.node(
        nt,
        "ShaderNodeTexBrick",
        (-500, 0),
        Scale=6.0,
        Color1=(0.05, 0.1, 0.35, 1),
        Color2=(0.08, 0.15, 0.45, 1),
        Mortar=(0.6, 0.6, 0.65, 1),
    )
    nt.links.new(tc.outputs["UV"], br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Metallic"].default_value = 0.3
    b.inputs["Roughness"].default_value = 0.35
    return m


def b_telescope(o, ctx):
    s, pos = o["r"] / 1.5, o["pos"]
    rig = link(bpy.data.objects.new(o["id"], None))
    rig.location = pos
    parts = []
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64, radius=0.6 * s, depth=3.2 * s, rotation=(0, math.radians(90), 0)
    )
    tube = bpy.context.active_object
    tube.data.materials.append(satin((0.82, 0.83, 0.86)))
    parts.append(tube)
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=0.62 * s,
        depth=0.08 * s,
        location=(1.6 * s, 0, 0),
        rotation=(0, math.radians(90), 0),
    )
    rim = bpy.context.active_object
    rim.data.materials.append(T.emission_mat("aperture", (0.02, 0.02, 0.03), 0.0)[0])
    parts.append(rim)
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=64,
        radius=0.5 * s,
        depth=1.0 * s,
        location=(-2.0 * s, 0, 0),
        rotation=(0, math.radians(90), 0),
    )
    aft = bpy.context.active_object
    aft.data.materials.append(satin((0.75, 0.6, 0.3), 0.5))
    parts.append(aft)
    pm = panel_mat()
    for side in (-1, 1):
        bpy.ops.mesh.primitive_plane_add(size=1, location=(-0.4 * s, side * 1.9 * s, 0))
        p = bpy.context.active_object
        p.scale = (1.1 * s, 2.4 * s, 1)
        p.rotation_euler = (math.radians(90), 0, 0)
        p.data.materials.append(pm)
        parts.append(p)
    for p in parts:
        bpy.ops.object.select_all(action="DESELECT")
        p.parent = rig
    rig.rotation_euler = (math.radians(15), math.radians(-10), math.radians(-35))
    spin(rig, ctx["n"], 14)


def b_rocket(o, ctx):
    s, pos = o["r"] / 1.5, o["pos"]
    rig = link(bpy.data.objects.new(o["id"], None))
    rig.location = pos
    white = metal((0.9, 0.9, 0.9), 0.4)
    white.node_tree.nodes.get("Principled BSDF").inputs["Metallic"].default_value = 0.2
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=0.35 * s, depth=3.0 * s)
    body = bpy.context.active_object
    body.data.materials.append(white)
    bpy.ops.mesh.primitive_cone_add(vertices=64, radius1=0.35 * s, depth=0.9 * s, location=(0, 0, 1.95 * s))
    nose = bpy.context.active_object
    nose.data.materials.append(metal((0.85, 0.3, 0.15), 0.4))
    parts = [body, nose]
    for k in range(4):
        a = k * math.pi / 2
        bpy.ops.mesh.primitive_cube_add(
            size=1, location=(0.42 * s * math.cos(a), 0.42 * s * math.sin(a), -1.25 * s), rotation=(0, 0, a)
        )
        f = bpy.context.active_object
        f.scale = (0.3 * s, 0.03 * s, 0.5 * s)
        f.data.materials.append(metal((0.85, 0.3, 0.15), 0.4))
        parts.append(f)
    flame = cone_between(o["id"] + "_flame", Vector((0, 0, -1.5 * s)), (0, 0, -1), 0.3 * s, 0.05 * s, 2.2 * s)
    flame.data.materials.append(tail_material("flame", (1.0, 0.6, 0.25), 12.0, 0.12, o["seed"]))
    parts.append(flame)
    for p in parts:
        p.parent = rig
    rig.rotation_euler = (0, math.radians(-25), 0)
    up = Vector((math.sin(math.radians(25)), 0, math.cos(math.radians(25))))
    T.key(rig, 1, location=pos)
    T.key(rig, ctx["n"], location=pos + up * 2.2 * s)
    T.smooth_keys(rig)


def b_atom(o, ctx):
    s, pos = o["r"] / 1.5, o["pos"]
    rnd = random.Random(o["seed"])
    rig = link(bpy.data.objects.new(o["id"], None))
    rig.location = pos
    pr = T.emission_mat("proton", (1.0, 0.35, 0.25), 3.0)[0]
    ne = T.emission_mat("neutron", (0.6, 0.7, 0.9), 2.0)[0]
    for i in range(14):
        b = T.sphere(
            f"{o['id']}_n{i}",
            0.17 * s,
            (rnd.gauss(0, 0.16 * s), rnd.gauss(0, 0.16 * s), rnd.gauss(0, 0.16 * s)),
            seg=24,
        )
        b.data.materials.append(pr if i % 2 else ne)
        b.parent = rig
    em = T.emission_mat("electron", (0.4, 0.85, 1.0), 10.0)[0]
    om = T.emission_mat("orb", (0.35, 0.6, 1.0), 1.5)[0]
    for k in range(3):
        piv = link(bpy.data.objects.new(f"{o['id']}_p{k}", None))
        piv.parent = rig
        piv.rotation_euler = (math.radians(70), 0, math.radians(60 * k))
        bpy.ops.mesh.primitive_torus_add(
            major_radius=1.6 * s, minor_radius=0.012 * s, major_segments=192, minor_segments=8
        )
        t = bpy.context.active_object
        t.data.materials.append(om)
        t.parent = piv
        spinner = link(bpy.data.objects.new(f"{o['id']}_s{k}", None))
        spinner.parent = piv
        e = T.sphere(f"{o['id']}_e{k}", 0.09 * s, seg=24)
        e.data.materials.append(em)
        e.parent = spinner
        e.location = (1.6 * s, 0, 0)
        spinner.rotation_euler = (0, 0, k * 2.1)
        spin(spinner, ctx["n"], 360 * ctx["seconds"] / 3.0)
    spin(rig, ctx["n"], 30, axis=2)


BLOCKS = {
    "star": b_star,
    "planet": b_planet,
    "moon": b_moon,
    "black_hole": b_black_hole,
    "galaxy": b_galaxy,
    "nebula": b_nebula,
    "asteroids": b_asteroids,
    "comet": b_comet,
    "atmosphere_escape": b_atmosphere_escape,
    "stellar_wind": b_stellar_wind,
    "magnetic_field": b_magnetic_field,
    "orbit": b_orbit,
    "telescope": b_telescope,
    "rocket": b_rocket,
    "atom": b_atom,
}
# bodies first (others refer to them)
BODY_TYPES = (
    "star",
    "planet",
    "moon",
    "black_hole",
    "galaxy",
    "telescope",
    "rocket",
    "atom",
    "nebula",
    "asteroids",
)


# --------------------------------------------------------------------------- lighting + camera
def lights(spec, objs):
    star = next((o for o in spec["objects"] if o["type"] == "star"), None)
    sun = bpy.data.lights.new("key", "SUN")
    sun.energy = 4.5
    ob = link(bpy.data.objects.new("key", sun))
    if star:
        bodies = [o for o in spec["objects"] if o["type"] in ("planet", "moon", "telescope", "rocket")]
        tgt = bodies[0]["pos"] if bodies else Vector((0, 0, 0))
        d = (tgt - star["pos"]).normalized()
        d.y = max(d.y, 0.55)  # keep the lit side facing the camera even when the star is behind
    else:
        d = Vector((0.6, 1.0, -0.45))  # from the front-left, above
    ob.rotation_euler = d.normalized().to_track_quat("-Z", "Y").to_euler()
    fill = bpy.data.lights.new("fill", "SUN")
    fill.energy = 0.45
    fill.color = (0.5, 0.6, 1.0)
    fo = link(bpy.data.objects.new("fill", fill))
    fo.rotation_euler = (-d).normalized().to_track_quat("-Z", "Y").to_euler()


def camera(spec, objs, n):
    cam_spec = spec.get("camera", {})
    move = cam_spec.get("move", "push_in")
    focus = objs.get(cam_spec.get("focus"))
    fpos = focus["pos"] if focus else Vector((0, 0, 0))
    # frame the focus a little but keep the layout of the scene readable
    look = fpos * 0.35
    cam, _tgt = T.camera(bpy.context.scene, (0, -CAM_DIST, 0), look, lens=30)
    elev = math.radians(cam_spec.get("elevation", 6))
    base = Vector((0, -CAM_DIST * math.cos(elev), CAM_DIST * math.sin(elev)))
    if move == "push_in":
        a, b = base * 1.08, look + (base - look) * 0.78
    elif move == "pull_out":
        a, b = look + (base - look) * 0.78, base * 1.08
    elif move in ("orbit_left", "orbit_right"):
        sgn = 1 if move == "orbit_left" else -1
        rot = math.radians(14) * sgn
        a = Vector(
            (
                base.x * math.cos(-rot) - base.y * math.sin(-rot),
                base.x * math.sin(-rot) + base.y * math.cos(-rot),
                base.z,
            )
        )
        b = Vector(
            (
                base.x * math.cos(rot) - base.y * math.sin(rot),
                base.x * math.sin(rot) + base.y * math.cos(rot),
                base.z,
            )
        )
    elif move in ("pan_left", "pan_right"):
        sgn = -1 if move == "pan_left" else 1
        a, b = base + Vector((-sgn * 1.2, 0, 0)), base + Vector((sgn * 1.2, 0, 0))
    else:  # drift
        a, b = base, base * 0.96 + Vector((0.3, 0, 0.15))
    T.key(cam, 1, location=a)
    T.key(cam, n, location=b)
    T.smooth_keys(cam)


def build(spec):
    sc = T.reset()
    seconds = spec["duration"]
    n = max(2, round(seconds * FPS))
    bg = spec.get("background", {})
    T.starfield(
        sc,
        density=bg.get("star_density", 140),
        strength=bg.get("star_strength", 8.0),
        tint={
            "blue": (0.01, 0.015, 0.05),
            "red": (0.04, 0.01, 0.015),
            "purple": (0.03, 0.01, 0.05),
            "none": (0.0, 0.0, 0.0),
        }[bg.get("tint", "blue")],
    )
    objs = {}
    ctx = {"n": n, "seconds": seconds, "objs": objs}
    rnd = random.Random(spec.get("seed", 1))
    ordered = sorted(spec["objects"], key=lambda o: 0 if o["type"] in BODY_TYPES else 1)
    for i, o in enumerate(ordered):
        o = dict(o)
        o.setdefault("id", f"{o['type']}{i}")
        o["seed"] = rnd.randrange(1, 999)
        o["r"] = SIZES[o.get("size", "medium")]
        o["pos"] = place(o.get("place", "center"))
        objs[o["id"]] = o
    for o in list(objs.values()):
        BLOCKS[o["type"]](o, ctx)
    lights({"objects": list(objs.values())}, objs)
    camera(spec, objs, n)
    return sc, seconds


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :]
    with open(argv[0]) as fh:
        spec = json.load(fh)
    out_dir = argv[1]
    scale = float(argv[2]) if len(argv) > 2 else 1.0
    sc, seconds = build(spec)
    T.setup_render(sc, out_dir, seconds, scale)
    if len(argv) > 3:  # still frames for checking: comma list of frame numbers
        for f in argv[3].split(","):
            sc.frame_set(int(f))
            sc.render.filepath = f"{out_dir.rstrip('/')}/still_{int(f):04d}.png"
            bpy.ops.render.render(write_still=True)
    else:
        bpy.ops.render.render(animation=True)
