"""Thumbnails drawn as HTML/CSS in headless Chrome (the same Chrome that draws slides), one template family
per desk, themed with the channel's colour and logo, with the presenter's cut-out face and a background
that shows the topic. Every thumbnail passes a quality gate before it is used (see `check`).

  ThumbSpec ──html()──► page ──slides.shoot──► PNG ──► JPEG (< 2 MB)
                              └─measure() (Chrome --dump-dom): final font size, text boxes, overflow
"""

import base64
import colorsys
import html as _html
import json
import re
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageStat

from src.render.slides import FONT_STACK, chrome, shoot

SIZE = (1280, 720)
# YouTube's duration badge sits bottom-right; nothing we need read may sit there
BADGE_ZONE = (1050, 615, 1280, 720)
SMALL_W = 168  # thumbnail width on a phone's home feed
# Shorts cover: the Shorts player covers the bottom (title, channel, music) and the right (like / comment …)
V_SIZE = (1080, 1920)
V_KEEP_OUT = [(0, 1420, 1080, 1920), (930, 880, 1080, 1920)]
V_SMALL_W = 120  # a Short on the channel page / search shelf
MIN_LETTER_PX = 9  # letter height that must survive at SMALL_W
CAP_RATIO = 0.7  # cap/letter height ≈ 0.7 × font size
MAX_BYTES = 2_000_000
DEVANAGARI_FONT = Path("/System/Library/Fonts/Kohinoor.ttc")

HEAD_SPAN = 2.4  # circle width ÷ head width: head, hair and shoulders in the circle, nothing cut
DISC = (1015, 395, 225)  # face circle: centre x, centre y, radius (clear of the duration badge)
V_DISC = (540, 680, 275)  # Shorts cover: the circle in the middle, under the logo and label
TEMPLATES = ("bold", "alert", "document", "money", "device")
DESK_TEMPLATE = {
    "cyber_alert": "alert",
    "gov_schemes": "document",
    "finance": "money",
    "tech_howto": "device",
}
ALERT_WORD = {"hi": "⚠ सावधान", "en": "⚠ ALERT"}


class ThumbError(RuntimeError):
    pass


@dataclass
class ThumbSpec:
    hook: str
    template: str = "bold"
    kicker: str = ""
    number: str = ""
    language: str = "hi"
    accent: str = "#FFD400"
    bg_colors: tuple[str, str] = ("#0b1020", "#1b2540")
    background: Path | None = None  # photo/frame that shows the topic; None = drawn gradient
    face: Path | None = None  # transparent cut-out PNG; None = faceless
    logo: Path | None = None
    channel_name: str = ""  # curved around the outside of the face circle
    vertical: bool = False  # 1080×1920 Shorts cover instead of the 1280×720 thumbnail

    @property
    def size(self) -> tuple[int, int]:
        return V_SIZE if self.vertical else SIZE


@dataclass
class Result:
    path: Path
    problems: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems


def _e(text: str) -> str:
    return _html.escape(text or "", quote=True)


def _uri(path: Path | None) -> str:
    if not path or not Path(path).is_file():
        return ""
    mime = "image/png" if str(path).lower().endswith(".png") else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()


def _hex(c: str, default: str) -> str:
    return c if re.fullmatch(r"#[0-9a-fA-F]{6}", c or "") else default


