"""FFmpeg compositor: one moving shot per segment + voice-over + burned word-highlighted captions
+ a permanent on-screen AI label (IT Rules 2026: AI-generated audio/video carries a visible label).

Shots are cut to the voice timeline, so every visual change lands on a sentence boundary.
"""

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pysubs2

from src.audio.align import Word
from src.audio.captions import build_captions
from src.media import MediaError, probe, run

FPS = 30
# Intermediate shots use the Mac's hardware H.264 encoder (several × faster than libx264, and the final
# encode re-compresses everything anyway); set AITWIN_SOFT_ENCODE=1 where VideoToolbox isn't available.
INTERMEDIATE = (
    ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    if os.environ.get("AITWIN_SOFT_ENCODE")
    else ["-c:v", "h264_videotoolbox", "-b:v", "12M"]
)
# The final encode (captions burned in) also uses the hardware encoder, at a high bitrate: YouTube
# re-encodes every upload, and VideoToolbox is ~5x faster than libx264 -preset medium on this Mac.
FINAL = (
    ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
    if os.environ.get("AITWIN_SOFT_ENCODE")
    else ["-c:v", "h264_videotoolbox", "-b:v", "14M", "-maxrate", "20M", "-bufsize", "28M",
          "-profile:v", "high", "-pix_fmt", "yuv420p"]
)  # fmt: skip
FIT_WORKERS = 3  # clips fitted at the same time (each is its own ffmpeg process)
SIZES = {"short": (1080, 1920), "long": (1920, 1080)}
AI_LABEL = "AI-generated voice · stock footage"


def segment_durations(timeline: dict) -> list[float]:
    """Each shot covers its segment plus the pause before the next one, so there are no gaps."""
    segs = timeline["segments"]
    starts = [s["start"] for s in segs] + [timeline["duration"]]
    return [round(max(0.5, starts[i + 1] - starts[i]), 3) for i in range(len(segs))]


def labelled_captions(
    words: list[Word], size: tuple[int, int], duration: float, label: str, font: str = "Arial Black"
) -> pysubs2.SSAFile:
    w, h = size
    subs = build_captions(words, w, h, font)
    subs.styles["Label"] = pysubs2.SSAStyle(
        fontname="Arial",
        fontsize=round(h * 0.018 if h > w else h * 0.03),
        primarycolor=pysubs2.Color(255, 255, 255),
        backcolor=pysubs2.Color(0, 0, 0, 110),
        outlinecolor=pysubs2.Color(0, 0, 0, 110),
        borderstyle=3,  # opaque box behind the text
        outline=4,
        shadow=0,
        alignment=pysubs2.Alignment.TOP_LEFT,
        marginl=round(w * 0.04),
        marginv=round(h * 0.03),
    )
    if label:  # empty label = no on-screen corner text
        subs.insert(0, pysubs2.SSAEvent(start=0, end=round(duration * 1000) + 500, text=label, style="Label"))
    return subs


def add_overlays(
    subs: pysubs2.SSAFile, size: tuple[int, int], duration: float, font: str, hook: str = "", cta: str = ""
) -> pysubs2.SSAFile:
    """Hook title for the first seconds (what the video is about, before anyone scrolls away) and a
    follow call-to-action at the end. Both sit in the top third, clear of the word captions."""
    w, h = size
    portrait = h > w
    style = pysubs2.SSAStyle(
        fontname=font,
        fontsize=round(h * (0.036 if portrait else 0.06)),
        bold=True,
        primarycolor=pysubs2.Color(255, 255, 255),
        outlinecolor=pysubs2.Color(0, 0, 0),
        backcolor=pysubs2.Color(79, 70, 229, 40),  # indigo box
        borderstyle=3,
        outline=14,
        shadow=0,
        alignment=pysubs2.Alignment.TOP_CENTER,
        marginl=round(w * 0.08),
        marginr=round(w * 0.08),
        marginv=round(h * (0.14 if portrait else 0.08)),
    )
    subs.styles["Hook"] = style
    fade = r"{\fad(200,300)}"
    if hook:
        subs.append(
            pysubs2.SSAEvent(
                start=0, end=round(min(2.8, duration / 3) * 1000), text=fade + hook, style="Hook"
            )
        )
    if cta and duration > 8:
        subs.append(
            pysubs2.SSAEvent(
                start=round((duration - 2.6) * 1000),
                end=round(duration * 1000),
                text=fade + cta,
                style="Hook",
            )
        )
    return subs


