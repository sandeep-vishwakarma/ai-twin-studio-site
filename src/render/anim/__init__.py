"""Script-driven 3D animation (Blender) for space/physics Shorts.

One animated scene per narration line:
  1. a cloud writer (never this Mac's model: it would not fit in memory next to Blender) designs each scene
     from a small vocabulary of building blocks (scene_spec.py);
  2. scene_spec.validate() repairs or drops anything outside the vocabulary, so Blender always gets a scene
     it can build;
  3. Blender renders each scene (blender/composer.py) and ffmpeg gives it a soft cinematic finish.

Anything that goes wrong raises AnimationError; the caller then uses stock footage instead.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from src.llm import LLMError
from src.media import MediaError, run
from src.render.anim import scene_spec as S

log = logging.getLogger(__name__)

BLENDER_DIR = Path(__file__).parent / "blender"
FPS = 30
SCENE_TIMEOUT_S = 20 * 60  # a heavy 7-second scene takes ~6 minutes
MAX_DEFAULT_SHARE = 0.4  # more than this many lines the vocabulary couldn't show: use stock footage instead
SOURCE = "3d-animation (Blender, made for this video)"
# bloom glow, light grain, vignette (graded on full-quality frames, before the video's own encode)
FINISH = (
    "[0:v]format=gbrp,split[base][g];"
    "[g]curves=all='0/0 0.7/0 1/1',gblur=sigma=22,split[g1][g2];[g2]gblur=sigma=70[g3];"
    "[g1][g3]blend=all_mode=screen[glow];"
    "[base][glow]blend=all_mode=screen:all_opacity=0.45,"
    "vignette=angle=PI/4.5,noise=alls=5:allf=t,format=yuv420p[v]"
)


class AnimationError(RuntimeError):
    pass


class SceneObject(BaseModel):
    id: str
    type: str
    place: str = "center"
    size: str = "medium"
    kind: str = ""
    color: str = ""
    rings: bool = False
    shield: bool = False
    target: str = ""
    away_from: str = ""
    facing: str = ""
    center: str = ""
    from_: str = Field("", alias="from")
    to: str = ""
    model_config = {"populate_by_name": True}


class Camera(BaseModel):
    move: str = "push_in"
    focus: str = ""


class Scene(BaseModel):
    line: int
    objects: list[SceneObject]
    camera: Camera
    label: str = ""


class AnimationPlan(BaseModel):
    fits: bool = Field(
        True, description="false if these building blocks can't show what this script is about"
    )
    scenes: list[Scene] = []


class _NoMac:
    """Animation plans never load a model on this Mac (it would compete with Blender for memory)."""

    model = "off (animation plans are cloud-only)"

    def structured(self, *a, **k):
        raise LLMError("no cloud writer available; animation plans don't use the Mac model")

    def unload(self) -> None:
        pass


def cloud_writer(settings):
    from src.ai_writer import ChainLLM

    return ChainLLM(settings, _NoMac())


FIT_RULE = """
First decide if these building blocks can honestly show what this script is about (space, stars, planets,
moons, comets, galaxies, black holes, telescopes, rockets, atoms). If the script is mainly about something
else (the human body, animals, history, technology on Earth, ...), answer {"fits": false, "scenes": []}.
"""


def plan_scenes(llm, lines: list[str], durations: list[float]) -> list[dict]:
    """Validated, buildable scene specs, one per line. Raises AnimationError if the script doesn't suit."""
    try:
        plan = llm.structured(
            "You are a precise animation director. Reply with JSON only.",
            [{"role": "user", "content": S.director_prompt(lines) + "\n" + FIT_RULE}],
            AnimationPlan,
            0.4,
        )
    except LLMError as e:
        raise AnimationError(f"no scene plan: {e}") from e
    if not plan.fits:
        raise AnimationError("the director says the building blocks can't show this topic")
    raw = []
    for sc in plan.scenes:
        d = sc.model_dump(by_alias=True)
        d["objects"] = [{k: v for k, v in o.items() if v not in ("", None)} for o in d["objects"]]
        raw.append(d)
    specs, prev, defaults = [], None, 0
    for i, seconds in enumerate(durations):
        scene = next((s for s in raw if s.get("line") == i + 1), raw[i] if i < len(raw) else {})
        spec, notes = S.validate(scene, seconds, prev)
        if any(n.startswith("no usable bodies") for n in notes):
            defaults += 1
        if notes:
            log.info("animation scene %s repaired: %s", i + 1, "; ".join(notes))
        spec["seed"] = 100 + i
        specs.append(spec)
        prev = spec
    if durations and defaults / len(durations) > MAX_DEFAULT_SHARE:
        raise AnimationError(f"{defaults} of {len(durations)} scenes had nothing usable")
    return specs


