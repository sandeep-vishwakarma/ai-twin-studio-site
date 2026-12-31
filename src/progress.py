"""Live progress of the item an agent is working on, for the portal's production tracker.

Agents write data/videos/NNNNN/progress.json as they go ("writing chapter 3/8", "voicing section
54/162", "rendering clip 90/150"). It is advisory only — nothing depends on it — so writes never
raise.
"""

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

STAGES = ["planning", "writing", "verifying", "voicing", "rendering", "approval", "uploading"]


# The item this process is working on right now (set by write), so AI calls can be tagged with their video.
current: dict = {}


def write(folder: Path | None, stage: str, done: int, total: int, detail: str = "") -> None:
    if folder is None:
        return
    current.update(video_id=int(folder.name) if folder.name.isdigit() else None, stage=stage, detail=detail)
    with contextlib.suppress(OSError):
        (folder / "progress.json").write_text(
            json.dumps(
                {
                    "stage": stage,
                    "done": done,
                    "total": max(total, 1),
                    "detail": detail,
                    "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "pid": os.getpid(),  # lets the portal tell "working, silently" from "stopped"
                },
                ensure_ascii=False,
            )
        )


def read(folder: Path) -> dict | None:
    try:
        return json.loads((folder / "progress.json").read_text())
    except (OSError, ValueError):
        return None


def process_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def cycle_running(data_path: Path) -> bool:
    """True while an autopilot / manual cycle holds the manager lock."""
    import fcntl

    lock = data_path / "manager.lock"
    if not lock.exists():
        return False
    with lock.open("r") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False


def run_state(data_path: Path, videos_path: Path) -> dict:
    """Is a cycle running, and what is it doing right now (the newest progress.json of a live process)."""
    running = cycle_running(data_path)
    state: dict = {"running": running}
    if not running:
        return state
    newest, newest_m = None, 0.0
    with contextlib.suppress(OSError):
        for f in videos_path.glob("*/progress.json"):
            m = f.stat().st_mtime
            if m > newest_m:
                newest, newest_m = f, m
    live = read(newest.parent) if newest else None
    if live and process_alive(live.get("pid")):
        state.update(
            video_id=int(newest.parent.name) if newest.parent.name.isdigit() else None,
            stage=live.get("stage"),
            done=live.get("done"),
            total=live.get("total"),
            detail=live.get("detail", ""),
        )
    return state
