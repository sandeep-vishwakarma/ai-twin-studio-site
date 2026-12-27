"""Agent — Analytics: how your uploaded videos are doing (views, likes, comments).

Uses each channel's own sign-in, so it also sees Private / Unlisted uploads. Costs 1 API unit per
50 videos. The learning loop (src/learning.py) turns these numbers into better topics and scripts.
"""

from collections import defaultdict

from sqlmodel import select

from src import channels, db
from src.agents.base import Agent, AgentResult


class AnalyticsAgent(Agent):
    name = "analytics"

    def run(self) -> AgentResult:
        with db.session(self.s.db_path) as ses:
            pubs = ses.exec(
                select(db.Publication).where(
                    db.Publication.platform == "youtube", db.Publication.status == "published"
                )
            ).all()
            channel_of = {v.id: v.channel for v in ses.exec(select(db.Video))}
        if not pubs:
            return AgentResult(summary="nothing published yet")

        by_channel: dict[str, list[db.Publication]] = defaultdict(list)
        for p in pubs:
            by_channel[channel_of.get(p.video_id) or "main-en"].append(p)

        updated, notes = 0, []
        for code, items in by_channel.items():
            try:
                yt = self.ctx.youtube_publisher_for(channels.get(self.s, code)).yt
            except Exception as e:  # not signed in for this channel
                notes.append(f"[{code}] can't read stats: {e}")
                continue
            stats: dict[str, dict] = {}
            for i in range(0, len(items), 50):
                ids = ",".join(p.external_id for p in items[i : i + 50] if p.external_id)
                resp = yt.videos().list(part="statistics", id=ids).execute()
                stats |= {it["id"]: it.get("statistics", {}) for it in resp.get("items", [])}
            with db.session(self.s.db_path) as ses:
                db.quota_spend(ses, -(-len(items) // 50))
                for p in items:
                    st = stats.get(p.external_id)
                    if st is None:
                        continue
                    row = ses.get(db.Publication, p.id)
                    row.views = int(st.get("viewCount", 0))
                    row.likes = int(st.get("likeCount", 0))
                    row.comments = int(st.get("commentCount", 0))
                    row.stats_at = db.utcnow()
                    ses.add(row)
                    updated += 1
        total_views = sum(int(s.get("viewCount", 0)) for s in stats.values()) if updated else 0
        return AgentResult(
            ok=not notes or updated > 0,
            summary=f"stats refreshed for {updated} video(s) — {total_views:,} views on the latest channel read",
            produced=updated,
            notes=notes,
        )
