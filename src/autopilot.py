"""Autopilot: macOS launchd jobs that keep the agents running without a terminal.

  com.aitwinstudio.manager    `twin run`        every 30 min (and at login) — the full agent cycle
  com.aitwinstudio.approvals  `twin approvals`  every 60 s — your Telegram taps → upload
  com.aitwinstudio.portal     `twin portal`     always on — http://127.0.0.1:8100

The Manager lock means the jobs never work on the same videos at once. launchd does not run
jobs while the Mac sleeps; they catch up when it wakes.
"""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from src.config import PROJECT_ROOT, Settings

LABEL_PREFIX = "com.aitwinstudio"
AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"


def twin_binary() -> Path:
    return Path(shutil.which("twin") or Path(sys.executable).parent / "twin")


def job_specs(s: Settings, every_minutes: int = 30) -> dict[str, dict]:
    binary = twin_binary()
    logs = s.data_path / "logs"
    env_bin = str(binary.parent)  # conda env bin: python, twin, ffmpeg

    def job(name: str, args: list[str], **extra) -> dict:
        return {
            "Label": f"{LABEL_PREFIX}.{name}",
            "ProgramArguments": [str(binary), *args],
            "WorkingDirectory": str(PROJECT_ROOT),
            "EnvironmentVariables": {"PATH": f"{env_bin}:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
            "StandardOutPath": str(logs / f"{name}.log"),
            "StandardErrorPath": str(logs / f"{name}.log"),
            "ProcessType": "Background",
            **extra,
        }

    return {
        "manager": job("manager", ["run"], StartInterval=every_minutes * 60, RunAtLoad=True),
        "approvals": job("approvals", ["approvals"], StartInterval=60, RunAtLoad=True),
        "portal": job("portal", ["portal"], KeepAlive=True, RunAtLoad=True),
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(s: Settings, every_minutes: int = 30, only: list[str] | None = None) -> list[str]:
    AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    (s.data_path / "logs").mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    done = []
    for name, spec in job_specs(s, every_minutes).items():
        if only and name not in only:
            continue
        path = AGENTS_DIR / f"{spec['Label']}.plist"
        _launchctl("bootout", domain, str(path))  # replace an older version if present
        path.write_bytes(plistlib.dumps(spec))
        result = _launchctl("bootstrap", domain, str(path))
        if result.returncode != 0:
            raise RuntimeError(f"launchctl bootstrap {name} failed: {result.stderr.strip()}")
        done.append(name)
    return done


def uninstall(only: list[str] | None = None) -> list[str]:
    domain = f"gui/{os.getuid()}"
    removed = []
    for path in sorted(AGENTS_DIR.glob(f"{LABEL_PREFIX}.*.plist")):
        if only and path.stem.removeprefix(f"{LABEL_PREFIX}.") not in only:
            continue
        _launchctl("bootout", domain, str(path))
        path.unlink()
        removed.append(path.stem.removeprefix(f"{LABEL_PREFIX}."))
    return removed


def status() -> dict[str, str]:
    """name → 'running' | 'scheduled' | 'not installed' (from `launchctl list`)."""
    listing = _launchctl("list").stdout
    out = {}
    for name in ("manager", "approvals", "portal"):
        label = f"{LABEL_PREFIX}.{name}"
        line = next((ln for ln in listing.splitlines() if ln.endswith(label)), None)
        if line is None:
            out[name] = "not installed"
        else:
            pid, last_exit, _ = line.split("\t")
            out[name] = "running" if pid != "-" else f"scheduled (last exit {last_exit})"
    return out


MANAGER_OVERDUE_MIN = 40  # the Manager runs every 30 min; this late means its launchd timer was lost


def kick_manager_if_overdue(s: Settings, now=None, launchctl=_launchctl) -> bool:
    """launchd sometimes loses the Manager's 30-min timer after the Mac sleeps (seen 31 Dec: no cycle for an
    hour after waking). The approvals job runs every minute, so it checks: no cycle started for
    MANAGER_OVERDUE_MIN → start one now. A no-op while a cycle is running (launchctl kickstart without -k
    never starts a second copy, and the Manager lock would refuse one anyway)."""
    from datetime import timedelta

    from sqlmodel import col, select

    from src import db

    if sys.platform != "darwin" or not (AGENTS_DIR / f"{LABEL_PREFIX}.manager.plist").exists():
        return False
    with db.session(s.db_path) as ses:
        last = ses.exec(
            select(db.AgentRun).where(db.AgentRun.agent == "guardian").order_by(col(db.AgentRun.id).desc())
        ).first()  # the guardian is the first agent of every cycle
    if last is not None and (now or db.utcnow()) - last.started_at < timedelta(minutes=MANAGER_OVERDUE_MIN):
        return False
    return launchctl("kickstart", f"gui/{os.getuid()}/{LABEL_PREFIX}.manager").returncode == 0
