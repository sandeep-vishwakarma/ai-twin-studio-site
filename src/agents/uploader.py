"""Agent 4 — Uploader: publishes approved videos to YouTube.

Only videos in status `approved` (you tapped Approve) are ever uploaded. Uploads are declared as
altered/synthetic content unless narrated in your own cloned voice (see `is_synthetic`).
Community posts can't be published through the YouTube API — the Manager sends them to
your phone to paste in.
"""

import json
from pathlib import Path

from sqlmodel import select

from src import channels, db, scheduler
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


def build_metadata(video: db.Video, ai_disclosure: bool = False) -> tuple[str, str, list[str]]:
    script = video.script or {}
    tags = [t.lstrip("#").strip() for t in script.get("hashtags", []) if t.strip()]
    title = script.get("title", "").strip()
    parts = [script.get("description", "").strip()]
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
    pass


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
        for v in approved:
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
            yt = self.ctx.youtube_publisher_for(ch)
            final = Path(v.artifacts.get("final_video", ""))
            if not final.is_file():
                with db.session(self.s.db_path) as ses:
                    db.set_video_status(
                        ses, v.id, VideoStatus.failed, error="approved but final video file missing"
                    )
                notes.append(f"#{v.id}: final video missing — not uploaded")
                continue
            need_units = db.COST["thumbnail"] if v.format == "long" else 0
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
            title, description, tags = build_metadata(v, self.s.description_ai_disclosure)
            try:
                yt_id = self._upload(yt, final, title, description, tags, ch, v)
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
            if v.format == "long" and v.artifacts.get("thumbnail"):
                try:
                    with db.session(self.s.db_path) as ses:
                        db.quota_spend(ses, db.COST["thumbnail"])
                    yt.set_thumbnail(yt_id, Path(v.artifacts["thumbnail"]))
                except Exception as e:  # custom thumbnails need a verified channel
                    notes.append(
                        f"#{v.id}: thumbnail not set ({e}) — verify the channel at youtube.com/verify"
                    )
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
                db.set_video_status(ses, v.id, VideoStatus.published, artifacts={"youtube_url": url})
            published += 1
            notes.append(f"published #{v.id}: {title} → {url}")
        return AgentResult(summary=f"{published} uploaded", produced=published, notes=notes)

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
            if any(k in reason for k in ("quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded")):
                raise QuotaExceeded(reason[:160]) from e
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
