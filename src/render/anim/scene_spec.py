"""Scene plans for script-driven animation: vocabulary, LLM director prompt, and the validator.

The LLM only chooses from this vocabulary; validate() repairs or drops anything outside it, so Blender always gets
a scene it can build. Real-world colours (Mars red, Earth blue/green, ...) are fixed in composer.py, not chosen here.
"""

from __future__ import annotations

import copy
import json
import re

BODIES = {
    "star",
    "planet",
    "moon",
    "black_hole",
    "galaxy",
    "telescope",
    "rocket",
    "atom",
    "asteroids",
    "nebula",
}
EFFECTS = {"atmosphere_escape", "stellar_wind", "magnetic_field", "orbit", "comet"}
TYPES = BODIES | EFFECTS
PLACES = [
    "center",
    "left",
    "right",
    "top",
    "bottom",
    "top_left",
    "top_right",
    "bottom_left",
    "bottom_right",
    "far_left",
    "far_right",
    "background",
]
SIZES = ["tiny", "small", "medium", "large", "huge"]
ENUMS = {
    ("planet", "kind"): ["earth", "mars", "gas", "ice", "barren", "lava"],
    ("star", "color"): ["yellow", "orange", "red", "white", "blue"],
    ("nebula", "color"): ["blue", "red", "purple", "green"],
    ("atmosphere_escape", "color"): ["blue", "orange", "white"],
    ("magnetic_field", "color"): ["cyan", "blue", "green"],
}
# reference fields: field -> allowed target types
REFS = {
    "atmosphere_escape": {"target": {"planet", "moon"}, "away_from": {"star", "black_hole"}},
    "stellar_wind": {"from": {"star"}, "to": {"planet", "moon", "comet"}},
    "magnetic_field": {"target": {"planet", "moon", "star"}, "facing": {"star"}},
    "orbit": {"center": {"star", "planet", "black_hole"}},
    "comet": {"away_from": {"star"}},
}
CAMERA = ["push_in", "pull_out", "orbit_left", "orbit_right", "pan_left", "pan_right", "drift"]
HEAVY = {"galaxy", "nebula", "black_hole"}  # at most one of each per scene
MAX_OBJECTS = 6
MAX_LABEL = 28

VOCAB_DOC = """\
Building blocks (type: options):
- star: color yellow|orange|red|white|blue
- planet: kind earth|mars|gas|ice|barren|lava, rings true|false
- moon, black_hole, galaxy, telescope (space telescope), rocket (launching), atom, asteroids (a field of rocks)
- nebula: color blue|red|purple|green (a glowing gas cloud behind everything)
- atmosphere_escape: target=<planet id>, away_from=<star id> (gas streaming off a planet)
- stellar_wind: from=<star id>, to=<planet id> (particles blowing from the star onto the planet)
- magnetic_field: target=<planet id>, shield true|false, facing=<star id> (field lines; shield adds a glowing bow shock)
- orbit: center=<star/planet id> (an orbit ring with a body moving along it)
- comet: away_from=<star id> (tail points away from the star)
Every object: id (short), type, place center|left|right|top|bottom|top_left|top_right|bottom_left|bottom_right|far_left|far_right|background, size tiny|small|medium|large|huge.
Camera: move push_in|pull_out|orbit_left|orbit_right|pan_left|pan_right|drift, focus=<object id>.
label: optional on-screen text, max 3-4 words in the script's language (e.g. a name or a number), or "".
"""

DIRECTOR_PROMPT = """You are the animation director for a Hindi science YouTube Short channel (space and physics).
For each narration line below, design ONE short 3D animated scene that shows exactly what that line says,
using only these building blocks:

{vocab}
Rules:
- Show the idea of the line, literally and scientifically correctly (a planet losing its atmosphere = atmosphere_escape
  from the planet, pointing away from its star; protection = magnetic_field with shield).
- 1 to 5 objects. Big subjects large/medium, placed so they don't overlap (e.g. star top_left, planet bottom_right).
- Consecutive scenes should look different (vary camera move, layout, sizes) but keep the same story world:
  if the story is about one planet and its star, keep that planet's kind and star colour in every scene.
- If a line is an intro/outro or call to follow the channel, show a beautiful wide scene (galaxy or nebula with a planet).
- label: only when a short name or number helps (e.g. "हबल टेलीस्कोप"), else "".

Lines:
{lines}

Answer with JSON only: {{"scenes": [{{"line": 1, "objects": [...], "camera": {{...}}, "label": ""}}, ...]}} with exactly
{n} scenes, one per line, in order."""


def director_prompt(lines: list[str]) -> str:
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(lines))
    return DIRECTOR_PROMPT.format(vocab=VOCAB_DOC, lines=numbered, n=len(lines))


DEFAULT_SCENE = {
    "objects": [
        {"id": "neb", "type": "nebula", "color": "blue"},
        {"id": "p", "type": "planet", "kind": "gas", "place": "center", "size": "large", "rings": True},
    ],
    "camera": {"move": "push_in", "focus": "p"},
    "label": "",
}


