"""1280x720 YouTube thumbnail: background image (FLUX keyframe once Phase 3 lands, else a
gradient) with big outlined title text."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SIZE = (1280, 720)
FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]


def _font(size: int, preferred: str | None = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in ([preferred] if preferred else []) + FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _gradient() -> Image.Image:
    w, h = SIZE
    top, bottom = (16, 24, 64), (124, 58, 237)
    img = Image.new("RGB", SIZE)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / (h - 1)
        draw.line(
            [(0, y), (w, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        )
    return img


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        trial = f"{lines[-1]} {word}" if lines else word
        if lines and draw.textlength(trial, font=font) <= max_w:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def render_thumbnail(
    text: str, out: Path, background: Path | None = None, font_path: str | None = None
) -> Path:
    if background and background.exists():
        img = Image.open(background).convert("RGB")
        img = img.resize((SIZE[0], round(img.height * SIZE[0] / img.width)))
        top = max(0, (img.height - SIZE[1]) // 2)
        img = img.crop((0, top, SIZE[0], top + SIZE[1])).filter(ImageFilter.GaussianBlur(1))
    else:
        img = _gradient()
    draw = ImageDraw.Draw(img)
    text = text.upper().strip()
    size = 150
    while size > 60:  # shrink until it fits in at most 3 lines
        font = _font(size, font_path)
        lines = _wrap(draw, text, font, SIZE[0] - 120)
        if len(lines) <= 3 and all(draw.textlength(ln, font=font) <= SIZE[0] - 120 for ln in lines):
            break
        size -= 10
    line_h = size * 1.1
    y = SIZE[1] - 60 - line_h * len(lines)
    for ln in lines:
        draw.text(
            (60, y), ln, font=font, fill=(255, 225, 0), stroke_width=max(6, size // 14), stroke_fill=(0, 0, 0)
        )
        y += line_h
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "JPEG", quality=90)
    return out
