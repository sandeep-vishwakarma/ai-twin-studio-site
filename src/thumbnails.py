"""Makes a video's thumbnail: AI brief (checked by code) → your HD face for the channel and mood → a frame
from the video's own stock footage that shows the topic → the desk's HTML template in Chrome → quality gate.
Anything that fails falls back step by step, finally to the old text-on-frame thumbnail, so a video never
waits on its thumbnail."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlmodel import select

from src import channels, db
from src.agents.thumbnail import render_thumbnail
from src.config import Settings
from src.desks import desk_for
from src.llm import LLMError
from src.planner.schema import ThumbBrief
from src.render.thumbs import (
    DESK_TEMPLATE,
    SIZE,
    V_SIZE,
    Result,
    ThumbError,
    ThumbSpec,
    pick_background,
    render,
)
from src.render.thumbs import faces as face_mod
from src.thumbbrief import check_brief, fallback_brief, write_brief

log = logging.getLogger(__name__)


def faces_dir(s: Settings) -> Path:
    return s.twin_path / "thumb_faces"


def sheets_dir(s: Settings) -> Path:
    return s.twin_path / "presenter" / "thumbnail_sheet"


def ensure_faces(s: Settings) -> Path | None:
    """Splits your expression sheets into faces the first time (and again when a sheet changes)."""
    out, src = faces_dir(s), sheets_dir(s)
    sheets = list(src.glob("*.png")) if src.is_dir() else []
    index = out / "faces.json"
    if not sheets:
        return out if index.exists() else None
    if not index.exists() or max(p.stat().st_mtime for p in sheets) > index.stat().st_mtime:
        try:
            face_mod.split_sheets(src, out)
        except Exception as e:  # no swiftc / Vision: thumbnails are made without a face
            log.warning("could not prepare thumbnail faces: %s", e)
            return out if index.exists() else None
    return out


def brief_for(s: Settings, llm, ch, title: str, script: str, stored: dict | None) -> ThumbBrief:
    if stored:
        try:
            return ThumbBrief.model_validate(stored)
        except ValueError:
            pass
    if llm is None:
        return fallback_brief(title)
    return write_brief(llm, ch.name, ch.niche, ch.language, title, script)


def make(
    s: Settings,
    llm,
    video_id: int,
    slug: str,
    title: str,
    script: str,
    credits: list[dict],
    folder: Path,
    old_text: str = "",
    old_frame: Path | None = None,
    old_font: str | None = None,
    stored_brief: dict | None = None,
    vertical: bool = False,
) -> tuple[Path | None, dict]:
    """Returns (thumbnail.jpg, info for the video's artifacts: brief, template, face, problems).
    `vertical`: a 1080×1920 Shorts cover; it has no plain fallback (None = YouTube picks a frame)."""
    out = folder / "thumbnail.jpg"
    ch = channels.get(s, slug)
    info: dict = {}
    try:
        brief = brief_for(s, llm, ch, title, script, stored_brief)
        if check_brief(brief, ch.language, title, script):
            brief = fallback_brief(title)
        info["thumb_brief"] = brief.model_dump()
        desk = desk_for(ch)
        fdir = ensure_faces(s)
        face = face_mod.pick(fdir, slug, brief.pose, video_id) if fdir else None
        logo = Path(ch.logo_path) if ch.logo_path else s.data_path / "channels" / slug / "logo.png"
        size = V_SIZE if vertical else SIZE
        bg = pick_background(credits, brief.visual, s.data_path / "stock", folder / "thumb_bg.jpg", size)
        spec = ThumbSpec(
            hook=brief.hook, kicker=brief.kicker, number=brief.number, language=ch.language,
            template=DESK_TEMPLATE.get(desk.key if desk else "", "bold"), accent=ch.accent_color,
            bg_colors=desk.bg if desk else ("#0b1020", "#1b2540"), background=bg, face=face,
            logo=logo if logo.exists() else None, channel_name=ch.name, vertical=vertical,
        )  # fmt: skip
        result: Result = render(spec, out)
        if not result.ok and bg is not None:  # a busy photo can make the hook unreadable: try the drawn one
            spec.background = None
            result = render(spec, out)
        info.update(
            thumb_template=spec.template, thumb_face=face.name if face else "", thumb_problems=result.problems
        )
        if result.ok:
            return out, info
        log.warning("#%s thumbnail failed its checks (%s) — using the plain one", video_id, result.problems)
    except (ThumbError, OSError, ValueError) as e:
        log.warning("#%s thumbnail could not be drawn (%s) — using the plain one", video_id, e)
        info["thumb_problems"] = [str(e)]
    if vertical:
        return None, info
    # the old renderer has no Hindi font: it gets the planner's Latin thumbnail text
    return render_thumbnail(old_text or title, out, old_frame, old_font), info


# Channels whose custom thumbnails YouTube refuses (403: the channel is not phone-verified). Tried again once
# a day, so verifying a channel at youtube.com/verify is picked up without any change here.
BLOCK_RETRY_H = 24


def _blocks_file(s: Settings) -> Path:
    return s.data_path / "thumbnail_blocked.json"


def _blocks(s: Settings) -> dict:
    try:
        return json.loads(_blocks_file(s).read_text())
    except (OSError, ValueError):
        return {}


def thumbnail_blocked(s: Settings, slug: str, now: datetime | None = None) -> bool:
    """True while the channel refused a thumbnail less than a day ago (don't spend 50 units on it)."""
    at = _blocks(s).get(slug)
    if not at:
        return False
    return (now or datetime.now(UTC)) - datetime.fromisoformat(at) < timedelta(hours=BLOCK_RETRY_H)


def mark_thumbnail(s: Settings, slug: str, ok: bool, now: datetime | None = None) -> bool:
    """Records the channel's latest answer. Returns True the first time a channel is found blocked (tell
    the user once, not on every video)."""
    blocks = _blocks(s)
    first = not ok and slug not in blocks
    if ok:
        blocks.pop(slug, None)
    else:
        blocks[slug] = (now or datetime.now(UTC)).isoformat()
    _blocks_file(s).parent.mkdir(parents=True, exist_ok=True)
    _blocks_file(s).write_text(json.dumps(blocks, indent=1))
    return first


def _save_artifacts(s: Settings, video_id: int, extra: dict) -> None:
    with db.session(s.db_path) as ses:
        v = ses.get(db.Video, video_id)
        v.artifacts = {**v.artifacts, **extra}
        ses.add(v)


class _NoMac:
    """Backfill uses the cloud writers only: the Mac's memory belongs to production."""

    def structured(self, *a, **k):
        raise LLMError("backfill does not use the Mac writer")

    def unload(self):
        pass


def channel_verified(s: Settings, yt, slug: str) -> bool:
    """Asks YouTube (1 unit) whether the channel is phone-verified (longUploadsStatus "allowed" = custom
    thumbnails allowed). A no is remembered for a day like a refused thumbnail."""
    if thumbnail_blocked(s, slug):
        return False
    try:
        with db.session(s.db_path) as ses:
            db.quota_spend(ses, 1)
        items = yt.yt.channels().list(part="status", mine=True).execute().get("items") or [{}]
        ok = items[0].get("status", {}).get("longUploadsStatus") == "allowed"
    except Exception as e:
        log.warning("could not ask YouTube whether %s is verified: %s", slug, e)
        return False
    mark_thumbnail(s, slug, ok=ok)
    return ok


def backfill(
    ctx,
    redraw: bool = True,
    upload: bool = True,
    limit: int = 20,
    channel: str | None = None,
    reserve_units: int = 200,
    llm=None,
) -> list[str]:
    """Videos already on YouTube (long: thumbnail, Short: cover) on channels that accept custom thumbnails:
    draw the new design for those made before it existed and set it (50 units each, keeping
    `reserve_units` of today's quota). The hook comes from the cloud writers; when they are out for the day
    the video waits for the next run."""
    s, lines = ctx.settings, []
    if llm is None:
        from src.ai_writer import ChainLLM

        llm = ChainLLM(s, _NoMac())
    q = (
        select(db.Video, db.Publication)
        .join(db.Publication, db.Publication.video_id == db.Video.id)
        .where(
            db.Video.format.in_(["long", "short"]),
            db.Publication.platform == "youtube",
            db.Publication.external_id != "",
        )
        .order_by(db.Video.id.desc())
    )
    if channel:
        q = q.where(db.Video.channel == channel)
    with db.session(s.db_path) as ses:
        rows = [(v, pub) for v, pub in ses.exec(q).all() if not v.artifacts.get("thumbnail_set")]
    verified: dict[str, bool] = {}
    done = 0
    for v, pub in rows:
        if done >= limit:
            break
        ch = channels.get(s, v.channel)
        yt = ctx.youtube_publisher_for(ch)
        if v.channel not in verified:
            verified[v.channel] = channel_verified(s, yt, v.channel)
            if not verified[v.channel] and channel:
                lines.append(f"{ch.name} is not verified yet (youtube.com/verify) — nothing to set")
        if not verified[v.channel]:
            continue
        folder = s.data_path / "videos" / f"{v.id:05d}"
        thumb, art = Path(v.artifacts.get("thumbnail") or ""), dict(v.artifacts)
        if redraw and "thumb_brief" not in art:
            try:
                timeline = json.loads((folder / "timeline.json").read_text())
                credits_file = folder / "stock_credits.json"
                credits = json.loads(credits_file.read_text()) if credits_file.exists() else []
            except (OSError, ValueError) as e:
                lines.append(f"#{v.id}: skipped ({e})")
                continue
            spoken = "\n".join(seg.get("narration", "") for seg in timeline.get("segments", []))
            plan = v.plan or {}
            title = plan.get("working_title", "")
            brief = write_brief(llm, ch.name, ch.niche, ch.language, title, spoken, fallback=False)
            if brief is None:
                lines.append("⏳ the cloud writers are out for today — the rest waits for the next run")
                break
            made, info = make(s, None, v.id, v.channel, title, spoken, credits, folder,
                              old_text=plan.get("thumbnail_text", ""), stored_brief=brief.model_dump(),
                              vertical=v.format == "short")  # fmt: skip
            if made is None:
                lines.append(f"#{v.id}: cover failed its checks ({info.get('thumb_problems')})")
                continue
            thumb = made
            art.update(info, thumbnail=str(thumb), thumbnail_set=False)
            _save_artifacts(s, v.id, art)
            lines.append(
                f"#{v.id}: new {'cover' if v.format == 'short' else 'thumbnail'} drawn ({brief.hook})"
            )
        if not upload or not thumb.is_file():
            continue
        with db.session(s.db_path) as ses:
            if db.quota_left(ses, s, "units") < db.COST["thumbnail"] + reserve_units:
                lines.append("⏳ YouTube quota for today is used — the rest after 13:30 IST")
                break
            db.quota_spend(ses, db.COST["thumbnail"])
        try:
            yt.set_thumbnail(pub.external_id, thumb)
        except Exception as e:
            if "403" in str(e):
                mark_thumbnail(s, v.channel, ok=False)
                verified[v.channel] = False
                lines.append(f"#{v.id}: {ch.name} refused the thumbnail (not verified?)")
            else:
                lines.append(f"#{v.id}: not set ({e})")
            continue
        done += 1
        _save_artifacts(s, v.id, {"thumbnail_set": True})
        lines.append(f"#{v.id}: thumbnail set on YouTube ({ch.name}) {pub.url or ''}")
    return lines
