"""Agent — Maintenance (daily): keeps a growing network from filling the Mac or losing its history.

* Clean-up: 3 days after a video is published its working files go (voice sections, render
  shots, raw voice) — 0.5–2 GB per long video. After 30 days the final video goes too (it's on
  YouTube). Scripts, plans, captions, thumbnails and reports are always kept.
* Backup: the database is copied to data/backups/ every day (SQLite online backup); 14 are kept.
* Logs: a log over 20 MB is rotated (3 old copies kept).
* Disk: you're told when less than 20 GB is free.
* YouTube API data policy: metadata of OTHER creators' videos (trends, breakout reels) older than
  30 days is deleted — the API terms allow keeping it at most 30 days without refreshing it.
"""

import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

from sqlmodel import select

from src import db
from src.agents.base import Agent, AgentResult
from src.db import VideoStatus

WORK_DIRS = ("segments", "render", "slides")
WORK_FILES = ("voice.wav", "thumb_bg.jpg", "chapters_partial.json")
KEEP_WORK_DAYS = 3
KEEP_FINAL_DAYS = 30
KEEP_BACKUPS = 14
KEEP_THIRD_PARTY_DAYS = 30  # YouTube API Services Developer Policies: refresh or delete within 30 days
LOG_MAX_BYTES = 20 * 1024 * 1024
MIN_FREE_GB = 20


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.is_dir() else 0


class MaintenanceAgent(Agent):
    name = "maintenance"

    def run(self) -> AgentResult:
        freed = self.clean_up()
        purged = self.purge_third_party()
        from src import ai_writer

        purged += ai_writer.cleanup(self.s.db_path)  # AI call log: 90 days
        backup = self.backup()
        rotated = self.rotate_logs()
        notes = []
        free_gb = shutil.disk_usage(self.s.data_path).free / 1e9
        if free_gb < MIN_FREE_GB:
            notes.append(f"💾 only {free_gb:.0f} GB free on the Mac — production may stop when it's full")
        return AgentResult(
            summary=f"freed {freed / 1e9:.1f} GB, {purged} old third-party records deleted, backup {backup.name}, {rotated} log(s) rotated, {free_gb:.0f} GB free",
            notes=notes,
        )

    def clean_up(self, now=None) -> int:
        now = now or db.utcnow()
        with db.session(self.s.db_path) as ses:
            published = ses.exec(
                select(db.Video.id, db.Video.updated_at).where(db.Video.status == VideoStatus.published)
            ).all()
        freed = 0
        for vid, updated in published:
            age = now - (updated if updated.tzinfo else updated.replace(tzinfo=now.tzinfo))
            folder = self.s.videos_path / f"{vid:05d}"
            if not folder.is_dir() or age < timedelta(days=KEEP_WORK_DAYS):
                continue
            targets = [folder / d for d in WORK_DIRS] + [folder / f for f in WORK_FILES]
            if age >= timedelta(days=KEEP_FINAL_DAYS):
                targets.append(folder / "final.mp4")
            for t in targets:
                if not t.exists():
                    continue
                freed += _size(t)
                shutil.rmtree(t) if t.is_dir() else t.unlink()
        return freed

    def purge_third_party(self, now=None) -> int:
        """Delete other creators' video metadata (trends, reels) not refreshed for 30 days."""
        cutoff = (now or db.utcnow()) - timedelta(days=KEEP_THIRD_PARTY_DAYS)
        n = 0
        with db.session(self.s.db_path) as ses:
            for model in (db.TrendItem, db.TrendingReel):
                for row in ses.exec(select(model).where(model.updated_at < cutoff)):
                    ses.delete(row)
                    n += 1
            for row in ses.exec(select(db.Signal).where(db.Signal.first_seen_at < cutoff)):
                ses.delete(row)
                n += 1
        return n

    def backup(self) -> Path:
        out_dir = self.s.data_path / "backups"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"studio-{db.utcnow().strftime('%Y%m%d')}.db"
        src = sqlite3.connect(self.s.db_path)
        try:
            dst = sqlite3.connect(out)
            with dst:
                src.backup(dst)  # consistent copy even while agents are writing
            dst.close()
        finally:
            src.close()
        daily = sorted(out_dir.glob("studio-[0-9]*.db"))
        for old in daily[:-KEEP_BACKUPS]:
            old.unlink()
        return out

    def rotate_logs(self) -> int:
        logs = self.s.data_path / "logs"
        rotated = 0
        for log in logs.glob("*.log") if logs.is_dir() else []:
            if log.stat().st_size <= LOG_MAX_BYTES:
                continue
            for i in (2, 1):
                older = log.with_suffix(f".log.{i}")
                if older.exists():
                    older.replace(log.with_suffix(f".log.{i + 1}"))
            log.replace(log.with_suffix(".log.1"))
            log.touch()
            rotated += 1
        return rotated