def _luma(c: str) -> float:
    r, g, b = (int(c[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def bright(c: str) -> str:
    """The accent as a vivid, light colour of the same hue, so it reads on a dark thumbnail
    (a brown or navy brand colour turns into orange or sky blue; grey stays a light grey)."""
    r, g, b = (int(c[i : i + 2], 16) / 255 for i in (1, 3, 5))
    h, light, sat = colorsys.rgb_to_hls(r, g, b)
    if sat > 0.15:
        sat = max(sat, 0.9)
    light = min(max(light, 0.62), 0.72)
    return "#" + "".join(f"{round(v * 255):02x}" for v in colorsys.hls_to_rgb(h, light, sat))


def head_crop(cutout: Path, out: Path) -> Path:
    """A square crop of a cut-out photo around the head and shoulders: the person's width, from just above
    the hair down, so the face fills the circle the same way on every photo."""
    with Image.open(cutout) as im:
        im = im.convert("RGBA")
        box = im.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox()
        if not box:
            return cutout
        x0, y0, x1, y1 = box
        mask = np.asarray(im.getchannel("A")) > 40
        # the head's width: widest row in the top third of the person that is still narrower than the
        # shoulders (wide video frames run edge to edge, so the person's full width says nothing)
        widths = [(r.nonzero()[0][[0, -1]], r.sum()) for r in mask[y0 : y0 + (y1 - y0) // 3] if r.any()]
        head = [(lo_hi, w) for lo_hi, w in widths if w < 0.62 * (x1 - x0)] or widths
        (hx0, hx1), _ = max(head, key=lambda t: t[1])
        side = round((hx1 - hx0 + 1) * HEAD_SPAN)
        cx = (hx0 + hx1) / 2
        top = y0 - round(side * 0.1)
        side = min(
            side, im.height - top
        )  # never past the photo's bottom edge (no empty gap under the shoulders)
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.paste(im.crop((round(cx - side / 2), top, round(cx + side / 2), top + side)), (0, 0))
        sq.save(out)
    return out


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1280px;height:720px;overflow:hidden;background:#000}
body{font-family:FONTS;position:relative;color:#fff}
.bg{position:absolute;inset:0;background:linear-gradient(135deg,BG1,BG2);}
.bg.photo{background-size:cover;background-position:center;filter:saturate(1.35) contrast(1.1) brightness(.92)}
.glow{position:absolute;inset:0;background:radial-gradient(circle at 78% 45%,ACCENT55 0%,transparent 55%)}
.shade{position:absolute;inset:0;background:linear-gradient(90deg,rgba(0,0,0,.88) 0%,rgba(0,0,0,.62) 42%,
  rgba(0,0,0,.08) 72%,rgba(0,0,0,0) 100%)}
.shade.noface{background:linear-gradient(0deg,rgba(0,0,0,.85) 0%,rgba(0,0,0,.35) 55%,rgba(0,0,0,.15) 100%)}
.disc{position:absolute;left:CXpx;top:CYpx;width:DIApx;height:DIApx;border-radius:50%;overflow:hidden;
  background:radial-gradient(circle at 50% 35%,HILITE 0%,ACCENT 55%,#000 120%);
  box-shadow:0 0 0 12px ACCENT,0 0 0 18px #fff,0 18px 40px rgba(0,0,0,.7)}
.disc img{position:absolute;left:0;top:0;width:100%}
.arc{position:absolute;left:0;top:0;width:1280px;height:720px;overflow:visible}
.arc text{font-family:FONTS;font-weight:900;font-size:44px;letter-spacing:2px;fill:#fff;stroke:#000;stroke-width:9px;
  paint-order:stroke fill;stroke-linejoin:round}
.logo{position:absolute;left:34px;top:30px;width:92px;height:92px;border-radius:50%;border:5px solid #fff;
  object-fit:cover;box-shadow:0 6px 18px rgba(0,0,0,.6)}
.kicker{position:absolute;left:142px;top:44px;max-width:620px;padding:8px 22px;border-radius:12px;background:ACCENT;
  color:#111;font-weight:900;font-size:46px;line-height:1.15;white-space:nowrap;overflow:hidden;
  box-shadow:0 6px 0 rgba(0,0,0,.45)}
.kicker.nologo{left:40px}
.t{font-weight:900;letter-spacing:-.5px;-webkit-text-stroke:12px #000;paint-order:stroke fill;
  text-shadow:0 8px 0 rgba(0,0,0,.55),0 0 28px rgba(0,0,0,.6);line-height:1.08;overflow:hidden;word-break:keep-all}
.hook{position:absolute;left:44px;bottom:70px;width:HOOKW;height:360px;display:flex;align-items:flex-end;
  font-size:150px;color:#fff}
.hook b{color:HILITE;font-weight:900}
.number{position:absolute;left:44px;top:150px;width:HOOKW;height:230px;font-size:210px;color:ACCENT;
  display:flex;align-items:center}
.band{position:absolute;left:-40px;top:150px;transform:rotate(-4deg);background:#E00000;color:#fff;padding:6px 60px 6px 80px;
  font-weight:900;font-size:64px;box-shadow:0 8px 0 rgba(0,0,0,.5);border:4px solid #fff}
.alert .hook{color:#FFE600}
.alert .shade{background:linear-gradient(90deg,rgba(60,0,0,.9) 0%,rgba(40,0,0,.6) 45%,rgba(0,0,0,0) 75%)}
.doc{position:absolute;left:440px;top:120px;width:300px;height:200px;transform:rotate(7deg);background:#fff;border-radius:18px;
  box-shadow:0 14px 30px rgba(0,0,0,.6);padding:20px;display:grid;grid-template-columns:90px 1fr;gap:14px}
.doc .pic{background:#cfd8e3;border-radius:10px;height:110px}
.doc .ln{height:14px;background:#c7ced8;border-radius:7px;margin:10px 0}
.doc .tick{position:absolute;right:-26px;bottom:-26px;width:84px;height:84px;border-radius:50%;background:#16a34a;color:#fff;
  font-size:60px;font-weight:900;display:flex;align-items:center;justify-content:center;border:5px solid #fff}
.phone{position:absolute;left:520px;top:40px;width:230px;height:450px;border-radius:36px;background:#111;border:10px solid #222;
  transform:rotate(-8deg);box-shadow:0 0 0 3px ACCENT,0 0 50px ACCENT88,0 20px 40px rgba(0,0,0,.7);overflow:hidden}
.phone .scr{position:absolute;inset:0;background-size:cover;background-position:center;filter:saturate(1.3)}
.arrow{position:absolute;left:380px;top:110px;width:420px;height:330px;opacity:.9}
"""

V_CSS = """
html,body{width:1080px;height:1920px}
.arc{width:1080px;height:1920px}
.shade,.alert .shade,.shade.noface{background:linear-gradient(180deg,rgba(0,0,0,.6) 0%,rgba(0,0,0,.1) 30%,
  rgba(0,0,0,.45) 52%,rgba(0,0,0,.9) 72%,rgba(0,0,0,.95) 100%)}
.glow{background:radial-gradient(circle at 50% 38%,ACCENT66 0%,transparent 55%)}
.logo{top:200px;left:40px;width:110px;height:110px}
.kicker{top:218px;left:170px;font-size:52px;max-width:740px}
.kicker.nologo{left:40px}
.band{top:1010px;left:-30px;font-size:62px}
.hook{left:50px;top:1110px;bottom:auto;width:860px;height:300px;font-size:140px}
.doc,.phone,.arrow,.number{display:none}
"""

FIT_JS = """
<script>
const out={};
for(const el of document.querySelectorAll('.fit')){
  let fs=parseFloat(getComputedStyle(el).fontSize);const min=+el.dataset.min||40;
  const span=el.firstElementChild;
  const fits=()=>span.scrollWidth<=el.clientWidth+1&&span.offsetHeight<=el.clientHeight+1&&
    Math.round(span.offsetHeight/(fs*1.08))<=(+el.dataset.lines||2);
  for(let i=0;i<80&&!fits()&&fs>min*0.6;i++){fs-=4;el.style.fontSize=fs+'px';}
  const r=el.getBoundingClientRect(), s=span.getBoundingClientRect();
  out[el.dataset.name]={fs:fs,ok:fits(),box:[s.left,s.top,s.right,s.bottom],lines:Math.round(s.height/(fs*1.08))};
}
document.body.setAttribute('data-m',JSON.stringify(out));
</script>"""


def html(spec: ThumbSpec) -> str:
    accent = _hex(spec.accent, "#FFD400")
    bg1, bg2 = (_hex(c, "#0b1020") for c in spec.bg_colors)
    face_uri, logo_uri, bg_uri = _uri(spec.face), _uri(spec.logo), _uri(spec.background)
    tpl = spec.template if spec.template in TEMPLATES else "bold"
    hook_w = "720px" if face_uri else "960px"  # ends left of the duration badge
    disc = V_DISC if spec.vertical else DISC
    w, h = spec.size
    css = CSS + (V_CSS if spec.vertical else "")
    for k, v in {
        "CX": str(disc[0] - disc[2]),
        "CY": str(disc[1] - disc[2]),
        "DIA": str(2 * disc[2]),
        "FONTS": FONT_STACK,
        "BG1": bg1,
        "BG2": bg2,
        "HILITE": bright(accent),
        "ACCENT": accent,
        "HOOKW": hook_w,
    }.items():
        css = css.replace(k, v)
    words = spec.hook.split()
    hook = (
        _e(" ".join(words[:-1])) + (" " if len(words) > 1 else "") + f"<b>{_e(words[-1])}</b>"
        if words
        else ""
    )
    parts = [
        f'<div class="bg{" photo" if bg_uri else ""}" style="{f"background-image:url({bg_uri})" if bg_uri else ""}"></div>',
        "" if bg_uri else '<div class="glow"></div>',
        f'<div class="shade{"" if face_uri else " noface"}"></div>',
    ]
    if tpl == "alert":
        parts.append(f'<div class="band">{_e(ALERT_WORD.get(spec.language, ALERT_WORD["en"]))}</div>')
    elif tpl == "document":
        parts.append('<div class="doc"><div class="pic"></div><div><div class="ln"></div><div class="ln"></div>'
                     '<div class="ln" style="width:70%"></div></div><div class="tick">✔</div></div>')  # fmt: skip
    elif tpl == "device":
        scr = f'style="background-image:url({bg_uri})"' if bg_uri else f'style="background:{accent}"'
        parts.append(f'<div class="phone"><div class="scr" {scr}></div></div>')
    elif tpl == "money":
        parts.append(
            f'<svg class="arrow" viewBox="0 0 420 330"><polyline points="10,300 140,200 230,240 400,40" fill="none" '
            f'stroke="{accent}" stroke-width="26" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<polygon points="400,40 330,50 390,110" fill="{accent}"/></svg>'
        )
    if face_uri:
        parts.append(f'<div class="disc"><img src="{face_uri}"></div>')
        if spec.channel_name:
            cx, cy, r = disc[0], disc[1], disc[2] + 36  # outside the ring, along the top
            parts.append(
                f'<svg class="arc" viewBox="0 0 {w} {h}"><path id="arc" fill="none" d="M {cx - r},{cy} '
                f'A {r},{r} 0 0 1 {cx + r},{cy}"/><text text-anchor="middle"><textPath href="#arc" '
                f'startOffset="50%">{_e(spec.channel_name)}</textPath></text></svg>'
            )
    if logo_uri:
        parts.append(f'<img class="logo" src="{logo_uri}">')
    if spec.kicker:
        parts.append(f'<div class="kicker{"" if logo_uri else " nologo"}">{_e(spec.kicker)}</div>')
    if spec.number and tpl in ("money", "bold"):
        parts.append(
            f'<div class="number t fit" data-name="number" data-min="120" data-lines="1"><span>{_e(spec.number)}</span></div>'
        )
    hook_box = ' style="height:300px;font-size:130px"' if spec.number and tpl in ("money", "bold") else ""
    parts.append(
        f'<div class="hook t fit" data-name="hook" data-min="100" data-lines="2"{hook_box}><span>{hook}</span></div>'
    )
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head>'
        f'<body class="{tpl}">{"".join(parts)}{FIT_JS}</body></html>'
    )


def measure(page: str, work: Path, size: tuple[int, int] = SIZE) -> dict:
    """Runs the page's fit script in Chrome and reads back the final font sizes and text boxes."""
    src = work / "thumb_measure.html"
    src.write_text(page, encoding="utf-8")
    cmd = [chrome(), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           f"--user-data-dir={work / '.chrome-measure'}", f"--window-size={size[0]},{size[1]}",
           "--virtual-time-budget=1500", "--dump-dom", src.as_uri()]  # fmt: skip
    try:
        dom = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False).stdout
    except subprocess.TimeoutExpired as e:
        raise ThumbError("Chrome timed out measuring the thumbnail") from e
    m = re.search(r'data-m="([^"]*)"', dom)
    if not m:
        raise ThumbError("Chrome did not run the thumbnail's fit script")
    return json.loads(_html.unescape(m.group(1)))


def _overlaps(box: list[float], zone: tuple[int, int, int, int]) -> bool:
    return box[0] < zone[2] and box[2] > zone[0] and box[1] < zone[3] and box[3] > zone[1]


def check(spec: ThumbSpec, metrics: dict, image: Path) -> list[str]:
    """The quality gate: readable on a phone, fits, renders the script, keeps clear of the duration badge."""
    problems = []
    hook = metrics.get("hook")
    if not hook:
        return ["hook text missing"]
    if not hook["ok"]:
        problems.append("hook does not fit in two lines — shorten it")
    size, small_w = (V_SIZE, V_SMALL_W) if spec.vertical else (SIZE, SMALL_W)
    zones = V_KEEP_OUT if spec.vertical else [BADGE_ZONE]
    letter = hook["fs"] * CAP_RATIO * small_w / size[0]
    if letter < MIN_LETTER_PX:
        problems.append(
            f"hook too small on a phone ({letter:.1f}px letters at {small_w}px wide) — shorten it"
        )
    for name, m in metrics.items():
        if any(_overlaps(m["box"], z) for z in zones):
            problems.append(
                f"{name} runs under YouTube's " + ("Shorts buttons" if spec.vertical else "duration badge")
            )
    if re.search(r"[\u0900-\u097F]", spec.hook + spec.kicker + spec.number) and not DEVANAGARI_FONT.exists():
        problems.append("Hindi font missing — Devanagari would render as boxes")
    with Image.open(image) as im:
        small = im.convert("L").resize((small_w, round(small_w * size[1] / size[0])))
        k = small_w / size[0]
        x0, y0, x1, y1 = (round(v * k) for v in hook["box"])
        region = small.crop((max(0, x0), max(0, y0), max(x0 + 1, x1), max(y0 + 1, y1)))
        if ImageStat.Stat(region).stddev[0] < 35:
            problems.append("hook has too little contrast with its background")
    return problems


def render(spec: ThumbSpec, out: Path) -> Result:
    """Draws the thumbnail (JPEG at `out`) and runs the quality gate. Raises ThumbError if Chrome fails."""
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / ".thumb"
    work.mkdir(exist_ok=True)
    if spec.face:
        spec = replace(spec, face=head_crop(spec.face, work / "face.png"))
    page = html(spec)
    metrics = measure(page, work, spec.size)
    png = shoot(page, work / "thumb.png", spec.size, profile=work / ".chrome")
    with Image.open(png) as im:
        rgb = im.convert("RGB")
        for q in (92, 85, 75):
            rgb.save(out, "JPEG", quality=q, optimize=True)
            if out.stat().st_size < MAX_BYTES:
                break
    return Result(out, check(spec, metrics, out), metrics)


STOP = {"the", "and", "with", "for", "from", "into", "showing", "show", "close", "closeup", "up", "of", "on", "in",
        "a", "an", "at", "to", "its", "their", "his", "her", "indian", "india"}  # fmt: skip
SPOOKY = {"horror", "creepy", "scary", "abandoned", "decay", "blood", "dead", "grave"}


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in STOP}


def pick_background(
    credits: list[dict], visual: str, stock_dir: Path, out: Path, size: tuple[int, int] = SIZE
) -> Path | None:
    """The video's own stock clip that best shows `visual`, as a still frame. A clip's tags say what it
    really shows (the search query only says what we asked for: "coins in a jar" can return olives), so a
    clip counts only when its tags share a word with `visual`; nothing spooky unless asked for.
    None = no clip shows the topic: draw instead."""
    want = _terms(visual)
    best, score = None, 1
    for c in credits:
        tags, query = _terms(c.get("description", "")), _terms(c.get("query", ""))
        if (tags & SPOOKY) - want or not want & tags:
            continue
        s = 2 * len(want & tags) + len(want & tags & query)  # the clip is what it was searched for
        if s > score:
            best, score = c, s
    if not best:
        return None
    clips = sorted(stock_dir.glob(f"{best.get('source', 'pixabay')}_{best.get('id')}_*p.mp4"))
    if not clips:
        return None
    out.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", "1.5", "-i", str(clips[-1]), "-frames:v", "1",
         "-vf", f"scale={size[0]}:{size[1]}:force_original_aspect_ratio=increase,crop={size[0]}:{size[1]}", "-q:v", "3", str(out)],
        capture_output=True, timeout=60, check=False,
    )  # fmt: skip
    return out if done.returncode == 0 and out.exists() else None
