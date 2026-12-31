"""Your real face as a lip-synced presenter in a circle: top-left on Shorts, bottom-left on long videos,
with the channel colour as a ring and the channel's @handle curved around it.

The face comes from a short recording of you (data/twin/presenter/talking/loop.mp4). MuseTalk (its own
conda env, ~/musetalk) makes the lips follow this video's voice; the real mustache/beard detail is put
back around the mouth and the shirt can be recoloured per channel. That job runs once per video as a
subprocess (`make_clips`, ~12 GB while it runs, so the LLM is unloaded first); the circle, ring, shadow
and handle are drawn here and streamed into the final encode like the photo presenter
(src/render/presenter.py: `feed` / `release`).

Shorts: the face shows after the hook title and leaves before the call-to-action card (both sit where
the circle is), and steps aside while a slide card is up (the card's heading is there too). Long videos: the intro, the first seconds of every chapter, and the closing lines.
"""

import contextlib
import hashlib
import json
import math
import os
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.media import MediaError
from src.render.presenter import FPS, Overlay

MUSETALK = Path.home() / "musetalk"
JOB_PYTHON = Path.home() / "miniconda3/envs/musetalk_env/bin/python"
JOB_SCRIPT = MUSETALK / "mac" / "presenter_job.py"
JOB_DIR = MUSETALK / "MuseTalk"  # models are found relative to it
FFMPEG_DIR = MUSETALK / "bin"  # ffmpeg for the job's own env

CLIP_FPS = 25
CLIP_PX = 360  # square face clips made by the job
FADE_S = 0.35
HOOK_S = 2.8  # compose.add_overlays: hook title shown for min(2.8, duration/3) s
CTA_S = 2.6  # ... and the call-to-action card for the last 2.6 s
LONG_INTRO_S = 25.0
LONG_CHAPTER_S = 10.0
LONG_OUTRO_S = 20.0
CHAPTER_CARD_S = 2.8  # storyline.CARD_S: the face comes in after the chapter card

# Shirt colours (B, G, R; None = the shirt you recorded in), one per channel so channels look different
SHIRTS: dict[str, tuple[int, int, int] | None] = {
    "navy": (95, 55, 30),
    "maroon": (50, 38, 110),
    "green": (55, 85, 40),
    "black": (40, 40, 40),
    "original": None,
}
CHANNEL_SHIRT = {
    "aiguru-hi": "navy",
    "techjugad-in": "black",
    "cyber_kavach": "original",
    "vigyan_rahasya": "navy",
    "auto_junction": "black",
    "vyapar_pulse": "maroon",
    "paisa_gyan": "green",
    "yojana_mitra": "original",
    "cinema_decode": "maroon",
}
FONT = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"


@dataclass
class Talking:
    """Your face recording, ready to be lip-synced."""

    loop: Path
    synthetic: bool = True  # lip-synced = altered content: always declared


def load(folder: Path) -> Talking | None:
    """The face recording in `folder`/talking/loop.mp4, when the lip-sync tools are installed."""
    loop = folder / "talking" / "loop.mp4"
    if not (loop.is_file() and JOB_PYTHON.is_file() and JOB_SCRIPT.is_file() and JOB_DIR.is_dir()):
        return None
    return Talking(loop=loop)


def shirt_for(slug: str) -> tuple[int, int, int] | None:
    return SHIRTS[CHANNEL_SHIRT.get(slug, "original")]


def slide_spans(timeline: dict, merge_gap: float = 1.5) -> list[tuple[float, float]]:
    """When slides are on screen (segment start to the next segment's start), close spans merged so the
    face doesn't pop in for a second between two slides."""
    segs = timeline.get("segments") or []
    spans: list[list[float]] = []
    for i, seg in enumerate(segs):
        if (seg.get("scene") or {}).get("kind", "clip") == "clip":
            continue
        s = float(seg["start"])
        e = float(segs[i + 1]["start"]) if i + 1 < len(segs) else float(timeline.get("duration", seg["end"]))
        if spans and s - spans[-1][1] <= merge_gap:
            spans[-1][1] = e
        else:
            spans.append([s, e])
    return [(round(s, 2), round(e, 2)) for s, e in spans]


def windows(
    fmt: str,
    duration: float,
    hook: bool,
    cta: bool,
    chapter_starts: list[float] | None = None,
) -> list[tuple[float, float]]:
    """(start, end) seconds when the face is on screen."""
    end = duration - CTA_S if cta and duration > 8 else duration
    if fmt != "long":
        start = min(HOOK_S, duration / 3) if hook else 0.0
        return [(round(start, 2), round(end, 2))] if end - start > 1.0 else []
    spans = [(0.0, min(LONG_INTRO_S, end))]
    for s in (chapter_starts or [])[1:]:
        spans.append((s + CHAPTER_CARD_S, s + CHAPTER_CARD_S + LONG_CHAPTER_S))
    spans.append((max(0.0, end - LONG_OUTRO_S), end))
    merged: list[list[float]] = []
    for s, e in sorted(spans):
        s, e = max(0.0, s), min(end, e)
        if e - s < 1.0:
            continue
        if merged and s <= merged[-1][1] + 1.0:  # close gaps: no blink in and out
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(round(s, 2), round(e, 2)) for s, e in merged]


