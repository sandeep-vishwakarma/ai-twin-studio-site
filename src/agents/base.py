"""Shared pieces for all agents.

An agent is one step of the content flow: it reads records in its input state from
the database, does its work, and writes records in the next state. Agents never call
each other — the Manager runs them in order, so each one can fail, retry or be run on
its own (`twin agent <name>`) without breaking the others.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from src.config import Settings
from src.llm import LLM, get_llm


@dataclass
class AgentResult:
    ok: bool = True
    summary: str = ""
    produced: int = 0
    notes: list[str] = field(default_factory=list)  # things the Manager should tell you about


@dataclass
class Context:
    """Everything agents share. Services are created lazily so tests can inject fakes."""

    settings: Settings
    overrides: dict[str, Any] = field(default_factory=dict)

    def _get(self, name: str, factory):
        if name not in self.overrides:
            self.overrides[name] = factory()
        return self.overrides[name]

    @cached_property
    def llm(self) -> LLM:
        return self._get("llm", lambda: get_llm(self.settings))

    @property
    def youtube_reader(self):
        from src.services.youtube import YouTubeReader

        return self._get("youtube_reader", lambda: YouTubeReader(self.settings.youtube_api_key))

    @property
    def youtube_publisher(self):
        from src.services.youtube import YouTubePublisher

        return self._get("youtube_publisher", lambda: YouTubePublisher.from_settings(self.settings))

    @property
    def notifier(self):
        from src.services.telegram import Telegram

        return self._get("notifier", lambda: Telegram.from_settings(self.settings))

    @property
    def tts(self):
        from src.audio.engines import MlxVoiceClone

        s = self.settings
        return self._get("tts", lambda: MlxVoiceClone(s.tts_model, s.tts_exaggeration))

    @property
    def asr(self):
        from src.audio.engines import MlxWhisper

        return self._get("asr", lambda: MlxWhisper(self.settings.whisper_model, self.settings.language))

    def item_dir(self, video_id: int) -> Path:
        d = self.settings.videos_path / f"{video_id:05d}"
        d.mkdir(parents=True, exist_ok=True)
        return d


class Agent(ABC):
    name: str = "agent"

    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.s = ctx.settings

    @abstractmethod
    def run(self) -> AgentResult: ...
