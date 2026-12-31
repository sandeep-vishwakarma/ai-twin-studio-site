import json

import httpx
import pytest
from pydantic import BaseModel

from src import ai_writer, db, progress
from src.llm import LLMError
from src.llm_cloud import (
    CloudAuth,
    CloudError,
    CloudLimit,
    GeminiClient,
    GroqClient,
    inline_refs,
    pick_gemini_model,
)


class Reply(BaseModel):
    text: str


class Mac:
    model = "gemma4:12b"

    def __init__(self):
        self.calls, self.unloaded = 0, 0

    def structured(self, system, messages, schema, temperature=None):
        self.calls += 1
        return schema(text="from mac")

    def unload(self):
        self.unloaded += 1


def fake_client(behaviour: dict):
    """behaviour: model → list of outcomes (Exception to raise, or reply text)."""

    class Client:
        def __init__(self, key, model):
            self.key, self.model = key, model or "gemini-9.0-flash"

        def structured(self, system, messages, schema, temperature=0.7, usage=None):
            outcome = behaviour.setdefault(self.model, ["ok"]).pop(0) if behaviour.get(self.model) else "ok"
            if usage is not None:
                usage.requests += 1
                usage.tokens_in += 100
                usage.tokens_out += 50
            if isinstance(outcome, Exception):
                raise outcome
            if "text" not in schema.model_fields:  # the Test button's tiny reply
                return schema(ok=True)
            return schema(text=f"{self.model}:{outcome}")

        def list_models(self):
            return ["gemini-9.0-flash"]

    return Client


@pytest.fixture
def chain(settings):
    settings.gemini_api_key = "g"
    settings.groq_api_key = "q"
    behaviour: dict = {}
    factories = {"gemini": fake_client(behaviour), "groq": fake_client(behaviour)}
    mac = Mac()
    ai_writer.save_config(settings.db_path, {"enabled": True})
    return ai_writer.ChainLLM(settings, mac, factories), behaviour, mac


def ask(llm):
    return llm.structured("sys", [{"role": "user", "content": "hi"}], Reply).text


def calls(settings):
    with db.session(settings.db_path) as ses:
        return ses.exec(db.select(db.AICall).order_by(db.AICall.id)).all()


def test_off_by_default_uses_the_mac_and_records_it(settings):
    mac = Mac()
    llm = ai_writer.ChainLLM(settings, mac, {})
    assert ask(llm) == "from mac"
    rows = calls(settings)
    assert [(r.provider, r.ok, r.model) for r in rows] == [("mac", True, "gemma4:12b")]


def test_first_cloud_provider_writes(chain, settings):
    llm, _, mac = chain
    progress.current.update(video_id=42)
    assert ask(llm) == "gemini-9.0-flash:ok"
    assert mac.calls == 0
    row = calls(settings)[-1]
    assert (row.provider, row.video_id, row.tokens_in, row.tokens_out, row.ok) == (
        "gemini",
        42,
        100,
        50,
        True,
    )
    llm.unload()
    assert mac.unloaded == 0  # the Mac model was never loaded, so it isn't touched


def test_limit_parks_provider_and_falls_through(chain, settings):
    llm, behaviour, _ = chain
    behaviour["gemini-9.0-flash"] = [CloudLimit("Gemini: limit", retry_after_s=600)]
    assert ask(llm) == "openai/gpt-oss-120b:ok"
    assert ai_writer.parked_until(settings.db_path, "gemini") is not None
    assert ask(llm) == "openai/gpt-oss-120b:ok"  # parked: not tried again
    providers = [r.provider for r in calls(settings)]
    assert providers == ["gemini", "groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-120b"]
    assert calls(settings)[0].ok is False


def test_every_cloud_failure_ends_on_the_mac(chain, settings):
    llm, behaviour, mac = chain
    behaviour["gemini-9.0-flash"] = [CloudError("timeout")]
    behaviour["openai/gpt-oss-120b"] = [CloudAuth("bad key")]
    behaviour["qwen/qwen3.8-27b"] = [CloudError("invalid JSON")]
    behaviour["openai/gpt-oss-20b"] = [CloudError("HTTP 500")]
    assert ask(llm) == "from mac"
    assert mac.calls == 1
    assert ai_writer.parked_until(settings.db_path, "groq:openai/gpt-oss-120b") is not None  # bad key: parked
    llm.unload()
    assert mac.unloaded == 1


def test_switching_in_the_portal_applies_to_the_next_call(chain, settings):
    llm, _, _mac = chain
    assert ask(llm).startswith("gemini")
    cfg = ai_writer.load_config(settings.db_path)
    order = [cfg["providers"][1], cfg["providers"][0], *cfg["providers"][2:]]
    ai_writer.save_config(settings.db_path, {"providers": order})
    assert ask(llm).startswith("openai/gpt-oss-120b")
    ai_writer.save_config(settings.db_path, {"enabled": False})
    assert ask(llm) == "from mac"


