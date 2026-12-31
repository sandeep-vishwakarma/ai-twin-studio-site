"""Agent 4 — Uploader: publishes approved videos to YouTube.

Only videos in status `approved` (you tapped Approve) are ever uploaded. Uploads are declared as
altered/synthetic content unless narrated in your own cloned voice (see `is_synthetic`).
Community posts can't be published through the YouTube API — the Manager sends them to
your phone to paste in.
"""

import json
from datetime import timedelta
from pathlib import Path

from sqlmodel import func, select

from src import channels, db, scheduler, thumbnails
from src.agents.base import Agent, AgentResult
from src.db import VideoStatus
from src.languages import LANGS, lang

AI_DISCLOSURE = LANGS["en"].disclosure  # each language lane has its own wording (src/languages.py)


def _timestamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def is_synthetic(video) -> bool:
    """Declare altered/synthetic media unless the narration is your own cloned voice over stock footage
    (YouTube: cloning your own voice for voice-overs is a minor edit). AI voices and the twin face stay
    declared; unknown (older videos) stays declared too. A presenter made by AI from your photos is a
    realistic synthetic person, so it is declared too."""
    return video.artifacts.get("voice_source") != "own" or video.artifacts.get("presenter") == "ai"


def _sources(video: db.Video) -> list[str]:
    """The research sites behind the video's facts (src/research), for the description."""
    path = Path(video.artifacts.get("research") or "")
    if not path.name or not path.is_file():
        return []
    try:
        from src import research

        script = video.script or {}
        segs = script.get("segments") or [
            x for c in script.get("chapters", []) for x in c.get("segments", [])
        ]
        said = " ".join(x.get("narration", "") for x in segs)
        return research.credits(json.loads(path.read_text()), said)
    except (ValueError, OSError, KeyError, TypeError):
        return []


def build_metadata(
    video: db.Video, ai_disclosure: bool = False, links: list[str] | None = None
) -> tuple[str, str, list[str]]:
    script = video.script or {}
    tags = [t.lstrip("#").strip() for t in script.get("hashtags", []) if t.strip()]
    title = script.get("title", "").strip()
    parts = [script.get("description", "").strip()]
    if links:  # full video / subscribe / series: right under the first lines, where viewers look
        parts.append("\n".join(links))
    if video.format == "short":
        title = f"{title} #Shorts" if "#shorts" not in title.lower() else title
    chapters = video.artifacts.get("chapters") or []
    if len(chapters) >= 3:  # YouTube needs 3+ chapters, starting at 0:00
        parts.append("\n".join(f"{_timestamp(t)} {name}" for t, name in chapters))
    if sources := _sources(video):
        parts.append("Sources:\n" + "\n".join(f"• {line}" for line in sources))
    if ai_disclosure:
        parts.append(lang(video.language).disclosure)
    if tags:
        parts.append(" ".join(f"#{t.replace(' ', '')}" for t in tags[:5]))
    return title, "\n\n".join(p for p in parts if p), tags


# --- growth: spacing, links, series playlist, the channel's own comment ----------------------------

GROWTH_TEXT = {
    "hi": {
        "full": "▶ पूरा वीडियो देखें: {url}",
        "subscribe": "🔔 ऐसे और वीडियो के लिए सब्सक्राइब करें: {url}",
        "series": "📺 {series} — भाग {n}",
        "ask": "आपको यह वीडियो कैसा लगा? अगला वीडियो किस पर चाहिए — कमेंट में बताइए 👇",
        "follow": "🔔 {name} पर रोज़ नए वीडियो आते हैं — चैनल सब्सक्राइब करें: {url}",
    },
    "en": {
        "full": "▶ Watch the full video: {url}",
        "subscribe": "🔔 Subscribe for more: {url}",
        "series": "📺 {series} — part {n}",
        "ask": "What did you think? What should the next video be about — tell us in the comments 👇",
        "follow": "🔔 New videos on {name} every day — subscribe: {url}",
    },
}


