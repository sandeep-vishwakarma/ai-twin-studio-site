"""Thin wrappers around ffmpeg / ffprobe shared by every stage."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class MediaError(RuntimeError):
    pass


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise MediaError(f"{tool} not found — activate the env: conda activate aitwin_env")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise MediaError(f"command failed ({proc.returncode}): {' '.join(cmd[:6])} …\n{tail}")
    return proc


@dataclass
class Probe:
    path: Path
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool

    @property
    def is_portrait(self) -> bool:
        return self.height > self.width


def probe(path: Path) -> Probe:
    out = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    ).stdout
    info = json.loads(out)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise MediaError(f"{path.name}: no video stream")
    w, h = int(video["width"]), int(video["height"])
    # Phone recordings store portrait video as landscape + a rotation tag;
    # ffmpeg auto-rotates on decode, so report the displayed size.
    rotation = 0
    for sd in video.get("side_data_list", []):
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if abs(rotation) % 180 == 90:
        w, h = h, w
    num, den = (int(x) for x in video.get("avg_frame_rate", "0/1").split("/"))
    return Probe(
        path=path,
        duration=float(info["format"]["duration"]),
        width=w,
        height=h,
        fps=num / den if den else 0.0,
        has_audio=any(s["codec_type"] == "audio" for s in info["streams"]),
    )


_SIL_START = re.compile(r"silence_start: (-?[\d.]+)")
_SIL_END = re.compile(r"silence_end: ([\d.]+)")


def detect_silences(
    path: Path, duration: float, noise_db: float = -35, min_len: float = 0.5
) -> list[tuple[float, float]]:
    """(start, end) of every pause at least `min_len` seconds long."""
    err = run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vn",
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_len}",
            "-f",
            "null",
            "-",
        ]
    ).stderr
    silences, start = [], None
    for line in err.splitlines():
        if m := _SIL_START.search(line):
            start = max(0.0, float(m.group(1)))
        elif (m := _SIL_END.search(line)) and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
    if start is not None:  # file ends while silent
        silences.append((start, duration))
    return silences


def integrated_loudness(path: Path) -> float | None:
    """EBU R128 integrated loudness in LUFS (None if there is no measurable audio)."""
    err = run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vn",
            "-af",
            "ebur128",
            "-f",
            "null",
            "-",
        ]
    ).stderr
    matches = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    if not matches:
        return None
    value = float(matches[-1])  # the last one is the summary
    return None if value <= -70 else value
