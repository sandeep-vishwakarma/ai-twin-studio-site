"""Story channels: one AI cartoon illustration per narration line, turned into a moving clip.

Images come from Z-Image-Turbo (Apache-2.0, 4-bit, ~6 GB, data/models/z-image-turbo-q4) running in its own
environment (~/.aitwin/mflux — mflux needs different MLX/transformers versions than the voice models), so the
app starts `zimage_batch.py` there and the model loads once per video. Each image then gets a slow zoom/pan
(Ken Burns) for exactly its line's length and goes through the normal compositor (captions, voice, channel name).
Images are cached per line with their prompt, so a re-render only redraws what changed.
"""

import hashlib
import json
import subprocess
from collections.abc import Callable
from pathlib import Path

from src.config import Settings
from src.media import MediaError, run

BATCH = Path(__file__).with_name("zimage_batch.py")
SIZES = {"short": (720, 1280), "long": (1280, 720)}  # multiples of 16, upscaled by the compositor
FPS = 30


def _seed(video_id: int, index: int) -> int:
    return int(hashlib.sha256(f"{video_id}:{index}".encode()).hexdigest()[:8], 16)


def draw(s: Settings, jobs: list[dict], on_done: Callable[[int], None] | None = None) -> None:
    """Generate the images (one process, one model load)."""
    if not jobs:
        return
    python = Path(s.image_python).expanduser()
    model = s.image_model_path
    if not python.is_file() or not (model / "transformer").is_dir():
        raise MediaError(f"image generator not installed ({python} / {model}) — see README › Story channels")
    jobs_file = Path(jobs[0]["out"]).parent / "jobs.json"
    jobs_file.write_text(json.dumps(jobs, ensure_ascii=False, indent=1))
    proc = subprocess.Popen(
        [str(python), str(BATCH), str(model), str(jobs_file)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    done, tail = 0, []
    assert proc.stdout is not None
    for line in proc.stdout:
        tail = [*tail, line.rstrip()][-15:]
        if line.startswith("done "):
            done += 1
            if on_done:
                on_done(done)
    if proc.wait() != 0 or done < len(jobs):
        raise MediaError("image generation failed: " + " | ".join(tail[-5:]))


def ken_burns(image: Path, seconds: float, size: tuple[int, int], out: Path, variant: int) -> Path:
    """A slow zoom in / zoom out / pan across the image, `seconds` long, at the video's size."""
    w, h = size
    frames = max(1, round(seconds * FPS))
    z = "min(1+0.10*on/{n},1.10)" if variant % 4 in (0, 2) else "max(1.10-0.10*on/{n},1.0)"
    z = z.format(n=frames)
    x = {
        0: "iw/2-(iw/zoom/2)",
        1: "iw/2-(iw/zoom/2)",
        2: "(iw-iw/zoom)*on/{n}",
        3: "(iw-iw/zoom)*(1-on/{n})",
    }[variant % 4]
    x = x.format(n=frames)
    vf = (
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
        f"zoompan=z='{z}':x='{x}':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={FPS},format=yuv420p"
    )
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-i", str(image), "-vf", vf,
         "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(out)])  # fmt: skip
    return out


def illustrate(
    s: Settings,
    folder: Path,
    video_id: int,
    timeline: dict,
    durations: list[float],
    prompts: list[str],
    fmt: str,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> list[Path]:
    """One clip per timeline segment. Unchanged prompts reuse their cached image."""
    img_dir = folder / "images"
    img_dir.mkdir(exist_ok=True)
    w, h = SIZES[fmt]
    jobs, n = [], len(prompts)
    for i, prompt in enumerate(prompts):
        png, meta = img_dir / f"seg_{i + 1:02d}.png", img_dir / f"seg_{i + 1:02d}.json"
        cached = png.is_file() and meta.is_file() and json.loads(meta.read_text()).get("prompt") == prompt
        if not cached:
            jobs.append(
                {"prompt": prompt, "seed": _seed(video_id, i), "width": w, "height": h, "out": str(png)}
            )
            meta.write_text(json.dumps({"prompt": prompt}, ensure_ascii=False))
    draw(s, jobs, on_done=lambda k: on_progress and on_progress(k - 1, len(jobs), "drawing illustrations"))
    clips = []
    size = (1080, 1920) if fmt == "short" else (1920, 1080)
    for i, seconds in enumerate(durations):
        if on_progress:
            on_progress(i, n, "animating illustrations")
        clips.append(
            ken_burns(img_dir / f"seg_{i + 1:02d}.png", seconds, size, img_dir / f"clip_{i + 1:02d}.mp4", i)
        )
    return clips