def test_mac_first_in_the_order_means_cloud_is_not_used(chain, settings):
    llm, _, _mac = chain
    cfg = ai_writer.load_config(settings.db_path)
    mac_p = next(p for p in cfg["providers"] if p["id"] == "mac")
    ai_writer.save_config(
        settings.db_path, {"providers": [mac_p, *[p for p in cfg["providers"] if p is not mac_p]]}
    )
    assert ask(llm) == "from mac"


def test_daily_request_budget_skips_provider(chain, settings):
    llm, _, _ = chain
    cfg = ai_writer.load_config(settings.db_path)
    cfg["providers"][0]["daily_requests"] = 1
    ai_writer.save_config(settings.db_path, {"providers": cfg["providers"]})
    assert ask(llm).startswith("gemini")
    assert ask(llm).startswith("openai/gpt-oss-120b")
    used = ai_writer.used_today(settings.db_path)
    assert used["gemini"]["requests"] == 1 and used["groq:openai/gpt-oss-120b"]["tokens"] == 150


def test_missing_key_skips_provider(chain, settings):
    llm, _, _ = chain
    settings.gemini_api_key = ""
    assert ask(llm).startswith("openai/gpt-oss-120b")


def test_save_config_validates(settings):
    with pytest.raises(ValueError):
        ai_writer.save_config(settings.db_path, {"providers": [{"kind": "groq", "model": ""}]})
    with pytest.raises(ValueError):
        ai_writer.save_config(settings.db_path, {"providers": [{"kind": "openai", "model": "x"}]})
    cfg = ai_writer.save_config(settings.db_path, {"providers": [{"kind": "gemini", "model": ""}]})
    assert [p["id"] for p in cfg["providers"]] == ["gemini", "mac"]  # the Mac always stays in


def test_cleanup_keeps_90_days(settings):
    from datetime import timedelta

    old = db.utcnow() - timedelta(days=91)
    ai_writer.record(settings.db_path, provider="mac", at=old)
    ai_writer.record(settings.db_path, provider="mac")
    assert ai_writer.cleanup(settings.db_path) == 1
    assert len(calls(settings)) == 1


def test_provider_test_button(settings):
    settings.groq_api_key = "q"
    p = {"id": "groq:openai/gpt-oss-20b", "kind": "groq", "model": "openai/gpt-oss-20b"}
    assert ai_writer.test_provider(settings, p, {"groq": fake_client({})})["ok"]
    bad = {"openai/gpt-oss-20b": [CloudAuth("Groq: key rejected (401)")]}
    out = ai_writer.test_provider(settings, p, {"groq": fake_client(bad)})
    assert not out["ok"] and "401" in out["message"]
    settings.gemini_api_key = ""
    assert not ai_writer.test_provider(settings, {"id": "gemini", "kind": "gemini", "model": ""})["ok"]


# --- the HTTP clients, against a mock transport ----------------------------------------------------------------


