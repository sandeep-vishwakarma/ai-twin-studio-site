"""Cycle fixes: the Manager is restarted when launchd loses its timer; finetune no longer crashes cycles."""

from datetime import timedelta
from types import SimpleNamespace

from src import autopilot, db
from src.agents.manager import AGENTS


def _ran_guardian(settings, minutes_ago):
    with db.session(settings.db_path) as ses:
        ses.add(db.AgentRun(agent="guardian", started_at=db.utcnow() - timedelta(minutes=minutes_ago)))
        ses.commit()


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(autopilot.sys, "platform", "darwin")
    monkeypatch.setattr(autopilot, "AGENTS_DIR", tmp_path)
    (tmp_path / "com.aitwinstudio.manager.plist").write_text("")
    calls = []
    return calls, lambda *a: (calls.append(a), SimpleNamespace(returncode=0))[1]


def test_overdue_manager_is_kicked(settings, monkeypatch, tmp_path):
    calls, fake = _setup(monkeypatch, tmp_path)
    _ran_guardian(settings, 65)  # last cycle started an hour ago: the 30-min timer was lost
    assert autopilot.kick_manager_if_overdue(settings, launchctl=fake)
    assert calls and calls[0][0] == "kickstart" and calls[0][1].endswith("com.aitwinstudio.manager")
    assert "-k" not in calls[0]  # never kills a running cycle


def test_recent_cycle_is_left_alone(settings, monkeypatch, tmp_path):
    calls, fake = _setup(monkeypatch, tmp_path)
    _ran_guardian(settings, 10)
    assert not autopilot.kick_manager_if_overdue(settings, launchctl=fake) and not calls


def test_no_autopilot_no_kick(settings, monkeypatch, tmp_path):
    calls, fake = _setup(monkeypatch, tmp_path)
    (tmp_path / "com.aitwinstudio.manager.plist").unlink()
    assert not autopilot.kick_manager_if_overdue(settings, launchctl=fake) and not calls


def test_finetune_agent_is_registered_and_off_by_default(settings):
    assert "finetune" in AGENTS  # every cycle used to crash with KeyError: 'finetune'
    # training (a large model download) stays off until you turn it on
    assert settings.finetune_enabled is False