def _slug(s: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "", str(s).lower())[:16]
    return s or fallback


def validate(scene: dict, duration: float, prev: dict | None = None) -> tuple[dict, list[str]]:
    """Return a buildable scene and the list of repairs made (for logs / the portal)."""
    notes: list[str] = []
    raw = scene if isinstance(scene, dict) else {}
    objs_in = raw.get("objects") if isinstance(raw.get("objects"), list) else []
    objs: list[dict] = []
    ids: dict[str, dict] = {}
    heavy_seen: set[str] = set()
    for i, o in enumerate(objs_in):
        if not isinstance(o, dict) or o.get("type") not in TYPES:
            notes.append(f"dropped unknown object {o.get('type') if isinstance(o, dict) else o!r}")
            continue
        t = o["type"]
        if t in HEAVY and t in heavy_seen:
            notes.append(f"dropped extra {t}")
            continue
        heavy_seen.add(t if t in HEAVY else "")
        clean = {"type": t, "id": _slug(o.get("id"), f"{t[:4]}{i}")}
        while clean["id"] in ids:
            clean["id"] += "x"
        clean["place"] = o.get("place") if o.get("place") in PLACES else "center"
        clean["size"] = o.get("size") if o.get("size") in SIZES else "medium"
        for (bt, field), allowed in ENUMS.items():
            if bt == t:
                v = o.get(field)
                if v in allowed:
                    clean[field] = v
                elif v is not None:
                    notes.append(f"{t}.{field}={v!r} not allowed")
        if t == "planet":
            clean["rings"] = bool(o.get("rings")) if clean.get("kind") in ("gas", "ice", None) else False
            clean.setdefault("kind", "barren")
        if t == "magnetic_field":
            clean["shield"] = bool(o.get("shield"))
        if t == "asteroids":
            clean["count"] = 12
        for field in REFS.get(t, {}):
            if o.get(field) is not None:
                clean[field] = _slug(o.get(field), "")
        ids[clean["id"]] = clean
        objs.append(clean)
    # resolve references: required ones must point to an object of the right type
    required = {"atmosphere_escape": "target", "stellar_wind": "from", "magnetic_field": "target"}
    keep = []
    for o in objs:
        ok = True
        for field, allowed in REFS.get(o["type"], {}).items():
            ref = o.get(field)
            if ref is None:
                continue
            if ref not in ids or ids[ref]["type"] not in allowed:
                # try the first object of an allowed type
                alt = next((x["id"] for x in objs if x["type"] in allowed), None)
                if alt:
                    o[field] = alt
                    notes.append(f"{o['id']}.{field} -> {alt}")
                else:
                    o.pop(field)
        if o["type"] == "stellar_wind" and "to" not in o:
            alt = next((x["id"] for x in objs if x["type"] in REFS["stellar_wind"]["to"]), None)
            if alt:
                o["to"] = alt
        need = required.get(o["type"])
        if need and need not in o:
            ok = False
        if o["type"] == "stellar_wind" and "to" not in o:
            ok = False
        if ok:
            keep.append(o)
        else:
            notes.append(f"dropped {o['type']} (nothing to attach to)")
    objs = keep
    # bodies must not sit on top of each other
    used = set()
    free = [p for p in PLACES if p not in ("background",)]
    for o in objs:
        if o["type"] in BODIES and o["type"] not in ("nebula", "asteroids", "galaxy"):
            if o["place"] in used:
                new = next((p for p in free if p not in used), o["place"])
                notes.append(f"{o['id']} moved {o['place']} -> {new}")
                o["place"] = new
            used.add(o["place"])
    bodies = [o for o in objs if o["type"] in BODIES]
    if not bodies:
        notes.append("no usable bodies: default scene")
        out = copy.deepcopy(DEFAULT_SCENE)
        objs = out["objects"]
        cam = out["camera"]
        label = ""
    else:
        objs = objs[:MAX_OBJECTS]
        cam_in = raw.get("camera") if isinstance(raw.get("camera"), dict) else {}
        move = cam_in.get("move") if cam_in.get("move") in CAMERA else "push_in"
        focus = cam_in.get("focus") if cam_in.get("focus") in ids else bodies[0]["id"]
        cam = {"move": move, "focus": focus}
        label = str(raw.get("label") or "").strip()
        if len(label) > MAX_LABEL:
            label = label[:MAX_LABEL].rsplit(" ", 1)[0]
            notes.append("label shortened")
    if prev and prev.get("camera", {}).get("move") == cam["move"]:
        alt = [m for m in CAMERA if m != cam["move"]]
        cam["move"] = alt[len(objs) % len(alt)]
        notes.append(f"camera varied -> {cam['move']}")
    return {"duration": round(float(duration), 3), "objects": objs, "camera": cam, "label": label}, notes


def parse_llm(text: str) -> list[dict]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    data = json.loads(m.group(0)) if m else {}
    scenes = data.get("scenes") if isinstance(data, dict) else None
    return scenes if isinstance(scenes, list) else []