def client_with(handler, cls, model="m"):
    return cls("KEY", model, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_groq_request_shape_and_fix_retry():
    seen = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        seen.append((req, body))
        content = "not json" if len(seen) == 1 else '{"text": "नमस्ते"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})  # fmt: skip

    from src.llm_cloud import Usage

    usage = Usage()
    out = client_with(handler, GroqClient, "openai/gpt-oss-120b").structured(
        "sys", [{"role": "user", "content": "hi"}], Reply, 0.5, usage
    )
    assert out.text == "नमस्ते"
    req, body = seen[0]
    assert req.headers["authorization"] == "Bearer KEY" and "KEY" not in str(req.url)
    assert body["response_format"]["type"] == "json_schema" and body["reasoning_effort"] == "low"
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert (usage.requests, usage.tokens_in, usage.tokens_out) == (2, 20, 10)


def test_gemini_key_in_header_and_429_becomes_limit():
    def handler(req: httpx.Request):
        assert req.headers["x-goog-api-key"] == "KEY" and "KEY" not in str(req.url)
        return httpx.Response(429, headers={"retry-after": "30"}, text="quota")

    with pytest.raises(CloudLimit) as e:
        client_with(handler, GeminiClient).structured("s", [{"role": "user", "content": "x"}], Reply)
    assert e.value.retry_after_s == 30


def test_daily_quota_429_parks_until_the_reset():
    def handler(req: httpx.Request):
        body = '{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}'
        return httpx.Response(429, headers={"retry-after": "30"}, text=body)

    with pytest.raises(CloudLimit) as e:
        client_with(handler, GeminiClient).structured("s", [{"role": "user", "content": "x"}], Reply)
    assert e.value.retry_after_s == 86_400  # the writer caps it at the next daily reset


def test_gemini_reply_parsing_skips_thoughts():
    def handler(req: httpx.Request):
        body = json.loads(req.content)
        assert body["systemInstruction"]["parts"][0]["text"] == "s"
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        parts = [{"text": "thinking…", "thought": True}, {"text": '{"text": "ok"}'}]
        return httpx.Response(200, json={"candidates": [{"content": {"parts": parts}}],
                                         "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}})  # fmt: skip

    assert (
        client_with(handler, GeminiClient).structured("s", [{"role": "user", "content": "x"}], Reply).text
        == "ok"
    )


def test_auth_and_network_errors_are_llm_errors():
    def denied(req):
        return httpx.Response(401, text="bad")

    def down(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(CloudAuth):
        client_with(denied, GroqClient).structured("s", [{"role": "user", "content": "x"}], Reply)
    with pytest.raises(LLMError):
        client_with(down, GroqClient).structured("s", [{"role": "user", "content": "x"}], Reply)


def test_schema_refs_are_inlined_and_model_picked():
    class Inner(BaseModel):
        a: int

    class Outer(BaseModel):
        items: list[Inner]

    js = inline_refs(Outer.model_json_schema())
    assert "$defs" not in json.dumps(js) and js["properties"]["items"]["items"]["properties"]["a"]
    names = [
        "gemini-2.5-flash",
        "gemini-3.6-flash",
        "gemini-3.6-flash-lite",
        "gemini-3.8-flash-preview",
        "gemini-pro",
    ]
    assert pick_gemini_model(names) == "gemini-3.6-flash"


def test_a_busy_provider_is_paused_and_skipped(chain, settings):
    from src.llm_cloud import CloudTimeout

    llm, behaviour, _ = chain
    behaviour["gemini-9.0-flash"] = [CloudTimeout("Gemini: no answer")]
    assert ask(llm).startswith("openai/gpt-oss-120b")
    assert ai_writer.park_reason(settings.db_path, "gemini") == "not answering (busy)"
    assert ask(llm).startswith("openai/gpt-oss-120b")
    assert [r.provider for r in calls(settings)].count("gemini") == 1


def test_calls_keep_prompt_and_reply(chain, settings):
    llm, _, _ = chain
    ai_writer.save_config(settings.db_path, {"enabled": False})
    ask(llm)
    row = calls(settings)[-1]
    assert json.loads(row.request)["system"] == "sys" and "from mac" in row.response


def test_end_of_each_budget_is_kept_for_animation_plans(chain, settings):
    from src.render.anim import AnimationPlan

    llm, _, _ = chain
    settings.animation_reserve_requests = 2
    cfg = ai_writer.load_config(settings.db_path)
    cfg["providers"][0]["daily_requests"] = 20  # keeps back min(2, 20 // 10) = 2
    ai_writer.save_config(settings.db_path, {"providers": cfg["providers"]})
    for _ in range(18):
        ai_writer.record(settings.db_path, provider="gemini", requests=1)
    assert ask(llm).startswith("openai/gpt-oss-120b")  # writing stops at 18 of 20
    p = ai_writer.load_config(settings.db_path)["providers"][0]
    used = ai_writer.used_today(settings.db_path)["gemini"]
    assert llm._skip_reason(p, used, "s", [], "AnimationPlan") == ""
    assert "kept for animation" in llm._skip_reason(p, used, "s", [], "write")
    assert ai_writer.task_of(AnimationPlan) == ai_writer.RESERVED_TASK


def test_end_of_each_budget_is_kept_for_voice_fixes(chain, settings):
    llm, _, _ = chain
    settings.animation_reserve_requests = 2
    settings.voice_fix_reserve_requests = 4
    cfg = ai_writer.load_config(settings.db_path)
    cfg["providers"][0]["daily_requests"] = (
        20  # keeps back 2 for animation + min(4, 20 // 5) = 4 for voice fixes
    )
    ai_writer.save_config(settings.db_path, {"providers": cfg["providers"]})
    for _ in range(15):
        ai_writer.record(settings.db_path, provider="gemini", requests=1)
    p = ai_writer.load_config(settings.db_path)["providers"][0]
    used = ai_writer.used_today(settings.db_path)["gemini"]
    assert "voice fixes" in llm._skip_reason(p, used, "s", [], "write")  # writing stops at 14
    assert llm._skip_reason(p, used, "s", [], ai_writer.VOICE_FIX_TASK) == ""  # voice fixes go on to 18
    assert (
        ai_writer.task_of(__import__("src.agents.post_maker", fromlist=["Rephrased"]).Rephrased)
        == "voice fix"
    )
