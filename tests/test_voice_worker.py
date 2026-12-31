"""Voicing in a worker process: its exit code becomes the same error voicing in-process would raise."""

import subprocess
from types import SimpleNamespace

import pytest

from src import db
from src.agents import voice_worker
from src.audio.voice import VoiceQAError


def fake_run(code, err=""):
    def run(cmd, **kw):
        assert cmd[1:] == ["-m", "src.agents.voice_worker", "7"]
        return SimpleNamespace(returncode=code, stderr=err)

    return run


@pytest.mark.parametrize(
    "code, error",
    [(voice_worker.EXIT_QA, VoiceQAError), (voice_worker.EXIT_LOCKED, db.StatusLocked), (1, RuntimeError)],
)
def test_worker_failures_become_the_usual_errors(monkeypatch, code, error):
    monkeypatch.setattr(subprocess, "run", fake_run(code, "log line\nspeech check failed 3 times"))
    with pytest.raises(error, match="speech check failed 3 times"):
        voice_worker.voice_in_process(7)


def test_worker_success(monkeypatch):
    monkeypatch.setattr(subprocess, "run", fake_run(0))
    voice_worker.voice_in_process(7)


def test_post_maker_uses_the_worker_when_switched_on(make_ctx, settings, monkeypatch):
    from src.agents.post_maker import PostMakerAgent

    calls = []
    monkeypatch.setattr(voice_worker, "voice_in_process", lambda vid: calls.append(("worker", vid)))
    agent = PostMakerAgent(make_ctx())
    monkeypatch.setattr(agent, "voice", lambda v: calls.append(("here", v.id)))
    settings.voice_in_subprocess = True
    agent._voice(SimpleNamespace(id=7))
    settings.voice_in_subprocess = False
    agent._voice(SimpleNamespace(id=8))
    assert calls == [("worker", 7), ("here", 8)]