def _color(hex_color: str, alpha: int = 0) -> pysubs2.Color:
    """'#FFD400' → ASS colour (alpha 0 = opaque, 255 = invisible)."""
    h = hex_color.lstrip("#")
    try:
        r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        r, g, b = 255, 212, 0
    return pysubs2.Color(r, g, b, alpha)


def add_branding(
    subs: pysubs2.SSAFile, size: tuple[int, int], timeline: dict, font: str, brand: dict
) -> pysubs2.SSAFile:
    """The channel's name on screen: small in the top-left corner for the whole video (the same
    spot the old AI label used — clear of the Shorts buttons on the right and the title at the
    bottom), and a bigger name card while the intro line ("I'm Sandeep…") is spoken."""
    w, h = size
    portrait = h > w
    duration = timeline["duration"]
    logo_w = (
        logo_box(size)[0] + round(w * 0.012) if brand.get("logo") else 0
    )  # the logo sits left of the name
    subs.styles["Brand"] = pysubs2.SSAStyle(
        fontname=font,
        fontsize=round(h * (0.02 if portrait else 0.032)),
        bold=True,
        primarycolor=_color(brand.get("color", "#FFD400"), 60),  # ~75% opaque
        outlinecolor=pysubs2.Color(0, 0, 0, 120),
        backcolor=pysubs2.Color(0, 0, 0, 140),
        borderstyle=3,
        outline=5,
        shadow=0,
        alignment=pysubs2.Alignment.TOP_LEFT,
        marginl=round(w * 0.04) + logo_w,
        marginv=round(h * (0.045 if portrait else 0.04)),
    )
    subs.insert(
        0, pysubs2.SSAEvent(start=0, end=round(duration * 1000) + 500, text=brand["name"], style="Brand")
    )
    idx = brand.get("intro_index")
    if idx is not None and 0 <= idx < len(timeline["segments"]):
        seg = timeline["segments"][idx]
        subs.styles["NameCard"] = pysubs2.SSAStyle(
            fontname=font,
            fontsize=round(h * (0.04 if portrait else 0.07)),
            bold=True,
            primarycolor=pysubs2.Color(17, 17, 17),
            outlinecolor=_color(
                brand.get("color", "#FFD400")
            ),  # with borderstyle 3 the box takes this colour
            backcolor=pysubs2.Color(0, 0, 0, 255),
            borderstyle=3,
            outline=16,
            shadow=0,
            alignment=pysubs2.Alignment.TOP_CENTER,
            marginv=round(h * (0.14 if portrait else 0.08)),  # the hook's spot — the hook is over by now
        )
        start = round(seg["start"] * 1000)
        end = round(min(seg["end"] + 0.4, seg["start"] + 2.5) * 1000)
        subs.append(
            pysubs2.SSAEvent(start=start, end=end, text=r"{\fad(250,250)}" + brand["name"], style="NameCard")
        )
    return subs


def logo_box(size: tuple[int, int]) -> tuple[int, int, int]:
    """(side, x, y) of the channel logo in the top-left corner, level with the name's box."""
    w, h = size
    portrait = h > w
    side = round(h * (0.032 if portrait else 0.05))
    return side, round(w * 0.04), round(h * (0.045 if portrait else 0.04)) - round(side * 0.12)


MUSIC_EXT = (".mp3", ".m4a", ".wav", ".aac", ".ogg")


def music_track(music_dir: Path, seed: int, slug: str = "") -> Path | None:
    """A background track, chosen per video: the channel's own data/music/<slug>/ folder if it has
    tracks, otherwise the shared files directly in data/music/ (your own royalty-free files)."""
    for folder in ([music_dir / slug] if slug else []) + [music_dir]:
        if folder.is_dir():
            tracks = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in MUSIC_EXT)
            if tracks:
                return tracks[seed % len(tracks)]
    return None


