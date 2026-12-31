from types import SimpleNamespace

import pytest

from src.llm import MAX_OUTPUT_TOKENS, LLMError, OllamaLLM
from src.planner.schema import CommunityPost


class FakeOllama:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def chat(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(message=SimpleNamespace(content=r))


GOOD = '{"text": "hi", "poll_question": "", "poll_options": []}'


def test_caps_output_and_retries_invalid_json():
    fake = FakeOllama(" " * 10_000, GOOD)  # runaway whitespace, then a valid reply
    out = OllamaLLM("m", "h", client=fake).structured(
        "sys", [{"role": "user", "content": "x"}], CommunityPost
    )
    assert out.text == "hi"
    assert fake.calls[0]["options"]["num_predict"] == MAX_OUTPUT_TOKENS
    assert len(fake.calls[1]["messages"][-2]["content"]) <= 4000  # runaway reply not fed back in full


def test_request_failures_become_llm_errors():
    with pytest.raises(LLMError, match="TimeoutError"):
        OllamaLLM("m", "h", client=FakeOllama(TimeoutError("read timed out"))).structured(
            "s", [], CommunityPost
        )


class GrowingOllama(FakeOllama):
    """Ollama whose model grows by 1 GB per reply (like the MLX runner) until it is unloaded."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.size, self.unloads = 7.7e9, 0

    def chat(self, **kw):
        self.size = (self.size or 7.7e9) + 1e9
        return super().chat(**kw)

    def ps(self):
        return {"models": [{"model": "gemma4:12b", "size": self.size}] if self.size else []}

    def generate(self, model, prompt, keep_alive):
        assert keep_alive == 0
        self.unloads += 1
        self.size = None


def test_model_is_reloaded_fresh_once_it_grows_too_big():
    fake = GrowingOllama(GOOD, GOOD, GOOD)
    llm = OllamaLLM("gemma4:12b", "h", client=fake, max_loaded_gb=9.5)
    llm.structured("s", [], CommunityPost)  # 8.7 GB: kept
    assert fake.unloads == 0
    llm.structured("s", [], CommunityPost)  # 9.7 GB: reloaded fresh
    assert fake.unloads == 1 and fake.size is None
    llm.structured("s", [], CommunityPost)  # fresh load: 8.7 GB
    assert fake.unloads == 1


def test_no_limit_means_no_reloads():
    fake = GrowingOllama(GOOD, GOOD, GOOD)
    llm = OllamaLLM("gemma4:12b", "h", client=fake)
    for _ in range(3):
        llm.structured("s", [], CommunityPost)
    assert fake.unloads == 0