def _growth_text(language: str) -> dict:
    return GROWTH_TEXT.get(language, GROWTH_TEXT["en"])


def last_upload_age_h(s, slug: str, now=None) -> float:
    """Hours since this channel's last YouTube upload (inf = never)."""
    with db.session(s.db_path) as ses:
        last = ses.exec(
            select(func.max(db.Publication.published_at))
            .join(db.Video, db.Video.id == db.Publication.video_id)
            .where(db.Video.channel == slug, db.Publication.platform == "youtube")
        ).one()
    if last is None:
        return float("inf")
    return ((now or db.utcnow()) - last).total_seconds() / 3600


def in_upload_hours(s, now=None) -> bool:
    """Uploads go out only while viewers are awake (settings.upload_hours_ist, e.g. "7-23")."""
    from zoneinfo import ZoneInfo

    try:
        start, end = (int(x) for x in s.upload_hours_ist.split("-"))
    except ValueError:
        return True
    when = now or db.utcnow()
    if when.tzinfo is None:
        when = when.replace(tzinfo=ZoneInfo("UTC"))
    hour = when.astimezone(ZoneInfo("Asia/Kolkata")).hour
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def subscribe_url(s, slug: str) -> str:
    """youtube.com/channel/…?sub_confirmation=1 — opens the subscribe prompt directly."""
    with db.session(s.db_path) as ses:
        raw = db.kv_get(ses, f"yt_subs:{slug}", "") or ""
    try:
        cid = json.loads(raw).get("id", "") if raw else ""
    except ValueError:
        cid = ""
    return f"https://www.youtube.com/channel/{cid}?sub_confirmation=1" if cid else ""


def latest_long_url(s, slug: str) -> str:
    """The channel's newest full-length video on YouTube ("" if none yet)."""
    with db.session(s.db_path) as ses:
        row = ses.exec(
            select(db.Publication.url)
            .join(db.Video, db.Video.id == db.Publication.video_id)
            .where(
                db.Video.channel == slug,
                db.Video.format == "long",
                db.Publication.platform == "youtube",
                db.Publication.status == "published",
            )
            .order_by(db.Publication.published_at.desc())
        ).first()
    return row or ""


def series_episode(s, slug: str) -> int:
    """The next part number of the channel's series = its uploads so far + 1."""
    with db.session(s.db_path) as ses:
        n = ses.exec(
            select(func.count())
            .select_from(db.Publication)
            .join(db.Video, db.Video.id == db.Publication.video_id)
            .where(
                db.Video.channel == slug,
                db.Publication.platform == "youtube",
                db.Publication.status == "published",
            )
        ).one()
    return n + 1


def growth_links(s, ch, video) -> list[str]:
    t = _growth_text(video.language)
    links = []
    if video.format == "short" and (full := latest_long_url(s, ch.slug)):
        links.append(t["full"].format(url=full))
    if sub := subscribe_url(s, ch.slug):
        links.append(t["subscribe"].format(url=sub))
    if ch.series_name:
        links.append(t["series"].format(series=ch.series_name, n=series_episode(s, ch.slug)))
    return links


def growth_comment(s, ch, video) -> str:
    t = _growth_text(video.language)
    lines = [t["ask"]]
    if video.format == "short" and (full := latest_long_url(s, ch.slug)):
        lines.append(t["full"].format(url=full))
    if sub := subscribe_url(s, ch.slug):
        lines.append(t["follow"].format(name=ch.name, url=sub))
    return "\n\n".join(lines)


REPLACE_KEY = "replace_uploads"  # [{"video_id": 12, "old": "G5A3SFra2p4"}, …]


