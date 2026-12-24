"""Phase 1 — turn 5–10 seed recordings into the reusable digital twin.

Outputs (in data/twin/):
  voice_ref.wav        15–30 s, 24 kHz mono, loudness-normalised — the voice-clone reference
  face_loops/*.mp4     8–12 s silent clips at 25 fps — base footage for lip-sync
  twin_manifest.json   what was extracted from where, plus quality warnings

Silences stand in for the 1–2 s closed-mouth pauses the seed-recording guide asks
for: face loops are cut at pause midpoints (so they start and end on a neutral
mouth) and the voice reference is the run of speech with the least dead air.
"""

import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src import db
from src.media import Probe, detect_silences, integrated_loudness, probe, require_ffmpeg, run

SEED_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}

VOICE_MIN_S, VOICE_MAX_S = 15.0, 30.0
LOOP_MIN_S, LOOP_MAX_S = 8.0, 12.0
MAX_LOOPS = 10
MIN_LOOPS = 5
LOOP_FPS = 25  # MuseTalk works at 25 fps
VOICE_EDGE_PAD_S = 0.15

Silences = list[tuple[float, float]]


# --- pure planning (unit-tested) -----------------------------------------------


def speech_seconds(silences: Silences, start: float, end: float) -> float:
    silent = sum(max(0.0, min(e, end) - max(s, start)) for s, e in silences)
    return (end - start) - silent


def best_voice_window(
    silences: Silences, duration: float, min_s: float = VOICE_MIN_S, max_s: float = VOICE_MAX_S
) -> tuple[float, float] | None:
    """Window that starts as speech begins and ends as it stops, holding the most speech.

    Ties go to the shorter window (less dead air inside it). None if the recording
    has no stretch of at least `min_s` seconds.
    """
    starts = [0.0] + [e for _, e in silences if e < duration]
    ends = [s for s, _ in silences if s > 0] + [duration]
    best, best_key = None, None
    for a in starts:
        a = max(0.0, a - VOICE_EDGE_PAD_S)
        for b in ends:
            b = min(duration, b + VOICE_EDGE_PAD_S)
            if not (min_s <= b - a <= max_s):
                continue
            key = (round(speech_seconds(silences, a, b), 3), -(b - a))
            if best_key is None or key > best_key:
                best, best_key = (a, b), key
    return best


def loop_cuts(
    silences: Silences, duration: float, min_s: float = LOOP_MIN_S, max_s: float = LOOP_MAX_S
) -> list[tuple[float, float]]:
    """Non-overlapping [start, end) segments whose boundaries sit on pauses.

    Greedy: from each cut point take the furthest later cut point that keeps the
    segment within [min_s, max_s]; if none fits, move on to the next cut point.
    """
    points = sorted({0.0, duration, *((s + e) / 2 for s, e in silences)})
    cuts, i = [], 0
    while i < len(points) - 1:
        start = points[i]
        fits = [j for j in range(i + 1, len(points)) if min_s <= points[j] - start <= max_s]
        if fits:
            j = fits[-1]
            cuts.append((start, points[j]))
            i = j
        else:
            i += 1
    return cuts


def round_robin(per_seed: list[list], limit: int) -> list:
    """Take one item from each seed in turn, so loops spread across outfits/angles."""
    picked, depth = [], 0
    while len(picked) < limit and any(depth < len(x) for x in per_seed):
        for items in per_seed:
            if depth < len(items) and len(picked) < limit:
                picked.append(items[depth])
        depth += 1
    return picked


# --- analysis -------------------------------------------------------------------


@dataclass
class SeedReport:
    name: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    loudness_lufs: float | None = None
    face_ratio: float | None = None  # share of sampled frames with a detected face
    face_offset: float | None = None  # mean horizontal distance of face centre from frame centre (0–0.5)
    face_height: float | None = None  # mean face height / frame height
    silences: Silences = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def face_stats(path: Path, samples: int = 12) -> tuple[float, float | None, float | None]:
    import cv2

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    hits, offsets, heights = 0, [], []
    for k in range(samples):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * (k + 0.5) / samples))
        ok, frame = cap.read()
        if not ok:
            continue
        fh, fw = frame.shape[:2]
        scale = 640 / max(fh, fw)
        small = cv2.resize(frame, (int(fw * scale), int(fh * scale))) if scale < 1 else frame
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(48, 48))
        if len(faces):
            x, _, w, h = max(faces, key=lambda f: f[2] * f[3])
            sh, sw = gray.shape
            hits += 1
            offsets.append(abs((x + w / 2) / sw - 0.5))
            heights.append(h / sh)
    cap.release()
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    return round(hits / samples, 2), mean(offsets), mean(heights)


