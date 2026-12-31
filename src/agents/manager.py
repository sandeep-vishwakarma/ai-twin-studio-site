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

import contextlib
import fcntl
import hashlib
import logging
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, timedelta
from pathlib import Path

from sqlmodel import func, select

from src import channels, db, finetune
from src.agents.analytics import AnalyticsAgent
from src.agents.base import Agent, AgentResult, Context
from src.agents.content_verify import ContentVerifyAgent
from src.agents.finetune_agent import FinetuneAgent
from src.agents.guardian import GuardianAgent
from src.agents.identification import IdentificationAgent
from src.agents.maintenance import MaintenanceAgent
from src.agents.planning import PlanningAgent
from src.agents.post_maker import PostMakerAgent
from src.agents.reels import ReelsAgent
from src.agents.uploader import UploaderAgent, pending_replacements
from src.db import VideoStatus
from src.learning import REJECT_REASONS
from src.services.telegram import TelegramConfigError, buttons

log = logging.getLogger(__name__)

AGENTS: dict[str, type[Agent]] = {
    a.name: a
    for a in (
        IdentificationAgent,
        PlanningAgent,
        PostMakerAgent,
        ContentVerifyAgent,
        UploaderAgent,
        AnalyticsAgent,
        GuardianAgent,
        MaintenanceAgent,
        ReelsAgent,
        FinetuneAgent,  # was missing: every cycle crashed with KeyError: 'finetune'
    )
}


def _flag(s, v: db.Video) -> str:
    """Which channel an item is for, e.g. '📺 Daily News World'."""
    try:
        return f"📺 {channels.of_video(s, v).name}"
    except KeyError:
        return f"📺 {v.channel or v.language}"


def _ist(when) -> str:
    """'14:35 IST' for Telegram messages."""
    from zoneinfo import ZoneInfo

    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%H:%M IST")


def _warn(v: db.Video) -> str:
    warnings = v.artifacts.get("verify_warnings") or []
    return ("\n\n⚠️ Content Verify warnings:\n" + "\n".join(f"• {w}" for w in warnings)) if warnings else ""


