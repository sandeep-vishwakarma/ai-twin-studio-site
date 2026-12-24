"""Agent 5 — Manager: runs the continuous flow and coordinates the other agents.

One cycle:
  1. read your approval taps from Telegram (approve / reject / posted)
  2. Identification — only when the last successful scan is older than TREND_INTERVAL_HOURS
  3. Planning → 4. Post Maker → 5. Content Verify (blocks unsafe / illegal content)
  6. send finished, verified items to your phone for approval
  7. Uploader
  8. send you a short report of what happened and anything that needs you
Each agent runs isolated: a failure is logged (AgentRun), reported, and the cycle continues.
"""

import fcntl
import logging
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from src import db
from src.agents.base import Agent, AgentResult, Context
from src.agents.content_verify import ContentVerifyAgent
from src.agents.identification import IdentificationAgent
from src.agents.planning import PlanningAgent
from src.agents.post_maker import PostMakerAgent
from src.agents.uploader import UploaderAgent
from src.db import VideoStatus
from src.services.telegram import TelegramConfigError, buttons

log = logging.getLogger(__name__)

AGENTS: dict[str, type[Agent]] = {
    a.name: a for a in (IdentificationAgent, PlanningAgent, PostMakerAgent, ContentVerifyAgent, UploaderAgent)
}


def _warn(v: db.Video) -> str:
    warnings = v.artifacts.get("verify_warnings") or []
    return ("\n\n⚠️ Content Verify warnings:\n" + "\n".join(f"• {w}" for w in warnings)) if warnings else ""


class CycleBusy(RuntimeError):
    pass


class Manager:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.s = ctx.settings
        self.report: list[str] = []

    # --- running agents -------------------------------------------------------------

    def run_agent(self, name: str) -> AgentResult:
        with db.session(self.s.db_path) as ses:
            run = db.AgentRun(agent=name)
            ses.add(run)
            ses.flush()
            run_id = run.id
        try:
            with db.acting_as(name):
                result = AGENTS[name](self.ctx).run()
        except Exception as e:
            log.exception("agent %s crashed", name)
            result = AgentResult(ok=False, summary=f"crashed: {type(e).__name__}: {e}")
        with db.session(self.s.db_path) as ses:
            run = ses.get(db.AgentRun, run_id)
            run.finished_at, run.ok, run.summary = db.utcnow(), result.ok, result.summary
            run.error = None if result.ok else result.summary
            ses.add(run)
        mark = "✅" if result.ok else "⚠️"
        self.report.append(f"{mark} {name}: {result.summary}")
        self.report += [f"   ↳ {n}" for n in result.notes]
        return result

    def identification_due(self) -> bool:
        with db.session(self.s.db_path) as ses:
            last = db.last_successful_run(ses, IdentificationAgent.name)
        return last is None or db.utcnow() - last.started_at >= timedelta(hours=self.s.trend_interval_hours)

    # --- approval on your phone -------------------------------------------------------

    @property
    def phone(self):
        try:
            return self.ctx.notifier
        except TelegramConfigError:
            return None

    def request_approvals(self) -> int:
        phone = self.phone
        with db.session(self.s.db_path) as ses:
            ready = db.videos_with_status(ses, VideoStatus.rendered) + [
                v for v in db.videos_with_status(ses, VideoStatus.verified) if v.format == "community"
            ]
        if not ready:
            return 0
        if phone is None:
            self.report.append(f"📱 {len(ready)} item(s) ready — set up Telegram, or use `twin approve <id>`")
            return 0
        for v in ready:
            title = (v.script or {}).get("title") or (v.plan or {}).get("working_title", "")
            if v.format == "community":
                post = v.script or {}
                poll = ""
                if post.get("poll_options"):
                    poll = f"\n\nPoll: {post['poll_question']}\n" + "\n".join(
                        f"• {o}" for o in post["poll_options"]
                    )
                phone.send_text(
                    f"📝 Community post #{v.id} — paste it in YouTube Studio › Create › Post\n\n{post.get('text', '')}{poll}",
                    buttons([("✅ Posted", f"posted:{v.id}"), ("❌ Skip", f"reject:{v.id}")]),
                )
            else:
                phone.send_file(
                    "video",
                    Path(v.artifacts["final_video"]),
                    f"🎬 {v.format} #{v.id}: {title}\nApprove to publish on YouTube." + _warn(v),
                    buttons([("✅ Approve", f"approve:{v.id}"), ("❌ Reject", f"reject:{v.id}")]),
                )
            with db.session(self.s.db_path) as ses:
                db.set_video_status(ses, v.id, VideoStatus.awaiting_approval)
        return len(ready)

    def apply_decision(self, action: str, video_id: int) -> str:
        with db.session(self.s.db_path) as ses:
            v = ses.get(db.Video, video_id)
            if v is None or v.status != VideoStatus.awaiting_approval:
                return f"#{video_id} is not waiting for approval"
            if action == "approve" and v.format != "community":
                db.set_video_status(ses, video_id, VideoStatus.approved)
                return f"#{video_id} approved — uploading next cycle"
            if action == "posted" and v.format == "community":
                ses.add(
                    db.Publication(
                        video_id=video_id,
                        platform="youtube_community",
                        status="published",
                        published_at=db.utcnow(),
                    )
                )
                db.set_video_status(ses, video_id, VideoStatus.published)
                return f"#{video_id} marked as posted"
            if action == "reject":
                db.set_video_status(ses, video_id, VideoStatus.rejected)
                return f"#{video_id} rejected"
        return f"unknown action {action} for #{video_id}"

    def read_decisions(self) -> int:
        phone = self.phone
        if phone is None:
            return 0
        with db.session(self.s.db_path) as ses:
            offset = int(db.kv_get(ses, "telegram_offset", "0"))
        taps, offset = phone.taps(offset)
        for callback_id, data in taps:
            action, _, raw_id = data.partition(":")
            with db.acting_as("you (phone)"):
                reply = self.apply_decision(action, int(raw_id)) if raw_id.isdigit() else "?"
            phone.ack(callback_id, reply)
            self.report.append(f"📱 {reply}")
        with db.session(self.s.db_path) as ses:
            db.kv_set(ses, "telegram_offset", str(offset))
        return len(taps)

    # --- the cycle --------------------------------------------------------------------

    @contextmanager
    def _exclusive(self):
        """One cycle at a time across processes (`twin run --loop`, the portal's Run button, cron)."""
        lock_path = self.s.data_path / "manager.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise CycleBusy("another Manager cycle is already running") from e
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def cycle(self) -> list[str]:
        with self._exclusive():
            return self._cycle()

    def _cycle(self) -> list[str]:
        self.report = []
        self.read_decisions()
        if self.identification_due():
            self.run_agent("identification")
        self.run_agent("planning")
        self.run_agent("post_maker")
        self.run_agent("content_verify")  # newly verified videos are voiced on the next cycle
        if sent := self.request_approvals():
            self.report.append(f"📱 sent {sent} item(s) to your phone for approval")
        self.run_agent("uploader")
        self._send_report()
        return self.report

    def _send_report(self) -> None:
        # Quiet when every agent just succeeded with nothing to say; notes and problems are sent.
        if any(not ln.startswith("✅") for ln in self.report) and (phone := self.phone):
            try:
                phone.send_text("🤖 Manager report\n" + "\n".join(self.report))
            except Exception:
                log.exception("could not send report")

    def run_forever(self, every_minutes: float) -> None:
        while True:
            for line in self.cycle():
                log.info(line)
            time.sleep(every_minutes * 60)
