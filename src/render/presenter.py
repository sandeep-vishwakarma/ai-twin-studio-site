"""Your photo as the on-screen presenter: a cut-out of you in the bottom corner that changes pose with
what is being said (pointing at a slide, thinking on a question, explaining), breathes gently and
lifts slightly with the loudness of the voice. No lip-sync — it reads as a presenter standing by the
screen, not as a talking deepfake.

The cut-outs live in data/twin/presenter/cutouts/<pose>.png (transparent PNGs, waist-up, the waist on
the bottom edge). `presenter.json` next to them says whether the photos are AI-made from your photos
({"synthetic": true}) — then the upload is declared as altered/synthetic content.

The overlay frames are drawn in Python (Pillow) and streamed through a named pipe straight into the
final encode, where they are laid over the footage under the captions.
"""

import contextlib
import errno
import json
import math
import os
import threading
import time
import wave
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from src.media import MediaError

POSES = ("neutral", "point_left", "point_right", "explain", "think")
FPS = 30
FADE_S = 0.25  # cross-fade between poses
ENTER_S = 0.5  # rises into the frame at the start
_SHADOW = (10, 12)  # drop-shadow offset (px at 1080 wide)


@dataclass
class Presenter:
    poses: dict[str, Path]
    synthetic: bool = True
    images: dict[str, Image.Image] = field(default_factory=dict, repr=False)

    def image(self, pose: str) -> Image.Image:
        pose = pose if pose in self.poses else "neutral"
        if pose not in self.images:
            im = Image.open(self.poses[pose]).convert("RGBA")
            box = im.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
            if not box:
                raise MediaError(f"presenter pose {pose} is empty")
            # waist on the bottom edge: keep the photo's bottom, trim empty space around the figure
            self.images[pose] = im.crop((box[0], box[1], box[2], im.height))
        return self.images[pose]


def load(folder: Path) -> Presenter | None:
    """The presenter photos in `folder`/cutouts, or None when there is no neutral pose."""
    cut = folder / "cutouts"
    poses = {p: cut / f"{p}.png" for p in POSES if (cut / f"{p}.png").is_file()}
    if "neutral" not in poses:
        return None
    meta = folder / "presenter.json"
    synthetic = True  # unknown origin: declare it
    if meta.is_file():
        with contextlib.suppress(ValueError, AttributeError):
            synthetic = bool(json.loads(meta.read_text()).get("synthetic", True))
    return Presenter(poses=poses, synthetic=synthetic)


def layout(size: tuple[int, int]) -> dict:
    """Figure height and corner. Shorts: bottom-right, under the captions (which end at 73% height) and
    in from the right edge where YouTube's buttons sit. Long videos: bottom-right under the slide card."""
    w, h = size
    if h > w:
        return {"h": round(h * 0.26), "right": round(w * 0.08), "caption_margin_r": 0}
    # Long videos: below the slide card (which ends at 63% height); the captions' right margin comes
    # from the overlay's real width (render_video).
    return {"h": round(h * 0.33), "right": round(w * 0.025), "caption_margin_r": 0}


def _is_question(text: str) -> bool:
    t = text.strip()
    return t.endswith(("?", "？")) or t.startswith(("क्या ", "क्यों ", "कैसे ", "Why ", "What ", "How "))


def pose_track(timeline: dict, intro_index: int | None = None) -> list[tuple[float, str]]:
    """(start second, pose) for each segment. The presenter stands bottom-right, so slides and the
    picture are on its left: it points left while a slide is on screen."""
    track = []
    last = ""
    for i, seg in enumerate(timeline["segments"]):
        scene = seg.get("scene") or {}
        text = seg.get("text", "")
        if i == 0 or i == intro_index:
            pose = "neutral"
        elif scene.get("kind", "clip") != "clip":
            pose = "point_left"
        elif _is_question(text):
            pose = "think"
        else:
            pose = "explain" if last != "explain" and i % 2 else "neutral"
        last = pose
        track.append((float(seg["start"]), pose))
    return track