BUSY_PAUSE_S = 60  # between back-to-back cycles while videos are in the line (lets an approvals pass in)
BUSY_MAX_CYCLES = 40  # safety cap for one `twin run`; the 30-min launchd timer starts the next batch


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

    def _due(self, agent: str, hours: float) -> bool:
        with db.session(self.s.db_path) as ses:
            last = db.last_successful_run(ses, agent)
        return last is None or db.utcnow() - last.started_at >= timedelta(hours=hours)

    def _room_for_new(self) -> bool:
        """New topics are only hunted while some channel can take new videos (its line isn't full)."""
        from src.agents.planning import room_for_new

        if room_for_new(self.s):
            return True
        self.report.append("⏸ identification: every channel's line is full — finishing those videos first")
        return False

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
        sent = 0
        for v in ready:
            title = (v.script or {}).get("title") or (v.plan or {}).get("working_title", "")
            auto_at = self._auto_publish_at(v)
            try:
                self._send_for_approval(phone, v, title, auto_at)
            except Exception as e:  # network blip / Telegram hiccup: leave it ready, retry next pass
                log.warning("could not send #%s for approval: %s", v.id, e)
                continue
            with db.session(self.s.db_path) as ses:
                extra = {"auto_publish_at": auto_at.isoformat()} if auto_at else {}
                note = f"auto-publishes at {_ist(auto_at)} unless you reject it" if auto_at else ""
                db.set_video_status(ses, v.id, VideoStatus.awaiting_approval, artifacts=extra, note=note)
            sent += 1
        return sent

    def _auto_publish_at(self, v: db.Video):
        """When this item publishes by itself (None = waits for your tap). Community posts always wait:
        YouTube's API can't post them."""
        if v.format == "community":
            return None
        try:
            ch = channels.of_video(self.s, v)
        except KeyError:
            return None
        if ch.publish_mode == "auto":
            return db.utcnow()
        if ch.publish_mode == "veto_window":
            return db.utcnow() + timedelta(minutes=max(0, ch.veto_minutes))
        return None

    def auto_approve_due(self) -> int:
        """Veto window over and you didn't reject → approved, as long as the channel isn't paused
        and its last upload was long enough ago (uploads are spaced out per channel)."""
        now, approved = db.utcnow(), 0
        with db.session(self.s.db_path) as ses:
            waiting = db.videos_with_status(ses, VideoStatus.awaiting_approval)
        for v in waiting:
            at = v.artifacts.get("auto_publish_at")
            if not at or db.parse_iso(at) > now:
                continue
            try:
                ch = channels.of_video(self.s, v)
            except KeyError:
                continue
            if ch.publish_mode == "manual" or ch.paused_reason or not ch.enabled:
                continue  # switched to manual / paused after it was sent: wait for you
            if self._last_upload_age_h(ch.slug) < ch.min_upload_gap_hours:
                continue
            with db.acting_as("autopilot (veto window passed)"), db.session(self.s.db_path) as ses:
                cur = ses.get(db.Video, v.id)
                if cur.status != VideoStatus.awaiting_approval:
                    continue
                db.set_video_status(ses, v.id, VideoStatus.approved, note="no reject within the veto window")
            approved += 1
            self.report.append(f"⏱ #{v.id} ({ch.name}) auto-approved — uploading now")
        return approved

    def _last_upload_age_h(self, slug: str) -> float:
        with db.session(self.s.db_path) as ses:
            last = ses.exec(
                select(func.max(db.Publication.published_at))
                .join(db.Video, db.Video.id == db.Publication.video_id)
                .where(db.Video.channel == slug, db.Publication.platform == "youtube")
            ).one()
            # approved-but-not-yet-uploaded items count as an upload in progress
            pending = ses.exec(
                select(func.count()).where(db.Video.channel == slug, db.Video.status == VideoStatus.approved)
            ).one()
        if pending:
            return 0.0
        if last is None:
            return float("inf")
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return (db.utcnow() - last).total_seconds() / 3600

    def _send_for_approval(self, phone, v: db.Video, title: str, auto_at=None) -> None:
        if v.format == "community":
            post = v.script or {}
            poll = ""
            if post.get("poll_options"):
                poll = f"\n\nPoll: {post['poll_question']}\n" + "\n".join(
                    f"• {o}" for o in post["poll_options"]
                )
            phone.send_text(
                f"📝 {_flag(self.s, v)} Community post #{v.id} — paste it in YouTube Studio › Create › Post\n\n"
                f"{post.get('text', '')}{poll}",
                buttons([("✅ Posted", f"posted:{v.id}"), ("❌ Skip", f"reject:{v.id}")]),
            )
        else:
            phone.send_file(
                "video",
                Path(v.artifacts["final_video"]),
                f"🎬 {_flag(self.s, v)} {v.format} #{v.id}: {title}\n"
                + (
                    f"⏱ Publishes automatically at {_ist(auto_at)} unless you tap Reject."
                    if auto_at
                    else "Approve to publish on YouTube."
                )
                + _warn(v),
                buttons(
                    [
                        ("✅ Publish now" if auto_at else "✅ Approve", f"approve:{v.id}"),
                        ("❌ Reject", f"reject:{v.id}"),
                    ]
                ),
            )
            thumb = Path(v.artifacts.get("thumbnail") or "")
            if thumb.is_file():  # what viewers see before they click (long: thumbnail, Short: cover)
                with contextlib.suppress(Exception):
                    phone.send_file("photo", thumb, f"🖼 Thumbnail #{v.id}")

    def set_reject_reason(self, video_id: int, reason: str) -> str:
        if reason not in REJECT_REASONS:
            return f"unknown reason {reason}"
        with db.session(self.s.db_path) as ses:
            v = ses.get(db.Video, video_id)
            if v is None or v.status != VideoStatus.rejected:
                return f"#{video_id} is not rejected"
            v.reject_reason = reason
            ses.add(v)
            db.log_event(ses, video_id, "rejected", f"reason: {REJECT_REASONS[reason]}")
        return f"thanks — noted “{REJECT_REASONS[reason]}”, the next videos will learn from it"

    def apply_decision(self, action: str, video_id: int, reason: str | None = None) -> str:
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
                if reason in REJECT_REASONS:
                    ses.get(db.Video, video_id).reject_reason = reason
                return f"#{video_id} rejected"
        return f"unknown action {action} for #{video_id}"

    def read_decisions(self) -> int:
        phone = self.phone
        if phone is None:
            return 0
        with db.session(self.s.db_path) as ses:
            offset = int(db.kv_get(ses, "telegram_offset", "0"))
        try:
            taps, offset = phone.taps(offset)
        except Exception as e:  # rate limit ("retry after 5") or network blip: try again next pass
            log.warning("telegram poll skipped: %s", e)
            return 0
        for callback_id, data in taps:
            if data.startswith("cmd:"):  # a typed command like "/pause cyber-kavach"
                with db.acting_as("you (phone)"):
                    reply = self.command(data[4:])
                with contextlib.suppress(Exception):
                    phone.send_text(reply)
                self.report.append(f"📱 {reply.splitlines()[0]}")
                continue
            action, _, rest = data.partition(":")
            raw_id, _, reason = rest.partition(":")
            with db.acting_as("you (phone)"):
                if action == "why" and raw_id.isdigit():
                    reply = self.set_reject_reason(int(raw_id), reason)
                else:
                    reply = self.apply_decision(action, int(raw_id)) if raw_id.isdigit() else "?"
            phone.ack(callback_id, reply)
            self.report.append(f"📱 {reply}")
            if action == "reject" and reply.endswith("rejected"):
                with contextlib.suppress(Exception):  # a missed follow-up must not block the queue
                    phone.send_text(
                        f"Why did you reject #{raw_id}? One tap helps the next videos get better.",
                        buttons(
                            *[
                                [
                                    (label, f"why:{raw_id}:{code}")
                                    for code, label in list(REJECT_REASONS.items())[i : i + 2]
                                ]
                                for i in range(0, len(REJECT_REASONS), 2)
                            ]
                        ),
                    )
        with db.session(self.s.db_path) as ses:
            db.kv_set(ses, "telegram_offset", str(offset))
        return len(taps)

    def command(self, text: str) -> str:
        """Telegram commands: /channels, /pause <channel>, /resume <channel>, /stop (pause all),
        /start (resume all). <channel> is the slug or the name."""
        parts = text.strip().split(maxsplit=1)
        cmd, arg = (parts[0].lower().split("@")[0], parts[1].strip() if len(parts) > 1 else "")
        every = channels.all_channels(self.s)
        if cmd in ("/channels", "/help"):
            rows = [
                f"{c.priority_rank}. {c.name} ({c.slug}) — "
                + (f"⏸ {c.paused_reason}" if c.paused_reason else "▶ on" if c.enabled else "off")
                for c in every
            ]
            return (
                "📺 Channels (priority order)\n"
                + "\n".join(rows)
                + "\n\n/pause <channel> · /resume <channel> · /stop · /start"
            )
        if cmd in ("/stop", "/start"):
            for c in every:
                channels.update(
                    self.s, c.slug, {"paused_reason": "stopped from Telegram" if cmd == "/stop" else ""}
                )
            return (
                "⏸ Every channel paused — nothing new is made or published"
                if cmd == "/stop"
                else "▶ Every channel resumed"
            )
        if cmd in ("/pause", "/resume"):
            key = arg.lower()
            match = next((c for c in every if key in (c.slug.lower(), c.name.lower())), None)
            if match is None:
                return f"No channel “{arg}”. Send /channels for the list."
            reason = "paused from Telegram" if cmd == "/pause" else ""
            channels.update(self.s, match.slug, {"paused_reason": reason})
            return f"⏸ {match.name} paused" if reason else f"▶ {match.name} resumed"
        return "Commands: /channels · /pause <channel> · /resume <channel> · /stop · /start"

    # --- the cycle --------------------------------------------------------------------

    @contextmanager
    def _exclusive(self, wait_s: float = 0, name: str = "manager"):
        """Cross-process locks. "manager": one production cycle at a time (`twin run`, the portal's Run
        button, autopilot). "publish": the quick steps — reading your taps, sending for approval,
        uploading — so they keep running every minute even while a long render holds "manager",
        and can never double-send or double-upload."""
        lock_path = self.s.data_path / f"{name}.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w") as f:
            deadline = time.monotonic() + wait_s
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as e:
                    if time.monotonic() >= deadline:
                        raise CycleBusy(f"another {name} run is already in progress") from e
                    time.sleep(2)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def cycle(self, wait_s: float = 300) -> list[str]:
        """Waits for a quick approvals pass to finish (they take seconds) rather than skipping a cycle."""
        with self._exclusive(wait_s):
            try:
                return self._cycle()
            finally:
                # nothing else needs the AI brain until the next cycle: give its ~8 GB back now
                # instead of after Ollama's idle wait
                self.ctx.llm.unload()

    def _cycle(self) -> list[str]:
        self.report = []
        self.ensure_ollama()
        self.run_agent("guardian")  # pause any channel with a problem before making more for it
        self._try_publish()
        if self.identification_due() and self._room_for_new():
            self.run_agent("identification")
        self.run_agent("reels")  # breakout Shorts per channel; top channels are re-scanned more often
        if self._due("analytics", hours=6):
            self.run_agent("analytics")
        self.run_agent("planning")
        self.run_agent("post_maker")
        self.run_agent("content_verify")  # newly verified videos are voiced on the next cycle
        self._try_publish()
        if self._due("maintenance", hours=24):  # clean-up, database backup, log rotation
            self.run_agent("maintenance")
        if self._due("finetune", hours=72) and finetune.due(self.s):  # self-improvement, at most every 3 days
            self.run_agent("finetune")
        self._send_report()
        self.daily_digest()
        return self.report

    def _send_report(self) -> None:
        """Quiet when every agent just succeeded with nothing to say. Notes and problems are sent —
        but the same report is not repeated every cycle (e.g. "library has only 0/3 ideas")."""
        if not any(not ln.startswith("✅") for ln in self.report) or not (phone := self.phone):
            return
        fingerprint = hashlib.sha256("\n".join(sorted(self.report)).encode()).hexdigest()
        with db.session(self.s.db_path) as ses:
            if db.kv_get(ses, "last_report") == fingerprint:
                return
            db.kv_set(ses, "last_report", fingerprint)
        try:
            phone.send_text("🤖 Manager report\n" + "\n".join(self.report))
        except Exception:
            log.exception("could not send report")

    def ensure_ollama(self) -> None:
        """The agents' brain must be up. If it isn't and we know where Ollama lives, start it."""
        import httpx

        try:
            httpx.get(f"{self.s.ollama_host}/api/version", timeout=3).raise_for_status()
            return
        except httpx.HTTPError:
            pass
        binary = Path(self.s.ollama_bin).expanduser()
        if not binary.exists():
            self.report.append(f"⚠️ Ollama is not running and {binary} was not found — start it manually")
            return
        subprocess.Popen([str(binary), "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)  # fmt: skip
        for _ in range(30):
            time.sleep(1)
            try:
                httpx.get(f"{self.s.ollama_host}/api/version", timeout=2).raise_for_status()
                self.report.append("🔌 started Ollama")
                return
            except httpx.HTTPError:
                continue
        self.report.append("⚠️ tried to start Ollama but it did not come up")

    def daily_digest(self, now=None) -> bool:
        """Once a day after 20:00 (your Mac's time): what happened today, what's waiting, quota used."""

        now = now or db.ist()  # the evening digest goes out after 8 pm IST
        if now.hour < 20 or not (phone := self.phone):
            return False
        with db.session(self.s.db_path) as ses:
            if db.kv_get(ses, "last_digest") == now.date().isoformat():
                return False
            since = db.utcnow() - timedelta(hours=24)
            pubs = ses.exec(db.select(db.Publication).where(db.Publication.published_at >= since)).all()
            counts = db.status_counts(ses)
            quota = db.quota_used(ses)
            uploads = db.quota_used(ses, "upload")
            db.kv_set(ses, "last_digest", now.date().isoformat())
        lines = [f"🌙 Daily digest — {now:%d %b}"]
        lines.append(
            f"Published in the last 24 h: {len(pubs)}" + "".join(f"\n  • {p.url or p.platform}" for p in pubs)
        )
        if waiting := counts.get("awaiting_approval", 0):
            lines.append(f"📱 Waiting for your approval: {waiting}")
        in_progress = sum(counts.get(k, 0) for k in ("planned", "scripted", "verified", "voiced", "rendered"))
        lines.append(f"🏭 In production: {in_progress}")
        if problems := counts.get("failed", 0) + counts.get("blocked", 0):
            lines.append(f"⚠️ Failed or blocked: {problems} — see the portal to retry or review")
        lines.append(
            f"📊 YouTube API used today: {uploads} / {self.s.youtube_daily_uploads} uploads, "
            f"{quota:,} / {self.s.youtube_daily_units:,} units"
        )
        lines.append("Portal: http://127.0.0.1:8100")
        phone.send_text("\n".join(lines))
        return True

    def _try_publish(self) -> None:
        """The cycle's own publish step; if the every-minute pass is mid-upload, that pass carries on
        and production goes ahead (it used to crash the whole cycle with CycleBusy)."""
        try:
            self._publish_steps(wait_s=120)
        except CycleBusy:
            note = "📤 uploads are running in the every-minute pass — production continues"
            if note not in self.report:
                self.report.append(note)

    def _publish_steps(self, wait_s: float = 0) -> None:
        """Your taps → uploads, veto windows that ran out → uploads, and finished items → your phone.
        Runs under the "publish" lock."""
        with self._exclusive(wait_s, name="publish"):
            if (
                self.read_decisions() + self.auto_approve_due()
                or self._has(VideoStatus.approved)
                or pending_replacements(self.s)
            ):
                self.run_agent("uploader")
            if sent := self.request_approvals():
                self.report.append(f"📱 sent {sent} item(s) to your phone for approval")

    def quick(self) -> list[str]:
        """Every minute: act on your phone taps, send anything ready, upload what you approved —
        even while a long production cycle is running. Skips if another quick pass is mid-way."""
        self.report = []
        try:
            self._publish_steps()
        except CycleBusy:
            return []
        if any("published" in ln for ln in self.report):
            self._send_report()
        return self.report

    def _has(self, status: VideoStatus) -> bool:
        with db.session(self.s.db_path) as ses:
            return bool(db.videos_with_status(ses, status))

    def _events_count(self) -> int:
        with db.session(self.s.db_path) as ses:
            return ses.exec(select(func.count()).select_from(db.VideoEvent)).one()

    def run_while_busy(
        self, pause_s: float = BUSY_PAUSE_S, max_cycles: int = BUSY_MAX_CYCLES, sleep=time.sleep
    ):
        """One cycle, then — while videos are still being made — the next one after a short pause instead of
        waiting for the 30-minute timer. Writing, voicing and rendering each take a cycle, so the old fixed
        wait left the Mac idle for ~30 min between the steps of every video. Stops (and the timer takes
        over again) once nothing is in the line, or after two cycles in a row that moved no video (e.g. a
        voice that keeps failing), so a stuck item can't spin the Mac. Yields each cycle's report."""
        from src.agents.planning import in_making

        idle = 0
        for n in range(max_cycles):
            before = self._events_count()
            try:
                report = self.cycle()
            except CycleBusy:
                if n == 0:
                    raise
                return  # someone else (the portal's Run button) is running a cycle: leave it to them
            yield report
            moved = self._events_count() > before
            idle = 0 if moved else idle + 1
            if idle >= 2 or (not moved and not in_making(self.s)):
                return
            if n + 1 < max_cycles:
                log.info("videos still in the line — next cycle in %ds", pause_s)
                sleep(pause_s)

    def run_forever(self, every_minutes: float) -> None:
        while True:
            for line in self.cycle():
                log.info(line)
            time.sleep(every_minutes * 60)
