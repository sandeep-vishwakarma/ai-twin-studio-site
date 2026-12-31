"""Information slides: bullets, stat cards, spec tables, steps, checklists, alerts, timelines, quotes.

Each slide is an HTML page (desk colours + the channel's accent) shot to PNG by headless Chrome, which
shapes Devanagari properly. A slide is shot once per *reveal state* — first item, first two, … — and
ffmpeg fades each state in at the moment its words are spoken (word timings from voice QA), so points
appear as the presenter says them. The card sits clear of the captions and the Shorts buttons.
"""

import html
import os
import re
import shutil
import subprocess
from pathlib import Path

from src.audio.align import Word, norm_token
from src.media import MediaError, run
from src.render.compose import INTERMEDIATE

CHROME_PATHS = (
    os.environ.get("AITWIN_CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
)
FONT_STACK = (
    "'Kohinoor Devanagari', 'Mukta', 'Noto Sans Devanagari', 'Avenir Next', 'Helvetica Neue', sans-serif"
)
FADE_S = 0.3
MULTI = ("bullets", "steps", "checklist", "alert", "timeline", "agenda", "recap")  # revealed item by item


def chrome() -> str:
    for p in CHROME_PATHS:
        if p and Path(p).is_file() and os.access(p, os.X_OK):
            return p
    raise MediaError("Google Chrome not found (needed to draw slides); set AITWIN_CHROME")


def units(scene: dict) -> list[str]:
    """The pieces revealed one after another (their text is used to find when they're spoken)."""
    if scene["kind"] in MULTI:
        return scene.get("items") or []
    if scene["kind"] == "compare":
        return [" ".join(r) for r in scene.get("rows") or []]
    return [" ".join([scene.get("heading", ""), scene.get("value", ""), *scene.get("items", [])])]


def reveal_times(texts: list[str], start: float, duration: float, words: list[Word]) -> list[float]:
    """Seconds into the segment at which each unit appears: when its first distinctive word is spoken,
    else evenly spread. The first unit is up straight away; times only move forward."""
    seg_words = [w for w in words if start - 0.05 <= w.start < start + duration]
    n = len(texts)
    times = []
    for k, text in enumerate(texts):
        even = duration * 0.85 * k / max(n, 1)
        if k == 0:
            times.append(0.0)
            continue
        keys = [norm_token(t) for t in text.split() if len(norm_token(t)) > 2]
        hit = next(
            (
                w.start - start
                for w in seg_words
                if norm_token(w.text) in keys and w.start - start > times[-1] + 0.4
            ),
            None,
        )
        t = hit if hit is not None and hit < duration - 0.6 else even
        times.append(round(max(t, times[-1] + 0.5), 3))
    return [min(t, max(0.0, duration - 0.7)) for t in times]


def _e(text: str) -> str:
    return html.escape(str(text or ""))


SOURCE_WORDS = {"hi": ("डेस्क", "जानकारी", "स्रोत"), "en": ("Desk", "Based on", "Source")}


def _image_uri(path: str) -> str:
    import base64

    return "data:image/png;base64," + base64.b64encode(Path(path).read_bytes()).decode()


def _source_body(scene: dict, theme: dict) -> str:
    """Our own article card, or a screenshot of an official page in a browser frame, with the source."""
    desk, based, source = SOURCE_WORDS.get(theme.get("lang", "hi"), SOURCE_WORDS["en"])
    items = scene.get("items") or []
    label = _e(scene.get("label"))
    if scene["kind"] == "page" and scene.get("shot"):
        from urllib.parse import urlparse

        host = _e(urlparse(scene.get("source_url", "")).hostname or "")
        head = f'<h1 class="phead">{_e(scene.get("heading"))}</h1>' if scene.get("heading") else ""
        return (
            f'{head}<div class="browser u" data-u="0"><div class="bbar"><b></b><b></b><b></b>'
            f'<span>🔒 {host}</span></div><img src="{_image_uri(scene["shot"])}"></div>'
            f'<div class="src">{source}: {label}</div>'
        )
    date = f"<span>{_e(theme.get('date', ''))}</span>" if theme.get("date") else ""
    lines = "".join(f'<p class="lede{" hl" if i == 0 else ""}">{_e(t)}</p>' for i, t in enumerate(items))
    return (
        f'<div class="mast"><b>{_e(theme.get("tag", ""))} {desk}</b>{date}</div>'
        f'<div class="article u" data-u="0"><h1>{_e(scene.get("heading"))}</h1>{lines}</div>'
        f'<div class="src">{based}: {label}</div>'
    )


def _body(scene: dict, theme: dict | None = None) -> str:
    kind, items = scene["kind"], scene.get("items") or []
    if kind in ("article", "page"):
        return _source_body(scene, theme or {})
    head = f"<h1>{_e(scene.get('heading'))}</h1>" if scene.get("heading") else ""
    if kind == "title":
        sub = f'<p class="sub u" data-u="0">{_e(items[0])}</p>' if items else ""
        return f'<div class="title">{head}<div class="bar"></div>{sub}</div>'
    if kind == "stat":
        return (
            f'{head}<div class="stat u" data-u="0"><div class="value">{_e(scene.get("value"))}</div>'
            f'<div class="label">{_e(scene.get("label"))}</div></div>'
        )
    if kind == "quote":
        who = f'<div class="who">— {_e(scene.get("label"))}</div>' if scene.get("label") else ""
        return f'{head}<div class="quote u" data-u="0"><span class="mark">“</span>{_e(items[0] if items else "")}{who}</div>'
    if kind == "compare":
        cols = scene.get("columns") or []
        th = "".join(f"<th>{_e(c)}</th>" for c in cols)
        trs = "".join(
            f'<tr class="u" data-u="{i}">' + "".join(f"<td>{_e(c)}</td>" for c in r) + "</tr>"
            for i, r in enumerate(scene.get("rows") or [])
        )
        return f'{head}<table class="cmp"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>'
    if kind == "timeline":
        lis = ""
        for i, it in enumerate(items):
            when, _, what = it.partition(":")
            lis += (
                f'<li class="u" data-u="{i}"><b>{_e(when.strip())}</b><span>{_e(what.strip())}</span></li>'
                if what
                else f'<li class="u" data-u="{i}"><span>{_e(it)}</span></li>'
            )
        return f'{head}<ul class="tl">{lis}</ul>'
    marker = {"steps": "num", "agenda": "num", "checklist": "tick", "recap": "tick", "alert": "warn"}.get(
        kind, "dot"
    )
    lis = "".join(
        f'<li class="u {marker}" data-u="{i}"><i>{i + 1 if marker == "num" else ""}</i><span>{_e(it)}</span></li>'
        for i, it in enumerate(items)
    )
    if kind == "alert":
        head = f'<div class="alerthead"><i>!</i>{head}</div>'
    two = " two" if kind in ("agenda", "recap") and len(items) > 5 else ""  # long chapter lists: 2 columns
    return f'{head}<ul class="list{two}">{lis}</ul>'


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html{font-size:VAR_FSpx}
body{width:VAR_Wpx;height:VAR_Hpx;overflow:hidden;font-family:VAR_FONT;color:#f8fafc;
 background:radial-gradient(120% 70% at 85% 0%,VAR_ACCENT33 0%,transparent 55%),linear-gradient(160deg,VAR_BG1,VAR_BG2)}
body:before{content:"";position:absolute;inset:0;opacity:.07;
 background-image:linear-gradient(#fff 1px,transparent 1px),linear-gradient(90deg,#fff 1px,transparent 1px);background-size:6rem 6rem}
.card{position:absolute;left:VAR_Lpx;top:VAR_Tpx;width:VAR_CWpx;height:VAR_CHpx;padding:4.6rem 3.4rem 3.2rem;overflow:hidden;
 border-radius:2.4rem;background:rgba(15,23,42,.72);border:1px solid rgba(255,255,255,.12);
 box-shadow:0 2rem 5rem rgba(0,0,0,.45);display:flex;flex-direction:column;justify-content:center;gap:2rem}
.card:before{content:"";position:absolute;left:0;top:0;bottom:0;width:.7rem;background:VAR_ACCENT}
.tag{position:absolute;top:1.6rem;right:2.2rem;font-size:1.25rem;letter-spacing:.18em;text-transform:uppercase;color:VAR_ACCENT;opacity:.9;font-weight:700}
h1{font-size:4.1rem;line-height:1.2;font-weight:800;letter-spacing:-.01em}
.title{display:flex;flex-direction:column;gap:1.6rem}.title h1{font-size:5.6rem}
.bar{width:8rem;height:.6rem;border-radius:1rem;background:VAR_ACCENT}
.sub{font-size:2.8rem;color:#cbd5e1}
.list{list-style:none;display:flex;flex-direction:column;gap:1.5rem}
.list li{display:flex;align-items:flex-start;gap:1.5rem;font-size:3.2rem;line-height:1.3;font-weight:600}
.list li i{flex:none;font-style:normal;width:3.4rem;height:3.4rem;margin-top:.15rem;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:2rem;font-weight:800}
.list.two{display:grid;grid-template-columns:1fr 1fr;gap:1.4rem 3rem}.list.two li{font-size:2.7rem}
.dot i{background:transparent}.dot i:after{content:"";width:1.1rem;height:1.1rem;border-radius:50%;background:VAR_ACCENT}
.num i{background:VAR_ACCENT;color:#0b1020}
.tick i{background:#22c55e;color:#04210f}.tick i:after{content:"✓"}
.warn i{background:#f59e0b;color:#1f1300}.warn i:after{content:"!"}
.alerthead{display:flex;align-items:center;gap:1.6rem;padding:1.2rem 1.6rem;border-radius:1.4rem;background:rgba(239,68,68,.18);border:1px solid rgba(239,68,68,.5)}
.alerthead i{flex:none;font-style:normal;width:4.2rem;height:4.2rem;border-radius:1rem;background:#ef4444;color:#fff;display:flex;align-items:center;justify-content:center;font-size:3rem;font-weight:900}
.alerthead h1{font-size:3.6rem;color:#fecaca}
.stat{display:flex;flex-direction:column;gap:1rem}
.value{font-size:9rem;line-height:1.05;font-weight:900;color:VAR_ACCENT;letter-spacing:-.02em}
.label{font-size:3rem;color:#e2e8f0;font-weight:600}
.quote{font-size:3.8rem;line-height:1.35;font-weight:700}.mark{color:VAR_ACCENT;font-size:7rem;line-height:0;vertical-align:-2.4rem;margin-right:.6rem}
.who{margin-top:1.4rem;font-size:2.4rem;color:#94a3b8;font-weight:600}
.cmp{width:100%;border-collapse:separate;border-spacing:0 .8rem;font-size:2.8rem}
.cmp th{text-align:left;color:VAR_ACCENT;font-size:2.4rem;padding:0 1.2rem;font-weight:800}
.cmp td{background:rgba(255,255,255,.06);padding:1.2rem;font-weight:600}
.cmp td:first-child{color:#94a3b8;border-radius:1rem 0 0 1rem;font-weight:500}.cmp td:last-child{border-radius:0 1rem 1rem 0}
.tl{list-style:none;position:relative;display:flex;flex-direction:column;gap:1.8rem;padding-left:3.4rem}
.tl:before{content:"";position:absolute;left:.9rem;top:.8rem;bottom:.8rem;width:.35rem;background:rgba(255,255,255,.2)}
.tl li{position:relative;display:flex;flex-direction:column;gap:.3rem;font-size:3rem;font-weight:600}
.tl li:before{content:"";position:absolute;left:-3.05rem;top:.9rem;width:1.5rem;height:1.5rem;border-radius:50%;background:VAR_ACCENT;box-shadow:0 0 0 .5rem VAR_ACCENT33}
.tl b{color:VAR_ACCENT;font-size:2.3rem}
.mast{display:flex;justify-content:space-between;align-items:baseline;padding-bottom:1rem;border-bottom:.35rem solid VAR_ACCENT;font-size:2.2rem;color:#cbd5e1}
.mast b{color:VAR_ACCENT;letter-spacing:.06em;text-transform:uppercase}
.article{display:flex;flex-direction:column;gap:1.4rem}.article h1{font-size:4.4rem;line-height:1.18}
.lede{font-size:2.9rem;line-height:1.4;color:#e2e8f0}
.hl{background:linear-gradient(transparent 55%,VAR_ACCENT66 55%);display:inline;box-decoration-break:clone;-webkit-box-decoration-break:clone}
.src{font-size:2rem;color:#94a3b8;font-weight:600}
.phead{font-size:3.2rem}
.browser{flex:none;height:VAR_BHpx;display:flex;flex-direction:column;border-radius:1.4rem;overflow:hidden;background:#fff;box-shadow:0 1rem 3rem rgba(0,0,0,.4)}
.bbar{flex:none;display:flex;align-items:center;gap:.7rem;padding:.9rem 1.2rem;background:#e2e8f0;color:#334155;font-size:1.8rem}
.bbar b{width:1.1rem;height:1.1rem;border-radius:50%;background:#94a3b8}
.bbar span{margin-left:1rem;padding:.3rem 1.2rem;border-radius:1rem;background:#fff}
.browser img{flex:1;min-height:0;width:100%;object-fit:cover;object-position:center center}
.hide{visibility:hidden}
"""

FIT_JS = """
<script>
const c=document.querySelector('.card');let fs=parseFloat(getComputedStyle(document.documentElement).fontSize);
for(let i=0;i<60&&c.scrollHeight>c.clientHeight+2;i++){fs*=0.95;document.documentElement.style.fontSize=fs+'px';}
document.querySelectorAll('.u').forEach(e=>{if(+e.dataset.u>=VAR_SHOW)e.classList.add('hide')});
</script>"""


def layout(size: tuple[int, int]) -> dict:
    """Where the card goes: Shorts keep the top (hook title, name) and the bottom third (captions,
    YouTube's buttons) clear; long videos keep the caption band at the bottom clear."""
    w, h = size
    if h > w:
        return {
            "L": round(w * 0.06),
            "T": round(h * 0.14),
            "CW": round(w * 0.88),
            "CH": round(h * 0.49),
            "FS": 24,
        }
    return {
        "L": round(w * 0.08),
        "T": round(h * 0.07),
        "CW": round(w * 0.84),
        "CH": round(h * 0.56),
        "FS": 20,
    }


def page(scene: dict, size: tuple[int, int], theme: dict, show: int) -> str:
    """The HTML for one reveal state (`show` units visible)."""
    lay = layout(size)
    accent = theme.get("accent", "")
    accent = accent if re.fullmatch(r"#[0-9a-fA-F]{6}", accent or "") else "#FFD400"
    bg = [c if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else "#0b1020" for c in theme["bg"]]
    css = CSS
    for k, v in {
        "VAR_FONT": FONT_STACK, "VAR_W": size[0], "VAR_H": size[1], "VAR_FS": lay["FS"],
        "VAR_L": lay["L"], "VAR_T": lay["T"], "VAR_CW": lay["CW"], "VAR_CH": lay["CH"],
        "VAR_ACCENT": accent, "VAR_BG1": bg[0], "VAR_BG2": bg[1], "VAR_BH": round(lay["CH"] * 0.66),
    }.items():  # fmt: skip
        css = css.replace(k, str(v))
    tag = f'<div class="tag">{_e(theme.get("tag", ""))}</div>' if theme.get("tag") else ""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head><body>'
        f'<div class="card">{tag if scene["kind"] not in ("article", "page") else ""}{_body(scene, theme)}</div>'
        f"{FIT_JS.replace('VAR_SHOW', str(show))}</body></html>"
    )


def shoot(html_text: str, out: Path, size: tuple[int, int], profile: Path | None = None) -> Path:
    src = out.with_suffix(".html")
    src.write_text(html_text, encoding="utf-8")
    cmd = [
        chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
        "--no-first-run", "--no-default-browser-check", f"--user-data-dir={profile or out.parent.parent / '.chrome'}",
        f"--window-size={size[0]},{size[1]}", "--virtual-time-budget=1500", f"--screenshot={out}", src.as_uri(),
    ]  # fmt: skip
    out.unlink(missing_ok=True)  # never pass off an older drawing as this one
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    except subprocess.TimeoutExpired as e:
        raise MediaError("Chrome timed out drawing a slide") from e
    if done.returncode != 0 or not out.exists() or out.stat().st_size < 1000:
        raise MediaError(f"Chrome didn't draw {out.name}")
    return out


SHOOT_WORKERS = 4  # Chrome launches at once; each needs its own profile folder


def _shoot_all(pages: list[str], work: Path, size: tuple[int, int]) -> list[Path]:
    """Screenshot every reveal state in parallel (each Chrome launch is ~1–2 s of mostly start-up)."""
    import queue
    from concurrent.futures import ThreadPoolExecutor

    # The profile folders live inside this slide's own work folder: two slides drawn at the same time
    # (post_maker draws slides in parallel) used to share slides/.chrome*, and the second Chrome exited
    # at once — ~39% of slides failed that way and fell back to stock footage.
    free: queue.Queue[Path] = queue.Queue()
    for k in range(min(SHOOT_WORKERS, len(pages))):
        free.put(work / f".chrome{k}")

    def one(k: int) -> Path:
        profile = free.get()
        try:
            try:
                return shoot(pages[k], work / f"s{k}.png", size, profile)
            except MediaError:  # one retry with a brand-new profile before the slide is given up
                shutil.rmtree(profile, ignore_errors=True)
                return shoot(pages[k], work / f"s{k}.png", size, profile)
        finally:
            free.put(profile)

    with ThreadPoolExecutor(max_workers=SHOOT_WORKERS) as pool:
        return list(pool.map(one, range(len(pages))))


def slide_clip(
    scene: dict,
    seconds: float,
    size: tuple[int, int],
    theme: dict,
    words: list[Word],
    start: float,
    out: Path,
) -> Path:
    """An mp4 of `seconds` for one slide: each reveal state fades in when its words are spoken."""
    work = out.parent / f"{out.stem}_states"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        texts = units(scene) or [""]
        if scene.get("all"):  # shown complete from the start (a recap's second line)
            texts, times = [""], [0.0]
            states = _shoot_all([page(scene, size, theme, 10_000)], work, size)
        else:
            times = reveal_times(texts, start, seconds, words)
            states = _shoot_all([page(scene, size, theme, k + 1) for k in range(len(texts))], work, size)
        inputs = []
        for png in states:
            inputs += ["-loop", "1", "-t", f"{seconds:.3f}", "-i", str(png)]
        graph = f"[0:v]fps=30,format=yuv420p,fade=in:st=0:d={FADE_S}[b0]"
        for k in range(1, len(states)):
            graph += (
                f";[{k}:v]fps=30,format=rgba,fade=in:st={times[k]:.3f}:d={FADE_S}:alpha=1[s{k}]"
                f";[b{k - 1}][s{k}]overlay=0:0:format=auto[b{k}]"
            )
        graph += f";[b{len(states) - 1}]format=yuv420p,setsar=1[v]"
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex", graph,
            "-map", "[v]", "-t", f"{seconds:.3f}", *INTERMEDIATE, str(out),
        ])  # fmt: skip
    finally:
        shutil.rmtree(work, ignore_errors=True)  # the states are only needed for this encode
    return out


def has_numbers_only_from(scene: dict, line: str) -> bool:  # used by tests / the director
    nums = lambda t: {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", t)}  # noqa: E731
    text = " ".join([scene.get("heading", ""), scene.get("value", ""), *scene.get("items", []),
                     *(" ".join(r) for r in scene.get("rows", []))])  # fmt: skip
    return nums(text) <= nums(line)
