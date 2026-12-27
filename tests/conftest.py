import pytest

from src.agents.base import Context
from src.config import Settings
from tests.fakes import FakeFeeds, FakeLLM, FakePhone, FakePublisher, FakeReader, FakeResearch


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        seeds_dir=tmp_path / "seeds",
        secrets_dir=tmp_path / "secrets",
        presenter_mode="twin",  # most tests cover the twin flow; faceless tests switch it explicitly
    )


@pytest.fixture
def make_ctx(settings):
    def _make(**overrides):
        defaults = {
            "llm": FakeLLM(),
            "youtube_reader": FakeReader(),
            "youtube_publisher": FakePublisher(),
            "notifier": FakePhone(),
            "feeds": FakeFeeds(),  # never the real Google Trends / RSS in tests
            "research": FakeResearch(),  # never the real news / Wikipedia (None = research off)
        }
        return Context(settings, {**defaults, **overrides})

    return _make
