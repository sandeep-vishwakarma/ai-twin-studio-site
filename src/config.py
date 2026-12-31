"""Settings loaded from .env, plus the fixed paths every stage shares."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    niche: str = "AI tools, software & tech"
    language: str = "en"
    audience: str = "global English-speaking viewers"

    seeds_dir: Path = Path("seeds")
    data_dir: Path = Path("data")
    secrets_dir: Path = Path("secrets")

    # Agents' brain — local Ollama
    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:8b"
    ollama_temperature: float = 0.7
    # The Mac model is reloaded fresh once Ollama reports it bigger than this (its MLX runner keeps
    # growing with every request: gemma4:12b goes from 7.7 GB to 16 GB in a few hours). 0 = never.
    ollama_max_loaded_gb: float = 9.5
    # Minutes the Mac model stays loaded after its last request. Writing calls come seconds apart, so a
    # short wait costs nothing there and frees ~8 GB soon after the writing is done.
    ollama_idle_minutes: float = 2.0
    # Voice each video in its own short-lived process: the MLX voice + Whisper models (~4–6 GB) are only
    # truly given back to macOS when a process exits (src/agents/voice_worker.py)
    voice_in_subprocess: bool = True
    ollama_bin: str = "~/ollama/ollama"  # started automatically by the Manager if not running

    # Self-improvement: fine-tune the writer on your approved scripts (LoRA via MLX; see src/finetune.py)
    finetune_enabled: bool = False  # off: you chose not to download the training model (31 Dec)
    finetune_min_examples: int = 60
    finetune_base_model: str = "Qwen/Qwen3-8B-MLX-4bit"

    # Identification agent — YouTube Data API (read-only key)
    youtube_api_key: str = ""
    trend_queries: list[str] = ["AI tools", "ChatGPT tips", "AI productivity", "new AI app", "tech tips"]
    trend_regions: list[str] = ["US", "IN", "GB"]
    trend_categories: list[str] = ["28", "27"]  # Science & Technology, Education
    trend_lookback_days: int = 7
    trend_interval_hours: float = 6

    # Content Verify: cybersecurity / ethical-hacking education (phishing, scams, password cracking explained
    # so viewers can defend themselves) is judged in context instead of blocked outright
    allow_security_education: bool = True

    # On-screen "AI-generated voice" text in the corner. Off by default: the disclosure is carried by
    # YouTube's altered/synthetic flag (YouTube shows its own label) and the description line.
    onscreen_ai_label: bool = False
    # "AI-generated content: …" line in the description. Off by default; YouTube's synthetic-content
    # flag (always set on upload) is what YouTube's policy requires.
    description_ai_disclosure: bool = False

    # Planning agent — output targets (English lane)
    shorts_per_day: int = 2
    long_per_week: int = 1
    community_per_week: int = 3

    # Language lanes: each has its own channel, voice and targets (see src/languages.py)
    languages: list[str] = ["en"]
    hi_shorts_per_day: int = 1
    hi_long_per_week: int = 1
    hi_community_per_week: int = 0
    hi_voice: str = "hf_alpha"  # Kokoro Hindi female (chosen by ear); hf_beta is the other one
    hi_whisper_model: str = "mlx-community/whisper-large-v3-turbo"  # multilingual (small.en is English-only)
    hi_max_wer: float = 0.3  # Whisper writes some Hinglish words differently (e.g. ऐप vs app)

    # Presenter: "faceless" = stock footage + preset AI voice (no seed videos needed);
    # "twin" = your cloned voice + lip-synced face (needs `twin ingest`)
    presenter_mode: Literal["faceless", "twin"] = "faceless"
    faceless_tts_model: str = "mlx-community/Kokoro-82M-bf16"
    faceless_voice: str = "am_michael"  # Kokoro: US English male
    voice_speed: float = 1.05  # a touch faster than normal reads better in Shorts
    # Mac time per day the scheduler may fill (src/scheduler.py), shared by channel priority
    daily_compute_hours: float = 18
    # Mac working time per item (write + check + voice + render), excluding waits between cycles
    work_minutes_short: float = 20
    work_minutes_long: float = 120
    work_minutes_community: float = 3
    work_minutes_story: float = 25  # a story chapter: ~10 illustrations + voice + render

    # Story channels: AI cartoon illustrations (src/render/illustrate.py), in a separate environment
    image_python: str = "~/.aitwin/mflux/bin/python"
    image_model_dir: str = "models/z-image-turbo-q4"  # under data/
    # Channels with visual_mode "animation": 3D scenes for Shorts (src/render/anim)
    blender_bin: str = "/Applications/Blender.app/Contents/MacOS/Blender"
    # kept free in each cloud writer's daily budget for animation scene plans (one request per Short)
    animation_reserve_requests: int = 5
    animation_reserve_tokens: int = 30000
    # The end of each cloud budget kept for voice fixes too: rewording a line on the Mac loads the ~8 GB
    # LLM beside the voice models, which pushed both into swap
    voice_fix_reserve_requests: int = 20
    voice_fix_reserve_tokens: int = 20000
    # "My voice": narrate with your own cloned voice (data/twin/voice_ref.wav, voice_ref_hi.wav, …)
    # instead of the preset AI voice. YouTube treats cloning your own voice as a minor edit, so those
    # uploads aren't declared as synthetic media (no "AI" label); AI-voiced ones still are.
    own_voice_en: bool = False
    own_voice_hi: bool = False
    presenter_name: str = ""  # said in the intro of every video in your own voice
    presenter_name_hi: str = ""  # the name in Devanagari for Hindi intros (falls back to presenter_name)
    intro_en: str = "Hey everyone, I'm {name}."  # added after the opening hook; "" = no intro
    intro_hi: str = "नमस्ते दोस्तों, मेरा नाम {name} है।"
    clone_model_multilingual: str = "mlx-community/chatterbox-multilingual-v3"  # Hindi and other languages
    background_music_volume: float = -24.0  # dB under the voice; only used if data/music/ has tracks
    stock_provider: Literal["pixabay", "pexels"] = "pixabay"
    pixabay_api_key: str = ""
    # Cloud writers (portal → AI writer). Keys stay in .env; the portal only shows "set / missing".
    gemini_api_key: str = ""
    groq_api_key: str = ""
    pexels_api_key: str = ""  # Pexels paused new keys (Dec 2026); kept for anyone who already has one

    # Post maker — voice (mlx-audio) and transcription QA (mlx-whisper)
    tts_model: str = "mlx-community/Chatterbox-TTS-fp16"
    tts_exaggeration: float = 0.35  # 0 = flat, 1 = very expressive
    whisper_model: str = "mlx-community/whisper-small.en-mlx"
    max_wer: float = 0.15
    tts_attempts: int = 3

    # Uploader — YouTube channel account (OAuth sign-in happens in the browser)
    youtube_account: str = "mysocialsiteincome@gmail.com"
    youtube_category_id: str = "28"
    youtube_privacy: Literal["private", "unlisted", "public"] = "private"
    # YouTube Data API daily limits for the Google Cloud project (raise them when YouTube grants more).
    # Uploads (videos.insert) and searches (search.list) have their own buckets, 1 per call; everything
    # else (video/channel lookups, thumbnails, edits) shares the general units pool.
    youtube_daily_units: int = 10_000
    youtube_daily_uploads: int = 100
    youtube_daily_searches: int = 100
    # YouTube also limits how many videos one channel may upload in a day ("The user has exceeded the number
    # of videos they may upload"). Only that channel waits, then tries again after this many hours.
    youtube_upload_limit_retry_hours: float = 3.0
    # Uploads per pass (every minute): a big backlog goes out a few at a time so the publish lock is
    # free in between and a production cycle never waits behind an hour of uploads.
    uploads_per_run: int = 4
    upload_hours_ist: str = "7-23"  # uploads only go out between these IST hours (when viewers are awake)
    engage_comment: bool = True  # the channel comments on each new upload (question + full-video link)
    # Production never waits for the upload quota: finished videos queue up and upload in channel priority
    # after each daily reset. >0 pauses new videos once this many are waiting for upload (stale-trend guard).
    upload_backlog_limit: int = 0
    # Research each explainer topic (news + Wikipedia) before writing; every number said must come from it.
    research_enabled: bool = True
    # Hindi channels: an editing pass for natural spoken Hindi (numbers and facts are checked unchanged).
    hindi_polish: bool = True
    youtube_scan_reserve_units: int = (
        2_500  # kept for trend scans / reels; the rest is for uploads  # start private; switch when happy
    )

    # Manager — approval on your phone
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    def _abs(self, p: Path) -> Path:
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def seeds_path(self) -> Path:
        return self._abs(self.seeds_dir)

    @property
    def data_path(self) -> Path:
        return self._abs(self.data_dir)

    @property
    def secrets_path(self) -> Path:
        return self._abs(self.secrets_dir)

    @property
    def image_model_path(self) -> Path:
        return self.data_path / self.image_model_dir

    @property
    def twin_path(self) -> Path:
        """Output of ingestion: voice_ref.wav, face_loops/, twin_manifest.json."""
        return self.data_path / "twin"

    @property
    def videos_path(self) -> Path:
        """One folder per content item: plan.json, script.json, voice.wav, thumbnail.jpg, …"""
        return self.data_path / "videos"

    @property
    def db_path(self) -> Path:
        return self.data_path / "studio.db"


@lru_cache
def get_settings() -> Settings:
    return Settings()