FIT_FG_SHARE = 0.45  # a horizontal clip in a vertical video fills 45% of the height, over a blurred copy


def fit_filter(src_w: int, src_h: int, w: int, h: int) -> str:
    """Filter graph from [0:v] to [v]. Similar shapes are cropped to fill the frame; a horizontal clip
    in a vertical video (or the reverse) is shown large over a blurred, darkened copy of itself, so the
    subject stays in frame instead of being cropped away."""
    tail = f"fps={FPS},setsar=1,format=yuv420p"
    cover = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    if max(src_w / src_h, (w / h)) / min(src_w / src_h, (w / h)) < 1.3:
        return f"[0:v]{cover},{tail}[v]"
    if h > w:  # landscape source → portrait frame
        fg_h = round(h * FIT_FG_SHARE / 2) * 2
        fg = f"scale=-2:{fg_h},crop='min(iw,{w})':ih"
    else:  # portrait source → landscape frame
        fg = f"scale=-2:{h}"
    return (
        f"[0:v]split[a][b];[a]{cover},boxblur=luma_radius=40:luma_power=2,eq=brightness=-0.12[bg];"
        f"[b]{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,{tail}[v]"
    )


def detect_bars(src: Path) -> tuple[int, int, int, int] | None:
    """Black bars baked into a stock clip (letterbox / pillarbox): returns the content crop (w, h, x, y),
    or None when the picture already fills the frame."""
    import re

    err = run([
        "ffmpeg", "-hide_banner", "-ss", "0.5", "-t", "2", "-i", str(src),
        "-vf", "cropdetect=limit=24:round=2:reset=0", "-f", "null", "-",
    ]).stderr  # fmt: skip
    found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
    if not found:
        return None
    cw, ch, cx, cy = map(int, found[-1])
    meta = probe(src)
    # ignore tiny trims (noise) and implausible detections (a mostly dark scene)
    if cw * ch < 0.35 * meta.width * meta.height or (meta.width - cw < 8 and meta.height - ch < 8):
        return None
    return cw, ch, cx, cy


def _with_crop(graph: str, bars: tuple[int, int, int, int] | None) -> str:
    """Prefix the fit graph with a crop that removes baked-in black bars."""
    if not bars:
        return graph
    cw, ch, cx, cy = bars
    return graph.replace("[0:v]", f"[0:v]crop={cw}:{ch}:{cx}:{cy},", 1)


def normalise_clip(src: Path, seconds: float, size: tuple[int, int], out: Path) -> Path:
    w, h = size
    meta = probe(src)
    bars = detect_bars(src)
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-stream_loop", "-1", "-i", str(src), "-t", f"{seconds:.3f}", "-an",
        "-filter_complex", _with_crop(fit_filter(*(bars[:2] if bars else (meta.width, meta.height)), w, h), bars),
        "-map", "[v]",
        *INTERMEDIATE, str(out),
    ])  # fmt: skip
    return out


TARGET_LUFS = -14.0  # YouTube plays everything at about −14 LUFS and never turns quiet uploads up
VOICE_COMP = "acompressor=threshold=0.125:ratio=3:attack=5:release=120:knee=4"  # gentle speech levelling


def voice_loudnorm(voice: Path) -> str:
    """Filter that brings the narration to YouTube's loudness with one measured, linear gain (so the
    voice never pumps); the limiter after the mix catches the few peaks it pushes over."""
    import re as _re

    try:
        proc = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(voice), "-af", f"{VOICE_COMP},ebur128", "-f", "null", "-"])  # fmt: skip
        found = _re.findall(r"I:\s+(-?[\d.]+) LUFS", proc.stderr)
        measured = float(found[-1])
    except (MediaError, IndexError, ValueError):
        return "aresample=48000"
    if measured <= -69:  # silence (ebur128 floors at −70): nothing to normalise
        return "aresample=48000"
    gain = max(-12.0, min(12.0, TARGET_LUFS - measured))
    return f"{VOICE_COMP},volume={gain:.2f}dB,aresample=48000"


