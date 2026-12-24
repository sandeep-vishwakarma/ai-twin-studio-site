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