def queue_replacement(s, video_id: int, old_id: str) -> None:
    """Re-upload a published video's current final file (e.g. after fixing it) and set the old upload to
    private. Runs in the uploader as soon as there is quota, before other uploads."""
    with db.session(s.db_path) as ses:
        items = json.loads(db.kv_get(ses, REPLACE_KEY, "[]") or "[]")
        if not any(i["video_id"] == video_id for i in items):
            items.append({"video_id": video_id, "old": old_id})
        db.kv_set(ses, REPLACE_KEY, json.dumps(items))


def pending_replacements(s) -> list[dict]:
    with db.session(s.db_path) as ses:
        return json.loads(db.kv_get(ses, REPLACE_KEY, "[]") or "[]")


class QuotaExceeded(RuntimeError):
    """The API project's daily quota is used up: nothing uploads until the reset (13:30 IST)."""


class ChannelUploadLimit(QuotaExceeded):
    """YouTube's own per-channel limit on uploads ("The user has exceeded the number of videos they may
    upload"). It is separate from the API quota and only stops that one channel."""


class RateLimited(QuotaExceeded):
    """Too many requests in a short time: try again on the next run; nothing is marked used up."""


def _short(reason: str) -> str:
    """The readable part of a googleapiclient HttpError ("… returned "<message>". Details: …")."""
    if 'returned "' in reason:
        return reason.split('returned "', 1)[1].split('"', 1)[0][:160]
    return reason[:160]


BLOCK_KEY = "upload_block:"  # + channel slug → {"until": iso, "reason": "..."}


def channel_upload_block(s, slug: str, now=None) -> dict | None:
    """The channel's upload pause after YouTube refused it more uploads, while it is still in force."""
    with db.session(s.db_path) as ses:
        raw = db.kv_get(ses, BLOCK_KEY + slug, "")
    if not raw:
        return None
    try:
        block = json.loads(raw)
        until = db.parse_iso(block["until"])
    except (ValueError, KeyError, TypeError):
        return None
    return block if until > (now or db.utcnow()) else None


def block_channel_uploads(s, slug: str, reason: str, now=None) -> dict:
    until = (now or db.utcnow()) + timedelta(hours=s.youtube_upload_limit_retry_hours)
    block = {"until": until.isoformat(), "reason": reason[:160]}
    with db.session(s.db_path) as ses:
        db.kv_set(ses, BLOCK_KEY + slug, json.dumps(block))
    return block


def _local_time(iso: str) -> str:
    return db.parse_iso(iso).astimezone().strftime("%H:%M")