def loudness(voice: Path, n_frames: int, fps: int = FPS) -> np.ndarray:
    """Voice loudness per video frame, 0..1 (smoothed), from a 16-bit PCM WAV."""
    out = np.zeros(n_frames)
    try:
        with wave.open(str(voice)) as w:
            rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except (OSError, wave.Error, EOFError):
        return out
    if width != 2 or not raw:
        return out
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        pcm = pcm[: len(pcm) // ch * ch].reshape(-1, ch).mean(axis=1)
    hop = rate / fps
    for f in range(n_frames):
        a, b = int(f * hop), int((f + 1) * hop)
        if a >= len(pcm):
            break
        seg = pcm[a:b]
        out[f] = float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0
    peak = np.percentile(out[out > 0], 95) if (out > 0).any() else 1.0
    out = np.clip(out / max(peak, 1e-6), 0, 1)
    # attack/release smoothing so it moves like a body, not a meter
    sm = np.zeros_like(out)
    for f in range(1, len(out)):
        k = 0.45 if out[f] > sm[f - 1] else 0.12
        sm[f] = sm[f - 1] + k * (out[f] - sm[f - 1])
    return sm


def _hex(color: str) -> tuple[int, int, int]:
    c = (color or "").lstrip("#")
    try:
        return tuple(int(c[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (255, 212, 0)


def styled(fig: Image.Image, accent: str, scale_px: float) -> Image.Image:
    """The cut-out with a thin channel-colour rim and a soft drop shadow, on a canvas with room for both
    (the bottom edge stays flush: it is the waist, standing on the frame's edge)."""
    pad = max(4, round(18 * scale_px))
    sx, sy = round(_SHADOW[0] * scale_px), round(_SHADOW[1] * scale_px)
    W, H = fig.width + 2 * pad + sx, fig.height + pad
    alpha = Image.new("L", (W, H), 0)
    alpha.paste(fig.getchannel("A"), (pad, pad))  # room around the figure for the rim and the blur
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda a: a * 0.45))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(2, round(9 * scale_px))))
    canvas.alpha_composite(shadow.crop((0, 0, W - sx, H - sy)), (sx, sy))
    rim_w = max(3, round(5 * scale_px)) | 1
    rim = Image.new("RGBA", (W, H), (*_hex(accent), 0))
    rim.putalpha(alpha.filter(ImageFilter.MaxFilter(rim_w)).point(lambda a: a * 0.85))
    canvas.alpha_composite(rim)
    canvas.alpha_composite(fig, (pad, pad))
    return canvas


@dataclass
class Overlay:
    """The presenter as a stream of RGBA frames (width × height, FPS) to lay at (x, y) on the video."""

    width: int
    height: int
    x: int
    y: int
    n_frames: int
    frames: Callable[[], Iterator[bytes]]


