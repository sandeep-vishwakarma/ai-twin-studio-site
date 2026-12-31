"""Voicing in its own process.

The voice and speech-check models (MLX TTS + Whisper, ~4–6 GB) are not handed back to macOS when the
production process drops them, so they ended up in swap and the next writing step ran short of memory.
Each video is now voiced by a short-lived worker: when it exits, all of that memory is free again.

    python -m src.agents.voice_worker <video_id>
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from src import db
from src.audio.voice import VoiceQAError

ROOT = Path(__file__).resolve().parents[2]
EXIT_QA, EXIT_LOCKED = 3, 4
TIMEOUT_S = 3 * 3600  # a long video's voice takes ~1 hour


def voice_in_process(video_id: int) -> None:
    """Voice one video in a worker process. Raises what voicing in-process would raise."""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "src.agents.voice_worker", str(video_id)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"voicing #{video_id} took longer than {TIMEOUT_S // 3600} h") from e
    message = (proc.stderr.strip().splitlines() or [""])[-1][:500]
    if proc.returncode == EXIT_QA:
        raise VoiceQAError(message)
    if proc.returncode == EXIT_LOCKED:
        raise db.StatusLocked(message)
    if proc.returncode != 0:
        raise RuntimeError(f"voice worker for #{video_id} failed ({proc.returncode}): {message}")


def main(video_id: int) -> int:
    from src.agents.base import Context
    from src.agents.post_maker import PostMakerAgent
    from src.config import get_settings

    db.current_actor.set("manager")
    settings = get_settings()
    agent = PostMakerAgent(Context(settings))
    with db.session(settings.db_path) as ses:
        video = ses.get(db.Video, video_id)
    if video is None:
        print(f"no video #{video_id}", file=sys.stderr)
        return 1
    try:
        agent.voice(video)
    except VoiceQAError as e:
        print(e, file=sys.stderr)
        return EXIT_QA
    except db.StatusLocked as e:
        print(e, file=sys.stderr)
        return EXIT_LOCKED
    return 0


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main(int(sys.argv[1])))