def _blender(settings) -> str:
    path = Path(settings.blender_bin).expanduser()
    if not path.exists():
        raise AnimationError(f"Blender not found at {path}")
    return str(path)


def render_scene(blender: str, spec: dict, work: Path, out: Path) -> Path:
    """One scene: Blender frames -> graded H.264 clip. Skipped if this exact spec was already rendered."""
    key = hashlib.sha1(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]
    stamp = out.with_suffix(".key")
    if out.exists() and stamp.exists() and stamp.read_text() == key:
        return out
    frames = work / f"frames_{out.stem}"
    shutil.rmtree(frames, ignore_errors=True)
    frames.mkdir(parents=True)
    spec_file = work / f"{out.stem}.json"
    spec_file.write_text(json.dumps(spec, ensure_ascii=False, indent=1))
    logf = work / f"{out.stem}.log"
    try:
        with logf.open("w") as fh:
            subprocess.run(
                [blender, "-b", "-P", str(BLENDER_DIR / "composer.py"), "--", str(spec_file), str(frames), "1.0"],
                stdout=fh, stderr=subprocess.STDOUT, timeout=SCENE_TIMEOUT_S, check=True,
            )  # fmt: skip
    except (subprocess.SubprocessError, OSError) as e:
        tail = logf.read_text(errors="replace")[-600:] if logf.exists() else ""
        raise AnimationError(f"Blender failed on {out.stem}: {e}\n{tail}") from e
    if not any(frames.glob("f_*.png")):
        raise AnimationError(f"Blender wrote no frames for {out.stem}")
    try:
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(FPS),
            "-i", str(frames / "f_%04d.png"), "-filter_complex", FINISH, "-map", "[v]",
            "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-profile:v", "high", str(out),
        ])  # fmt: skip
    except MediaError as e:
        raise AnimationError(f"finishing {out.stem} failed: {e}") from e
    shutil.rmtree(frames, ignore_errors=True)  # ~1 GB of PNGs per scene
    stamp.write_text(key)
    return out


def animate(
    settings,
    llm,
    folder: Path,
    video_id: int,
    timeline: dict,
    durations: list[float],
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[list[Path], list[dict]]:
    """One animated clip per timeline segment, plus credits. Raises AnimationError (use stock instead)."""
    blender = _blender(settings)
    segs = timeline["segments"]
    work = folder / "anim"
    work.mkdir(exist_ok=True)
    plan_file = work / "scenes.json"
    lines = [s["narration"] for s in segs]
    if plan_file.exists():  # a retry after a crash reuses the plan (and every scene already rendered)
        saved = json.loads(plan_file.read_text())
        specs = saved["specs"] if saved.get("lines") == lines else None
    else:
        specs = None
    if specs is None:
        specs = plan_scenes(llm, lines, durations)
        plan_file.write_text(json.dumps({"lines": lines, "specs": specs}, ensure_ascii=False, indent=1))
    clips, credits = [], []
    for k, (seg, spec) in enumerate(zip(segs, specs, strict=True)):
        if on_progress:
            on_progress(k, len(segs), "animating scene")
        clips.append(render_scene(blender, spec, work, work / f"scene_{k + 1:02d}.mp4"))
        credits.append({
            "segment": seg["index"],
            "source": SOURCE,
            "id": f"anim:{video_id}:{k}",
            "scene": ", ".join(o["type"] for o in spec["objects"]),
        })  # fmt: skip
    return clips, credits