def build_overlay(
    presenter: Presenter,
    timeline: dict,
    voice: Path,
    size: tuple[int, int],
    accent: str = "#FFD400",
    intro_index: int | None = None,
) -> Overlay:
    """Prepares the presenter for one video: poses per segment, sprites, voice loudness."""
    w, h = size
    lay = layout(size)
    scale_px = w / 1080 if h > w else h / 1080
    target_h = lay["h"]
    track = pose_track(timeline, intro_index)
    sprites = {}
    for pose in {p for _, p in track}:
        im = presenter.image(pose)
        fig = im.resize((max(1, round(im.width * target_h / im.height)), target_h), Image.LANCZOS)
        sprites[pose] = styled(fig, accent, scale_px)
    cw = max(s.width for s in sprites.values())
    ch = max(s.height for s in sprites.values())
    room = 1.03  # space for breathing / loudness lift (scale never exceeds ~1.02)
    CW, CH = math.ceil(cw * room) // 2 * 2, math.ceil(ch * room) // 2 * 2
    x = max(0, w - lay["right"] - CW)
    y = h - CH

    n = max(1, math.ceil(float(timeline["duration"]) * FPS))
    loud = loudness(voice, n)
    starts = [t for t, _ in track]
    poses = [p for _, p in track]

    def pose_at(t: float) -> tuple[str, str, float]:
        """(previous pose, current pose, mix 0..1) at time t."""
        i = max(0, int(np.searchsorted(starts, t, side="right")) - 1)
        cur, prev = poses[i], poses[i - 1] if i else poses[i]
        mix = min(1.0, (t - starts[i]) / FADE_S) if i else 1.0
        return prev, cur, mix

    def frame(t: float, prev: str, cur: str, mix: float, level: float) -> Image.Image:
        img = sprites[cur]
        if prev != cur and mix < 1.0:
            a, b = sprites[prev], sprites[cur]
            base = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            base.alpha_composite(a, (cw - a.width, ch - a.height))
            top = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            top.alpha_composite(b, (cw - b.width, ch - b.height))
            img = Image.blend(base, top, mix)
        scale = 1 + 0.006 * math.sin(2 * math.pi * t / 4.2) + 0.012 * level
        enter = 1 - (1 - t / ENTER_S) ** 3 if t < ENTER_S else 1.0  # rises in, eased
        scale *= 0.9 + 0.1 * enter
        sw, sh = max(1, round(img.width * scale)), max(1, round(img.height * scale))
        im = img.resize((sw, sh), Image.BILINEAR)
        canvas = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        # anchored bottom-right: the waist never lifts off the frame's bottom edge
        canvas.alpha_composite(
            im.crop((max(0, sw - CW), max(0, sh - CH), sw, sh)), (max(0, CW - sw), max(0, CH - sh))
        )
        if enter < 1.0:
            canvas.putalpha(canvas.getchannel("A").point(lambda v: round(v * enter)))
        return canvas

    def frames() -> Iterator[bytes]:
        cache: OrderedDict = OrderedDict()  # identical frames (same pose, mix and scale) are drawn once
        for f in range(n):
            t = f / FPS
            prev, cur, mix = pose_at(t)
            level = float(loud[f])
            if t < ENTER_S:
                key = None
            else:  # scale moves in ~0.1% steps (sub-pixel at presenter size), so frames repeat a lot
                scale = 1 + 0.006 * math.sin(2 * math.pi * t / 4.2) + 0.012 * level
                key = (prev, cur, round(mix, 2), round(scale * 1000))
            data = cache.get(key) if key else None
            if data is None:
                data = frame(t, prev, cur, mix, level).tobytes()
                if key:
                    cache[key] = data
                    if len(cache) > 48:
                        cache.popitem(last=False)
            else:
                cache.move_to_end(key)
            yield data

    return Overlay(CW, CH, x, y, n, frames)


def feed(overlay: Overlay, fifo: Path) -> threading.Thread:
    """Writes the overlay's frames into a named pipe that ffmpeg reads as an input (no big temp file).
    Call `release(fifo, thread)` after ffmpeg has finished, whether it succeeded or not."""
    stop = threading.Event()
    errors: list[BaseException] = []

    def run() -> None:
        fd = None
        while fd is None and not stop.is_set():  # wait for ffmpeg to open the pipe, without blocking
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as e:
                if e.errno != errno.ENXIO:  # ENXIO = no reader yet
                    return
                time.sleep(0.02)
        if fd is None:
            return
        os.set_blocking(fd, True)
        try:
            with os.fdopen(fd, "wb") as pipe:
                for data in overlay.frames():
                    if stop.is_set():
                        break
                    pipe.write(data)
        except OSError:  # ffmpeg stopped reading (finished early or failed)
            pass
        except Exception as e:
            errors.append(e)

    thread = threading.Thread(target=run, name="presenter-feed", daemon=True)
    thread.stop, thread.errors = stop, errors  # type: ignore[attr-defined]
    thread.start()
    return thread


def release(fifo: Path, thread: threading.Thread) -> BaseException | None:
    """Stops the writer, waits for it and removes the pipe. Returns the error that broke the frame
    stream, if any (the video would otherwise silently lose its presenter part-way)."""
    thread.stop.set()  # type: ignore[attr-defined]
    thread.join(timeout=10)
    fifo.unlink(missing_ok=True)
    errors = thread.errors  # type: ignore[attr-defined]
    return errors[0] if errors else None
