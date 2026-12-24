import pytest

from src.agents.base import Context
from src.config import Settings
from tests.fakes import FakeLLM, FakePhone, FakePublisher, FakeReader


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        seeds_dir=tmp_path / "seeds",
        secrets_dir=tmp_path / "secrets",
    )


@pytest.fixture
def make_ctx(settings):
    def _make(**overrides):
        defaults = {
            "llm": FakeLLM(),
            "youtube_reader": FakeReader(),
            "youtube_publisher": FakePublisher(),
            "notifier": FakePhone(),
        }
        return Context(settings, {**defaults, **overrides})

    return _make
