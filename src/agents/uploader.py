"""Agent 4 — Uploader: publishes approved videos to YouTube.

Only videos in status `approved` (you tapped Approve) are ever uploaded. Every upload is
declared as altered/synthetic content (see services.youtube.CONTAINS_SYNTHETIC_MEDIA).
Community posts can't be published through the YouTube API — the Manager sends them to
your phone to paste in.
"""

from pathlib import Path

from src import db
from src.agents.base import Agent, AgentResult
from src.db import VideoStatus

AI_DISCLOSURE = "This video is presented by an AI digital twin of the creator (cloned voice and face)."


def _timestamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def build_metadata(video: db.Video) -> tuple[str, str, list[str]]:
    script = video.script or {}
    tags = [t.lstrip("#").strip() for t in script.get("hashtags", []) if t.strip()]
    title = script.get("title", "").strip()
    parts = [script.get("description", "").strip()]
    if video.format == "short":
        title = f"{title} #Shorts" if "#shorts" not in title.lower() else title
    chapters = video.artifacts.get("chapters") or []
    if len(chapters) >= 3:  # YouTube needs 3+ chapters, starting at 0:00
        parts.append("\n".join(f"{_timestamp(t)} {name}" for t, name in chapters))
    parts.append(AI_DISCLOSURE)
    if tags:
        parts.append(" ".join(f"#{t.replace(' ', '')}" for t in tags[:5]))
    return title, "\n\n".join(p for p in parts if p), tags


class UploaderAgent(Agent):
    name = "uploader"

    def run(self) -> AgentResult:
        with db.session(self.s.db_path) as ses:
            approved = [
                v for v in db.videos_with_status(ses, VideoStatus.approved) if v.format != "community"
            ]
        if not approved:
            return AgentResult(summary="nothing approved to upload")
        yt = self.ctx.youtube_publisher
        published, notes = 0, []
        for v in approved:
            final = Path(v.artifacts.get("final_video", ""))
            if not final.is_file():
                with db.session(self.s.db_path) as ses:
                    db.set_video_status(
                        ses, v.id, VideoStatus.failed, error="approved but final video file missing"
                    )
                notes.append(f"#{v.id}: final video missing — not uploaded")
                continue
            title, description, tags = build_metadata(v)
            yt_id = yt.upload(
                final, title=title, description=description, tags=tags, category_id=self.s.youtube_category_id
            )
            url = f"https://youtu.be/{yt_id}"
            if v.format == "long" and v.artifacts.get("thumbnail"):
                try:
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