def analyse_seed(p: Probe) -> SeedReport:
    r = SeedReport(p.path.name, round(p.duration, 2), p.width, p.height, round(p.fps, 2), p.has_audio)
    if p.has_audio:
        r.silences = detect_silences(p.path, p.duration)
        r.loudness_lufs = integrated_loudness(p.path)
    r.face_ratio, r.face_offset, r.face_height = face_stats(p.path)

    if not p.has_audio:
        r.warnings.append("no audio track — can't be used for the voice reference")
    elif r.loudness_lufs is None or r.loudness_lufs < -35:
        r.warnings.append(f"very quiet audio ({r.loudness_lufs} LUFS) — move the mic closer")
    if min(p.width, p.height) < 720:
        r.warnings.append(f"low resolution {p.width}x{p.height} — record at 1080p or higher")
    if p.fps < 24:
        r.warnings.append(f"low frame rate {p.fps:.1f} fps — record at 25/30 fps")
    if r.face_ratio < 0.8:
        r.warnings.append(
            f"face found in only {r.face_ratio:.0%} of sampled frames — face the camera, light it from the front"
        )
    if r.face_offset is not None and r.face_offset > 0.15:
        r.warnings.append("face is off-centre — centre your head and shoulders")
    if r.face_height is not None and r.face_height < 0.12:
        r.warnings.append("face is small in frame — move closer (head & shoulders framing)")
    if p.has_audio and not any(e - s >= 1.0 for s, e in r.silences):
        r.warnings.append("no 1 s+ pauses found — leave 1–2 s closed-mouth pauses between sentences")
    return r


# --- extraction -----------------------------------------------------------------


def extract_voice_ref(src: Path, start: float, end: float, out: Path) -> None:
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(src),
            "-vn",
            "-af",
            "highpass=f=80,lowpass=f=11000,loudnorm=I=-20:TP=-2:LRA=11",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out),
        ]
    )


def extract_face_loop(src: Path, start: float, end: float, portrait: bool, out: Path) -> None:
    # Cap the long side at 1920 px without upscaling; keep the original framing.
    scale = "scale='min(1080,iw)':-2" if portrait else "scale=-2:'min(1080,ih)'"
    run(
        [
            "ffmpeg",
            "-hide_banner",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(src),
            "-an",
            "-vf",
            f"{scale},fps={LOOP_FPS},format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-g",
            str(LOOP_FPS),
            "-movflags",
            "+faststart",
            str(out),
        ]
    )


def find_seeds(seeds_dir: Path) -> list[Path]:
    return sorted(
        p for p in seeds_dir.iterdir() if p.suffix.lower() in SEED_EXTENSIONS and not p.name.startswith(".")
    )


def prepare_twin(seeds_dir: Path, twin_dir: Path, db_path: Path, max_loops: int = MAX_LOOPS) -> dict:
    require_ffmpeg()
    seeds = find_seeds(seeds_dir) if seeds_dir.exists() else []
    if not seeds:
        raise FileNotFoundError(
            f"no seed videos in {seeds_dir} (accepted: {', '.join(sorted(SEED_EXTENSIONS))})"
        )

    probes = [probe(s) for s in seeds]
    reports = [analyse_seed(p) for p in probes]

    # Voice: the seed window with the most speech wins.
    voice = None
    for p, r in zip(probes, reports, strict=False):
        if not p.has_audio:
            continue
        window = best_voice_window(r.silences, p.duration)
        if window:
            score = (speech_seconds(r.silences, *window), r.loudness_lufs or -99)
            if voice is None or score > voice[0]:
                voice = (score, p, window)
    if voice is None:
        raise ValueError(
            f"no seed has a {VOICE_MIN_S:.0f}–{VOICE_MAX_S:.0f} s stretch of speech — record a longer take"
        )

    per_seed = [
        [(p, c) for c in loop_cuts(r.silences, p.duration)] for p, r in zip(probes, reports, strict=False)
    ]
    loops = round_robin(per_seed, max_loops)

    if twin_dir.exists():
        shutil.rmtree(twin_dir)
    (twin_dir / "face_loops").mkdir(parents=True)

    _, vp, (va, vb) = voice
    voice_out = twin_dir / "voice_ref.wav"
    extract_voice_ref(vp.path, va, vb, voice_out)
    assets = [
        {
            "kind": "voice_ref",
            "path": str(voice_out),
            "source": vp.path.name,
            "start_s": round(va, 3),
            "duration_s": round(vb - va, 3),
            "meta": {"speech_s": round(voice[0][0], 2), "sample_rate": 24000},
        }
    ]

    for n, (p, (a, b)) in enumerate(loops, start=1):
        out = twin_dir / "face_loops" / f"loop_{n:02d}_{p.path.stem}.mp4"
        extract_face_loop(p.path, a, b, p.is_portrait, out)
        assets.append(
            {
                "kind": "face_loop",
                "path": str(out),
                "source": p.path.name,
                "start_s": round(a, 3),
                "duration_s": round(b - a, 3),
                "meta": {"portrait": p.is_portrait, "fps": LOOP_FPS},
            }
        )

    warnings = [f"{r.name}: {w}" for r in reports for w in r.warnings]
    if len(seeds) < 5:
        warnings.append(f"only {len(seeds)} seed video(s) — the plan recommends 5–10 for visual variety")
    if len(loops) < MIN_LOOPS:
        warnings.append(
            f"only {len(loops)} face loop(s) — need {MIN_LOOPS}+; record longer takes with pauses"
        )

    manifest = {
        "voice_ref": assets[0],
        "face_loops": assets[1:],
        "seeds": [{k: v for k, v in asdict(r).items() if k != "silences"} for r in reports],
        "warnings": warnings,
    }
    (twin_dir / "twin_manifest.json").write_text(json.dumps(manifest, indent=2))

    with db.session(db_path) as conn:
        db.replace_twin_assets(conn, assets)
    return manifest
