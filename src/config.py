"""Settings loaded from .env, plus the fixed paths every stage shares."""

from functools import lru_cache
from pathlib import Path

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
    ollama_model: str = "qwen2.5:7b"
    ollama_temperature: float = 0.7

    # Identification agent — YouTube Data API (read-only key)
    youtube_api_key: str = ""
    trend_queries: list[str] = ["AI tools", "ChatGPT tips", "AI productivity", "new AI app", "tech tips"]
    trend_regions: list[str] = ["US", "IN", "GB"]
    trend_categories: list[str] = ["28", "27"]  # Science & Technology, Education
    trend_lookback_days: int = 7
    trend_interval_hours: float = 6

    # Planning agent — output targets
    shorts_per_day: int = 2
    long_per_week: int = 1
    community_per_week: int = 3

    # Post maker — voice (mlx-audio) and transcription QA (mlx-whisper)
    tts_model: str = "mlx-community/Chatterbox-TTS-fp16"
    tts_exaggeration: float = 0.35  # 0 = flat, 1 = very expressive
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"
    max_wer: float = 0.15
    tts_attempts: int = 3

    # Uploader — YouTube channel account (OAuth sign-in happens in the browser)
    youtube_account: str = "mysocialsiteincome@gmail.com"
    youtube_category_id: str = "28"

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