def fit_shot(src: Path | list[Path], seconds: float, size: tuple[int, int], out: Path) -> Path:
    """One shot of `seconds`: a single clip, or several clips sharing the time equally (faster pace)."""
    if not isinstance(src, list):
        return normalise_clip(Path(src), seconds, size, out)
    parts = [normalise_clip(Path(c), seconds / len(src), size, out.with_name(f"{out.stem}_{n}.mp4"))
             for n, c in enumerate(src)]  # fmt: skip
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{q.name}'\n" for q in parts))
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", str(out)])  # fmt: skip
    return out


def render_video(
    item_dir: Path,
    clips: list[Path | list[Path]],
    fmt: str,
    label: str = AI_LABEL,
    font: str = "Arial Black",
    hook: str = "",
    cta: str = "",
    brand: dict | None = None,
    music: Path | None = None,
    music_db: float = -24.0,
    on_progress: Callable[[int, int, str], None] | None = None,
    presenter=None,
    chapters: list[tuple[float, str]] | None = None,
    language: str = "hi",
) -> Path:
    """Builds item_dir/final.mp4 from timeline.json, voice.wav, words.json and one clip per segment.
    `presenter` (src.render.presenter.Presenter) puts your cut-out in the bottom corner, under the captions;
    a src.render.talking.Prepared puts your lip-synced face in a circle (Shorts: top-left)."""
    timeline = json.loads((item_dir / "timeline.json").read_text())
    words = [Word(**w) for w in json.loads((item_dir / "words.json").read_text())]
    durations = segment_durations(timeline)
    if len(clips) != len(durations):
        raise ValueError(f"{len(clips)} clips for {len(durations)} segments")
    size = SIZES[fmt]

    work = item_dir / "render"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    from concurrent.futures import ThreadPoolExecutor, as_completed

    pieces: list[Path] = [work / f"shot_{i:03d}.mp4" for i in range(len(clips))]
    with ThreadPoolExecutor(max_workers=FIT_WORKERS) as pool:  # several ffmpeg fits at once, same order
        jobs = [pool.submit(fit_shot, c, d, size, pieces[i]) for i, (c, d) in enumerate(zip(clips, durations, strict=True))]  # fmt: skip
        for done, job in enumerate(as_completed(jobs)):
            job.result()  # re-raises a failed fit
            if on_progress:
                on_progress(done, len(clips), "fitting clips")
    if on_progress:
        on_progress(len(clips), len(clips), "encoding final video with captions")
    (work / "shots.txt").write_text("".join(f"file '{p.name}'\n" for p in pieces))
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(work / "shots.txt"), "-c", "copy", str(work / "visuals.mp4")])  # fmt: skip

    overlay = None
    from src.render import presenter as pres
    from src.render import talking

    if isinstance(presenter, talking.Prepared):  # your lip-synced face in a circle
        overlay = talking.build_overlay(presenter, size, timeline["duration"])
    elif presenter is not None:
        overlay = pres.build_overlay(
            presenter,
            timeline,
            item_dir / "voice.wav",
            size,
            accent=(brand or {}).get("color", "#FFD400"),
            intro_index=(brand or {}).get("intro_index"),
        )
    subs = labelled_captions(words, size, timeline["duration"], label, font)
    if overlay and size[0] > size[1] and isinstance(presenter, talking.Prepared):
        # long videos: the face circle is bottom-left, so the word captions keep clear of it on the left
        subs.styles["Default"].marginl = overlay.x + overlay.width + round(size[0] * 0.01)
        subs.styles["Default"].marginr = round(size[0] * 0.04)
    elif overlay and size[0] > size[1]:  # long videos: the word captions move left, clear of the presenter
        subs.styles["Default"].marginr = size[0] - overlay.x + round(size[0] * 0.02)
        subs.styles["Default"].marginl = round(size[0] * 0.04)
    if brand:  # end card: the call to action plus the channel name and handle
        tag = " · ".join(x for x in (brand["name"], brand.get("handle", "")) if x)
        cta = f"{cta}\\N{tag}" if cta else tag
        add_branding(subs, size, timeline, font, brand)
    if chapters:  # long videos: chapter title cards + the current chapter in the corner
        from src.render.storyline import add_chapter_marks

        add_chapter_marks(
            subs, size, chapters, timeline["duration"], font, (brand or {}).get("color", "#FFD400"), language
        )
    add_overlays(subs, size, timeline["duration"], font, hook, cta).save(str(work / "captions_final.ass"))
    out = item_dir / "final.mp4"
    # The filter-graph syntax treats ':' and '\\' in paths specially, so escape them.
    ass_path = (work / "captions_final.ass").as_posix().replace("\\", "/").replace(":", "\\:")
    inputs = ["-i", str(work / "visuals.mp4"), "-i", str(item_dir / "voice.wav")]
    next_input = 2  # 0 = visuals, 1 = voice
    base, graph = "[0:v]", ""
    if overlay:  # presenter over the footage, under captions and logo (frames arrive through a pipe)
        fifo = work / "presenter.rgba"
        fifo.unlink(missing_ok=True)
        os.mkfifo(fifo)
        inputs += ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{overlay.width}x{overlay.height}",
                   "-r", str(FPS), "-i", str(fifo)]  # fmt: skip
        graph = f"[0:v][{next_input}:v]overlay={overlay.x}:{overlay.y}:format=auto:eof_action=pass[pv];"
        base = "[pv]"
        next_input += 1
    graph += f"{base}ass={ass_path}[v]"
    audio = "[a]"
    if brand and brand.get("logo") and Path(brand["logo"]).is_file():  # channel logo next to the name
        side, x, y = logo_box(size)
        inputs += ["-i", brand["logo"]]
        graph = graph.removesuffix("[v]") + (
            f"[vs];[{next_input}:v]scale={side}:{side},format=rgba,"
            f"colorchannelmixer=aa=0.9[lg];[vs][lg]overlay={x}:{y}:format=auto[v]"
        )
        next_input += 1
    # The voice is brought to YouTube's loudness first (measured, linear), at 48 kHz; a limiter at the
    # end keeps every peak under −1 dBFS so nothing clips.
    graph += f";[1:a]{voice_loudnorm(item_dir / 'voice.wav')}[vn]"
    if music:  # music ducks under the voice (sidechain), then mixes in quietly
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        graph += (
            ";[vn]asplit[vo][vk];"
            f"[{next_input}:a]aresample=48000,volume={music_db}dB,aformat=channel_layouts=mono,"
            "afade=t=in:d=0.6[m];"
            "[m][vk]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[duck];"
            "[vo][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89:attack=3:release=60:level=false[a]"
        )
    else:
        graph += ";[vn]alimiter=limit=0.89:attack=3:release=60:level=false[a]"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex", graph,
           "-map", "[v]", "-map", audio, *FINAL,
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]  # fmt: skip
    feeder = pres.feed(overlay, fifo) if overlay else None
    try:
        if on_progress is None:
            run(cmd)
        else:  # long encodes report their % so the portal's tracker stays live
            _run_with_progress(
                cmd,
                timeline["duration"],
                lambda pct: on_progress(len(clips), len(clips), f"encoding final video {pct}%"),
            )
    finally:
        broken = pres.release(fifo, feeder) if feeder else None
    if broken:
        raise MediaError(f"presenter overlay broke during the render: {broken}") from broken
    return out


def _run_with_progress(cmd: list[str], duration_s: float, report: Callable[[int], None]) -> None:
    """Run ffmpeg with `-progress pipe:1`, calling report(percent) at most every 10 s."""
    import subprocess
    import time

    proc = subprocess.Popen(
        [*cmd[:1], "-progress", "pipe:1", "-nostats", *cmd[1:]],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    last = 0.0
    for line in proc.stdout:  # type: ignore[union-attr]
        if line.startswith("out_time_us=") and time.monotonic() - last > 10:
            try:
                done_s = int(line.split("=", 1)[1]) / 1e6
            except ValueError:
                continue
            report(min(99, int(done_s / max(duration_s, 1) * 100)))
            last = time.monotonic()
    err = proc.stderr.read() if proc.stderr else ""
    if proc.wait() != 0:
        raise MediaError(f"ffmpeg failed ({proc.returncode}): {err.strip()[-800:]}")


def grab_frame(video: Path, at_s: float, out: Path) -> Path:
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at_s:.2f}", "-i", str(video),
         "-frames:v", "1", "-q:v", "2", str(out)])  # fmt: skip
    return out