class UploaderAgent(Agent):
    name = "uploader"

    def run(self) -> AgentResult:
        published, notes = self.replace_pending()  # replacements you asked for go first after the reset
        with db.session(self.s.db_path) as ses:
            approved = [
                v for v in db.videos_with_status(ses, VideoStatus.approved) if v.format != "community"
            ]
        # A backlog (made faster than the quota uploads) goes out in your channel priority, oldest first.
        rank = {ch.slug: i for i, ch in enumerate(scheduler.ordered(self.s))}
        approved.sort(key=lambda v: (rank.get(v.channel, len(rank)), v.id))
        if not approved:
            return AgentResult(
                summary=f"{published} replaced" if published else "nothing approved to upload",
                produced=published,
                notes=notes,
            )
        if not in_upload_hours(self.s):
            notes.append(
                f"🌙 {len(approved)} approved video(s) wait for the upload hours ({self.s.upload_hours_ist} IST)"
            )
            return AgentResult(
                summary=f"{published} replaced" if published else "outside upload hours",
                produced=published,
                notes=notes,
            )
        held: dict[str, list[int]] = {}  # channel → videos waiting out YouTube's per-channel upload limit
        spaced: dict[str, list[int]] = {}  # channel → videos waiting for the gap after its last upload
        for v in approved:
            if published >= self.s.uploads_per_run:  # keep each pass short: it holds the publish lock
                notes.append(f"📤 {published} uploaded this pass — the rest continue on the next pass")
                break
            if v.channel in held or channel_upload_block(self.s, v.channel):
                held.setdefault(v.channel, []).append(v.id)
                continue
            with db.session(self.s.db_path) as ses:  # already on YouTube: never upload a second copy
                done = ses.exec(
                    select(db.Publication).where(
                        db.Publication.video_id == v.id,
                        db.Publication.platform == "youtube",
                        db.Publication.status == "published",
                    )
                ).first()
                if done:
                    v_row = ses.get(db.Video, v.id)
                    v_row.status = VideoStatus.published
                    ses.add(v_row)
                    db.log_event(
                        ses,
                        v.id,
                        VideoStatus.published,
                        f"already on YouTube ({done.url}) — not uploaded again",
                    )
                    notes.append(f"#{v.id} is already on YouTube ({done.url}) — not uploaded again")
                    continue
            ch = channels.of_video(self.s, v)
            if ch.paused_reason:  # kill switch: a paused channel publishes nothing until you resume it
                notes.append(f"#{v.id}: {ch.name} is paused ({ch.paused_reason}) — upload waits")
                continue
            if ch.name in spaced or last_upload_age_h(self.s, ch.slug) < ch.min_upload_gap_hours:
                spaced.setdefault(ch.name, []).append(v.id)  # a burst of uploads competes with itself
                continue
            yt = self.ctx.youtube_publisher_for(ch)
            final = Path(v.artifacts.get("final_video", ""))
            if not final.is_file():
                with db.session(self.s.db_path) as ses:
                    db.set_video_status(
                        ses, v.id, VideoStatus.failed, error="approved but final video file missing"
                    )
                notes.append(f"#{v.id}: final video missing — not uploaded")
                continue
            need_units = db.COST["thumbnail"] if v.artifacts.get("thumbnail") else 0
            with db.session(self.s.db_path) as ses:
                uploads_left = db.quota_left(ses, self.s, "upload")
                units_left = db.quota_left(ses, self.s, "units")
            if (
                uploads_left < db.COST["upload"] or units_left < need_units
            ):  # stays approved; first after reset
                notes.append(
                    f"⏳ YouTube API quota for today is used up ({uploads_left} uploads, {units_left:,} units "
                    f"left) — #{v.id} and any other approved videos upload after the daily reset (13:30 IST)"
                )
                break
            title, description, tags = build_metadata(
                v, self.s.description_ai_disclosure, growth_links(self.s, ch, v)
            )
            comment = growth_comment(self.s, ch, v)  # before this upload counts as the newest
            try:
                yt_id = self._upload(yt, final, title, description, tags, ch, v)
            except ChannelUploadLimit as e:  # only this channel waits; the others keep uploading
                block_channel_uploads(self.s, v.channel, str(e))
                held.setdefault(v.channel, []).append(v.id)
                continue
            except RateLimited as e:
                notes.append(f"⏳ YouTube asked us to slow down ({e}) — uploads continue on the next run")
                break
            except QuotaExceeded as e:
                with db.session(
                    self.s.db_path
                ) as ses:  # YouTube says we're out: count today's uploads as full
                    db.quota_spend(ses, db.quota_left(ses, self.s, "upload"), "upload")
                notes.append(f"⏳ YouTube refused more uploads today ({e}) — waiting for the daily reset")
                break
            with db.session(self.s.db_path) as ses:
                db.quota_spend(ses, db.COST["upload"], "upload")
            url = f"https://youtu.be/{yt_id}"
            thumb_set = False
            if v.format in ("long", "short") and v.artifacts.get("thumbnail"):  # Shorts: the cover
                if thumbnails.thumbnail_blocked(self.s, v.channel):
                    pass  # refused today already: the backfill sets it once the channel is verified
                else:
                    try:
                        with db.session(self.s.db_path) as ses:
                            db.quota_spend(ses, db.COST["thumbnail"])
                        yt.set_thumbnail(yt_id, Path(v.artifacts["thumbnail"]))
                        thumb_set = True
                        thumbnails.mark_thumbnail(self.s, v.channel, ok=True)
                    except Exception as e:  # custom thumbnails need a verified channel
                        if "403" in str(e) and thumbnails.mark_thumbnail(self.s, v.channel, ok=False):
                            notes.append(
                                f"🖼 {ch.name}: YouTube refuses custom thumbnails until the channel is "
                                "phone-verified — open youtube.com/verify on that channel (once). Its "
                                "thumbnails are set automatically after that."
                            )
                        elif "403" not in str(e):
                            notes.append(f"#{v.id}: thumbnail not set ({e})")
            with db.session(self.s.db_path) as ses:
                ses.add(
                    db.Publication(
                        video_id=v.id,
                        platform="youtube",
                        external_id=yt_id,
                        url=url,
                        status="published",
                        published_at=db.utcnow(),
                    )
                )
                db.set_video_status(
                    ses,
                    v.id,
                    VideoStatus.published,
                    artifacts={"youtube_url": url, "thumbnail_set": thumb_set},
                )
            published += 1
            notes.append(f"published #{v.id}: {title} → {url}")
            notes += self._engage(yt, ch, v, yt_id, comment)
        for name, ids in spaced.items():
            notes.append(
                f"⏳ {name}: {', '.join(f'#{i}' for i in ids)} wait — uploads on one channel are spaced out"
            )
        for slug, ids in held.items():
            block = channel_upload_block(self.s, slug) or {}
            try:
                name = channels.get(self.s, slug).name
            except KeyError:
                name = slug
            when = (
                f"tries again at {_local_time(block['until'])}" if block.get("until") else "tries again later"
            )
            notes.append(
                f"⏳ {name}: YouTube's upload limit for this channel is reached — "
                f"{', '.join(f'#{i}' for i in ids)} wait and {when}; other channels keep uploading"
            )
        return AgentResult(summary=f"{published} uploaded", produced=published, notes=notes)

    def _engage(self, yt, ch, v, yt_id: str, comment: str) -> list[str]:
        """After an upload: add it to the channel's series playlist and post the channel's own comment.
        Never fails the upload — problems become notes."""
        notes = []
        if ch.series_name:
            try:
                with db.session(self.s.db_path) as ses:
                    units = db.quota_left(ses, self.s, "units")
                playlist = ch.series_playlist_id
                need = db.COST["insert"] * (1 if playlist else 2)
                if units < need:
                    raise RuntimeError("API units for today are used up")
                if not playlist:
                    playlist = yt.create_playlist(
                        ch.series_name, f"{ch.series_name} — {ch.name}", privacy=self.s.youtube_privacy
                    )
                    channels.update(self.s, ch.slug, {"series_playlist_id": playlist})
                    with db.session(self.s.db_path) as ses:
                        db.quota_spend(ses, db.COST["insert"])
                yt.add_to_playlist(playlist, yt_id)
                with db.session(self.s.db_path) as ses:
                    db.quota_spend(ses, db.COST["insert"])
            except Exception as e:
                notes.append(f"#{v.id}: not added to the series playlist ({e})")
        if self.s.engage_comment and comment and not ch.made_for_kids:  # kids' videos have comments off
            try:
                with db.session(self.s.db_path) as ses:
                    if db.quota_left(ses, self.s, "units") < db.COST["insert"]:
                        raise RuntimeError("API units for today are used up")
                yt.comment(yt_id, comment)
                with db.session(self.s.db_path) as ses:
                    db.quota_spend(ses, db.COST["insert"])
            except Exception as e:
                notes.append(f"#{v.id}: channel comment not posted ({e})")
        return notes

    def _upload(self, yt, final, title, description, tags, ch, v) -> str:
        """One upload; YouTube's quota / daily-upload-limit errors become QuotaExceeded."""
        try:
            return yt.upload(
                final,
                title=title,
                description=description,
                tags=tags,
                category_id=ch.youtube_category
                or ("1" if ch.content_type == "story" else self.s.youtube_category_id),
                made_for_kids=ch.made_for_kids,
                privacy=self.s.youtube_privacy,
                language=v.language,
                synthetic=is_synthetic(v),
            )
        except Exception as e:
            reason = str(e)
            if "uploadLimitExceeded" in reason or "exceeded the number of videos" in reason:
                raise ChannelUploadLimit(_short(reason)) from e
            if "rateLimitExceeded" in reason:
                raise RateLimited(_short(reason)) from e
            if "quotaExceeded" in reason or "exceeded your quota" in reason:
                raise QuotaExceeded(_short(reason)) from e
            raise

    def replace_pending(self) -> tuple[int, list[str]]:
        done, notes = 0, []
        for item in pending_replacements(self.s):
            need_units = db.COST["list"] + db.COST["update"]  # read + hide the old copy
            with db.session(self.s.db_path) as ses:
                uploads_left = db.quota_left(ses, self.s, "upload")
                units_left = db.quota_left(ses, self.s, "units")
                v = ses.get(db.Video, item["video_id"])
            if v is None or uploads_left < db.COST["upload"] or units_left < need_units:
                break  # wait for the daily reset
            ch = channels.of_video(self.s, v)
            yt = self.ctx.youtube_publisher_for(ch)
            title, description, tags = build_metadata(v, self.s.description_ai_disclosure)
            try:
                new = self._upload(yt, Path(v.artifacts["final_video"]), title, description, tags, ch, v)
            except QuotaExceeded as e:
                notes.append(f"⏳ replacement of #{v.id} waits for the quota reset ({e})")
                break
            old = item["old"]
            try:
                cur = yt.yt.videos().list(part="status", id=old).execute()["items"][0]["status"]
                keep = {
                    k: cur[k]
                    for k in (
                        "selfDeclaredMadeForKids",
                        "containsSyntheticMedia",
                        "embeddable",
                        "license",
                        "publicStatsViewable",
                    )
                    if k in cur
                }
                yt.yt.videos().update(
                    part="status", body={"id": old, "status": {**keep, "privacyStatus": "private"}}
                ).execute()
                hidden = "set to private"
            except (
                Exception
            ) as e:  # the new copy is up either way; tell you if the old one couldn't be hidden
                hidden = f"could NOT be set to private ({str(e)[:80]}) — do it in YouTube Studio"
            with db.session(self.s.db_path) as ses:
                db.quota_spend(ses, db.COST["upload"], "upload")
                db.quota_spend(ses, db.COST["list"] + db.COST["update"])
                p = ses.exec(
                    select(db.Publication).where(
                        db.Publication.video_id == v.id, db.Publication.platform == "youtube"
                    )
                ).first()
                if p:
                    p.external_id, p.url, p.published_at, p.views = (
                        new,
                        f"https://youtu.be/{new}",
                        db.utcnow(),
                        None,
                    )
                    ses.add(p)
                row = ses.get(db.Video, v.id)
                row.artifacts = {
                    **row.artifacts,
                    "youtube_url": f"https://youtu.be/{new}",
                    "replaced_upload": f"https://youtu.be/{old} ({hidden})",
                }
                ses.add(row)
                db.log_event(
                    ses,
                    v.id,
                    VideoStatus.published,
                    f"replaced on YouTube: https://youtu.be/{new}; old {old} {hidden}",
                )
                rest = [i for i in pending_replacements(self.s) if i["video_id"] != v.id]
                db.kv_set(ses, REPLACE_KEY, json.dumps(rest))
            done += 1
            notes.append(
                f"♻️ #{v.id} replaced on YouTube with the fixed version: https://youtu.be/{new} (old {old} {hidden})"
            )
        return done, notes