@dataclass
class Prepared:
    """The lip-synced clips for one video plus how to dress them (handed to render_video)."""

    clips: list[tuple[float, float, Path]]
    accent: str = "#FFD400"
    handle: str = ""
    synthetic: bool = True
    hide: list[tuple[float, float]] = field(default_factory=list)  # e.g. Shorts slides: the card is up there
    extra: dict = field(default_factory=dict)


def make_clips(
    talking: Talking,
    item_dir: Path,
    voice: Path,
    spans: list[tuple[float, float]],
    shirt: tuple[int, int, int] | None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[tuple[float, float, Path]]:
    """Runs the lip-sync job (skipped when this video's clips are already made for the same voice,
    windows and shirt). Returns (start, end, clip) per window."""
    out = item_dir / "presenter"
    stamp = {
        "loop": str(talking.loop),
        "loop_mtime": talking.loop.stat().st_mtime,
        "voice": hashlib.sha1(voice.read_bytes()).hexdigest(),
        "windows": spans,
        "shirt": list(shirt) if shirt else None,
    }
    manifest = out / "manifest.json"
    clips = [(s, e, out / f"win_{k:02d}.mp4") for k, (s, e) in enumerate(spans)]
    with contextlib.suppress(ValueError, OSError):
        if json.loads(manifest.read_text()) == json.loads(json.dumps(stamp)) and all(
            c.is_file() for *_, c in clips
        ):
            return clips
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("win_*.mp4"):
        old.unlink()
    cmd = [str(JOB_PYTHON), str(JOB_SCRIPT), "--loop", str(talking.loop), "--audio", str(voice),
           "--out-dir", str(out), "--size", str(CLIP_PX),
           "--windows", *[f"{s:.2f}-{e:.2f}" for s, e in spans]]  # fmt: skip
    if shirt:
        cmd += ["--color", ",".join(str(c) for c in shirt)]
    env = {
        **os.environ,
        "PYTHONPATH": str(JOB_DIR),
        "PATH": f"{FFMPEG_DIR}:{os.environ.get('PATH', '')}",
    }
    tail: list[str] = []
    with subprocess.Popen(cmd, cwd=JOB_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as proc:  # fmt: skip
        for line in proc.stdout:  # type: ignore[union-attr]
            tail = [*tail, line.rstrip()][-20:]
            if line.startswith("PROGRESS") and on_progress:
                with contextlib.suppress(ValueError, IndexError):
                    _, done, total = line.split()
                    on_progress(int(done), int(total))
    if proc.returncode != 0 or not all(c.is_file() for *_, c in clips):
        raise MediaError("lip-sync presenter failed: " + " | ".join(t for t in tail if t)[-600:])
    manifest.write_text(json.dumps(stamp))
    return clips


def _hex(color: str) -> tuple[int, int, int]:
    c = (color or "").lstrip("#")
    try:
        return tuple(int(c[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (255, 212, 0)


def _font(px: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype(FONT, px)
    except OSError:
        return ImageFont.load_default(px)


def arc_text(text: str, canvas: int, radius: float, px: int, top: bool) -> Image.Image:
    """`text` curved around a circle (centre of a canvas×canvas image): along the bottom (read left to
    right, letters' tops toward the centre) or along the top."""
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    if not text:
        return img
    font = _font(px)
    c = canvas / 2
    gap = px * 0.06
    widths = [font.getlength(ch) for ch in text]
    span = (sum(widths) + gap * (len(text) - 1)) / radius
    tile_px = px * 2 + 8
    theta = (3 * math.pi / 2 - span / 2) if top else (math.pi / 2 + span / 2)
    for ch, w in zip(text, widths, strict=True):
        mid = theta + (w / 2) / radius if top else theta - (w / 2) / radius
        tile = Image.new("RGBA", (tile_px, tile_px), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((tile_px / 2, tile_px / 2), ch, font=font, anchor="mm", fill="white",
                                  stroke_width=max(2, px // 8), stroke_fill=(20, 20, 30))  # fmt: skip
        angle = (270 - math.degrees(mid)) if top else (90 - math.degrees(mid))
        tile = tile.rotate(angle, resample=Image.BICUBIC)
        x, y = c + radius * math.cos(mid), c + radius * math.sin(mid)
        img.alpha_composite(tile, (round(x - tile_px / 2), round(y - tile_px / 2)))
        theta = theta + (w + gap) / radius if top else theta - (w + gap) / radius
    return img


def layout(size: tuple[int, int]) -> dict:
    """Circle size and centre. Shorts: top-left, under YouTube's top icons, handle curved below.
    Long videos: bottom-left, handle curved above."""
    w, h = size
    if h > w:
        k = w / 1080
        d = round(300 * k)
        return {
            "d": d,
            "ring": round(7 * k),
            "cx": round(200 * k),
            "cy": round(267 * k),
            "top": False,
            "k": k,
        }
    k = h / 1080
    d = round(272 * k)
    return {
        "d": d,
        "ring": round(6 * k),
        "cx": round(200 * k),
        "cy": h - round(182 * k),
        "top": True,
        "k": k,
    }


def _decor(lay: dict, accent: str, handle: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Static layers on a square canvas: shadow + ring (under the face), the face's circle alpha, and
    the curved handle (over everything). Returns (under RGBA, face alpha 0..1, over RGBA, canvas px)."""
    k, d, ring = lay["k"], lay["d"], lay["ring"]
    r_face, r_ring = d / 2, d / 2 + ring
    canvas = math.ceil(r_ring + 40 * k) * 2
    c = canvas / 2
    yy, xx = np.mgrid[0:canvas, 0:canvas].astype(np.float32)
    dist = np.hypot(xx - c + 0.5, yy - c + 0.5)
    shadow = Image.fromarray(
        (np.clip((r_ring + 4 * k - np.hypot(xx - c, yy - c - 6 * k)) / (15 * k), 0, 1) * 120).astype(np.uint8)
    )
    shadow = np.array(shadow.filter(ImageFilter.GaussianBlur(max(2, 8 * k))), np.float32) / 255
    ring_a = np.clip((r_ring - dist) / 1.5, 0, 1)
    rgb = np.array(_hex(accent), np.float32)
    under = np.zeros((canvas, canvas, 4), np.float32)
    a = ring_a + shadow * (1 - ring_a)
    under[..., :3] = rgb * (ring_a / np.maximum(a, 1e-6))[..., None]
    under[..., 3] = a
    face_a = np.clip((r_face - dist) / 1.5, 0, 1)
    text = arc_text(handle, canvas, r_ring + 20 * k, max(12, round(25 * k)), lay["top"])
    over = np.array(text, np.float32) / 255
    return under, face_a, over, canvas


def build_overlay(prep: Prepared, size: tuple[int, int], duration: float) -> Overlay:
    """The circle with your talking face (frames for the whole video; transparent when off screen)."""
    lay = layout(size)
    under, face_a, over, canvas = _decor(lay, prep.accent, prep.handle)
    d = lay["d"]
    off = (canvas - d) // 2
    x, y = lay["cx"] - canvas // 2, lay["cy"] - canvas // 2
    n = max(1, math.ceil(duration * FPS))
    blank = bytes(canvas * canvas * 4)

    def compose(face_rgb: np.ndarray, alpha: float) -> bytes:
        img = under.copy()
        fa = face_a[off : off + d, off : off + d, None]
        region = img[off : off + d, off : off + d]
        region[..., :3] = face_rgb * fa + region[..., :3] * region[..., 3:4] * (1 - fa)
        region[..., 3:4] = fa + region[..., 3:4] * (1 - fa)
        region[..., :3] /= np.maximum(region[..., 3:4], 1e-6)
        oa = over[..., 3:4]
        rgb = over[..., :3] * oa + img[..., :3] * img[..., 3:4] * (1 - oa)
        a = oa + img[..., 3:4] * (1 - oa)
        out = np.concatenate([rgb / np.maximum(a, 1e-6), a * alpha], axis=2)
        return (np.clip(out, 0, 1) * 255).astype(np.uint8).tobytes()

    def clip_frames(path: Path) -> Iterator[np.ndarray]:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf",
               f"fps={FPS},scale={d}:{d}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]  # fmt: skip
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            size_b = d * d * 3
            while chunk := proc.stdout.read(size_b):  # type: ignore[union-attr]
                if len(chunk) < size_b:
                    break
                yield (np.frombuffer(chunk, np.uint8).reshape(d, d, 3).astype(np.float32) / 255)

    def visible(t: float) -> float:
        """0 while a hidden span is on screen, fading out just before it and back in after it."""
        v = 1.0
        for s, e in prep.hide:
            if s - FADE_S <= t <= e + FADE_S:
                v = min(v, max(0.0, 1 - min(t - (s - FADE_S), (e + FADE_S) - t) / FADE_S))
        return v

    def frames() -> Iterator[bytes]:
        f = 0
        for start, end, path in prep.clips:
            first, last = math.ceil(start * FPS), min(n, math.ceil(end * FPS))
            while f < min(first, n):
                yield blank
                f += 1
            face = None
            src = clip_frames(path)
            while f < last:
                face = next(src, face)
                if face is None:
                    yield blank
                else:
                    t = f / FPS
                    alpha = min(1.0, (t - start) / FADE_S, (end - t) / FADE_S) * visible(t)
                    yield compose(face, max(0.0, alpha)) if alpha > 0 else blank
                f += 1
            src.close()
        while f < n:
            yield blank
            f += 1

    return Overlay(canvas, canvas, x, y, n, frames)
