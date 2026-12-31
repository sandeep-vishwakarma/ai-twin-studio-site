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

    made: set[str] = field(default_factory=set)  # services built here (not injected by tests)

    def _get(self, name: str, factory):
        if name not in self.overrides:
            self.overrides[name] = factory()
            self.made.add(name)
        return self.overrides[name]

    def release_voice(self) -> int:
        """Drop the voice + speech-check models (~4–6 GB) once voicing is done, so rendering and the
        next writing step don't push the Mac into swap. They load again on the next voicing."""
        names = [n for n in self.made if n == "asr" or n.startswith(("tts", "clone:", "asr:"))]
        for n in names:
            self.overrides.pop(n, None)
            self.made.discard(n)
        if names:
            try:  # mlx_whisper keeps its own copy of the last model
                from mlx_whisper.transcribe import ModelHolder

                ModelHolder.model = None
                ModelHolder.model_path = None
            except Exception:  # best effort, never fail a cycle over cleanup
                pass
            import gc

            gc.collect()
            try:
                import mlx.core as mx

                mx.clear_cache()
            except Exception:  # best effort
                pass
        return len(names)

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

        return self._get(
            "youtube_publisher", lambda: YouTubePublisher.from_settings(self.settings)
        )  # main-en

    @property
    def notifier(self):
        from src.services.telegram import Telegram

        return self._get("notifier", lambda: Telegram.from_settings(self.settings))

    @property
    def tts(self):
        from src.audio.engines import KokoroVoice, MlxVoiceClone

        s = self.settings
        if s.presenter_mode == "faceless":
            return self._get(
                "tts", lambda: KokoroVoice(s.faceless_tts_model, s.faceless_voice, "a", s.voice_speed)
            )
        return self._get("tts", lambda: MlxVoiceClone(s.tts_model, s.tts_exaggeration))

    @property
    def asr(self):
        from src.audio.engines import MlxWhisper

        return self._get("asr", lambda: MlxWhisper(self.settings.whisper_model, self.settings.language))

    # --- per channel (src/channels.py); tests override "tts" / "asr" / "youtube_publisher" -----------

    def tts_for(self, ch):
        """The channel's voice: your cloned voice (one shared model per language, the channel's own
        delivery energy) or its preset AI voice."""
        from src import channels
        from src.audio.engines import KokoroVoice, MlxVoiceClone, VoiceStyle

        s = self.settings
        code = ch.language
        if "tts" not in self.overrides and s.presenter_mode == "faceless" and channels.voice_ref(s, ch):
            model = s.tts_model if code == "en" else s.clone_model_multilingual
            engine = self._get(f"clone:{code}", lambda: MlxVoiceClone(model, s.tts_exaggeration, code))
            return VoiceStyle(engine, ch.voice_exaggeration)
        if "tts" in self.overrides or (code == "en" and not ch.ai_voice):
            return self.tts
        voice = ch.ai_voice or (s.hi_voice if code == "hi" else s.faceless_voice)
        return self._get(
            f"tts:{code}:{voice}:{ch.voice_speed}",
            lambda: KokoroVoice(
                s.faceless_tts_model, voice, channels.language(ch).kokoro_lang, ch.voice_speed
            ),
        )

    def asr_for(self, ch):
        if ch.language == "en" or "asr" in self.overrides:
            return self.asr
        from src.audio.engines import MlxWhisper
        from src.languages import whisper_model

        code = ch.language
        return self._get(f"asr:{code}", lambda: MlxWhisper(whisper_model(self.settings, code), code))

    def youtube_publisher_for(self, ch):
        """Each channel signs in separately (its own token file)."""
        key = f"youtube_publisher:{ch.slug}"
        if key in self.overrides:
            return self.overrides[key]
        if "youtube_publisher" in self.overrides:
            return self.youtube_publisher
        from src.services.youtube import YouTubePublisher

        return self._get(key, lambda: YouTubePublisher.from_channel(self.settings, ch))

    @property
    def feeds(self):
        """Google Trends / RSS (src/sources/feeds.py); tests override "feeds"."""
        from src.sources import feeds

        return self._get("feeds", lambda: feeds)

    @property
    def research(self):
        """News + Wikipedia fact sheets (src/research); tests override "research"."""
        from src import research

        return self._get("research", lambda: research)

    @property
    def stock(self):
        from src.services.stock import stock_library

        return self._get("stock", lambda: stock_library(self.settings))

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
