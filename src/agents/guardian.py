"""Agent — Guardian: pauses a channel the moment something looks wrong, and tells you.

With auto-publishing on, a problem must stop that channel before it repeats. A channel is paused
(nothing new is made or published for it until you resume it in the portal, with `twin channel
resume <slug>` or `/resume <slug>` on Telegram) when:
  * YouTube rejected, failed or removed one of its uploads (checked every 6 hours, 1 API unit per 50 videos)
  * Content Verify blocked 3 or more of its items within 24 hours (its topics are drifting somewhere risky)
"""

from datetime import timedelta

from sqlmodel import col, func, select

from src import channels, db
from src.agents.base import Agent, AgentResult
from src.db import VideoStatus

BLOCKS_PER_DAY = 3
YT_CHECK_HOURS = 6
YT_LOOKBACK_DAYS = 30
BAD_UPLOAD = {"rejected", "failed", "deleted"}


class GuardianAgent(Agent):
    name = "guardian"

    def run(self) -> AgentResult:
        notes: list[str] = []
        for ch in channels.active(self.s):
            if reason := self._too_many_blocks(ch.slug):
                notes.append(self._pause(ch, reason))
        if self._youtube_check_due():
            notes += self._check_uploads()
        return AgentResult(
            ok=True,
            summary=f"{len(notes)} channel(s) paused" if notes else "all channels healthy",
            notes=notes,
        )

    def _too_many_blocks(self, slug: str) -> str:
        since = db.utcnow() - timedelta(days=1)
        with db.session(self.s.db_path) as ses:
            n = ses.exec(
                select(func.count(func.distinct(db.VideoEvent.video_id)))
                .join(db.Video, db.Video.id == db.VideoEvent.video_id)
                .where(
                    db.Video.channel == slug,
                    db.VideoEvent.status == VideoStatus.blocked,
                    db.VideoEvent.at >= since,
                )
            ).one()
        return (
            f"{n} items blocked by Content Verify in 24 h — check its niche and topics"
            if n >= BLOCKS_PER_DAY
            else ""
        )

    def _youtube_check_due(self) -> bool:
        with db.session(self.s.db_path) as ses:
            last = db.kv_get(ses, "guardian_yt_check")
            now = db.utcnow()
            if last and (now - db.parse_iso(last)) < timedelta(hours=YT_CHECK_HOURS):
                return False
            db.kv_set(ses, "guardian_yt_check", now.isoformat())
        return True

    def _check_uploads(self) -> list[str]:
        """Rejected / failed / removed uploads in the last 30 days, per channel."""
        since = db.utcnow() - timedelta(days=YT_LOOKBACK_DAYS)
        with db.session(self.s.db_path) as ses:
            rows = ses.exec(
                select(db.Publication, db.Video.channel)
                .join(db.Video, db.Video.id == db.Publication.video_id)
                .where(
                    db.Publication.platform == "youtube",
                    db.Publication.status == "published",
                    col(db.Publication.external_id).is_not(None),
                    db.Publication.published_at >= since,
                )
            ).all()
        by_channel: dict[str, list[db.Publication]] = {}
        for pub, slug in rows:
            by_channel.setdefault(slug, []).append(pub)
        notes = []
        for slug, pubs in by_channel.items():
            try:
                ch = channels.get(self.s, slug)
                yt = self.ctx.youtube_publisher_for(ch).yt
            except Exception:  # channel gone or not signed in: nothing to check with
                continue
            if ch.paused_reason:
                continue
            ids = [p.external_id for p in pubs]
            found: dict[str, dict] = {}
            for i in range(0, len(ids), 50):
                resp = yt.videos().list(part="status", id=",".join(ids[i : i + 50])).execute()
                found |= {it["id"]: it.get("status", {}) for it in resp.get("items", [])}
            with db.session(self.s.db_path) as ses:
                db.quota_spend(ses, -(-len(ids) // 50))
            problems = []
            for p in pubs:
                st = found.get(p.external_id)
                if st is None:
                    problems.append(f"{p.external_id} was removed from YouTube")
                elif st.get("uploadStatus") in BAD_UPLOAD:
                    why = st.get("rejectionReason") or st.get("failureReason") or st["uploadStatus"]
                    problems.append(f"{p.external_id} {st['uploadStatus']} ({why})")
            if problems:
                with db.session(self.s.db_path) as ses:
                    for p in pubs:
                        if p.external_id in " ".join(problems):
                            row = ses.get(db.Publication, p.id)
                            row.status, row.error = "removed", "; ".join(problems)[:500]
                            ses.add(row)
                notes.append(self._pause(ch, "YouTube: " + "; ".join(problems)[:300]))
        return notes

    def _pause(self, ch: db.Channel, reason: str) -> str:
        channels.update(self.s, ch.slug, {"paused_reason": reason})
        return (
            f"⏸ {ch.name} PAUSED: {reason}. Nothing new is made or published for it until you resume "
            f"(portal › Channels, or /resume {ch.slug})"
        )
