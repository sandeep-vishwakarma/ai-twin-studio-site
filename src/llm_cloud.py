"""Cloud writers: Google Gemini and Groq over their HTTP APIs (httpx, no extra SDKs).

Each client turns (system, messages, JSON schema) into one JSON reply and reports the tokens used. The
`structured` helper validates the reply with Pydantic and sends errors back for a fix, like OllamaLLM.

Only the prompt text goes out (system prompt, topic, public source excerpts, the script). Keys travel in
request headers, never in URLs.
"""

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from src.llm import FIX_ATTEMPTS, LLMError

TIMEOUT_S = 90
MAX_OUTPUT_TOKENS = 8192  # cloud models have room; Gemini counts its "thinking" in this too
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1"
DAILY_LIMIT_S = 86_400  # capped at the next daily reset by the AI writer


class CloudLimit(LLMError):
    """The provider refused because a rate or daily limit was reached (HTTP 429)."""

    def __init__(self, msg: str, retry_after_s: float | None = None):
        super().__init__(msg)
        self.retry_after_s = retry_after_s


class CloudAuth(LLMError):
    """The key is missing, wrong or not allowed (401/403)."""


class CloudError(LLMError):
    """Anything else: network, timeout, server error, invalid output after the fix attempts."""


class CloudTimeout(CloudError):
    """No answer in time (the model is overloaded) — worth pausing the provider for a while."""


@dataclass
class Usage:
    requests: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    notes: list[str] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)  # raw reply of each attempt


def inline_refs(schema: dict) -> dict:
    """Pydantic puts nested models under $defs and points at them with $ref; some APIs want them inline."""
    defs = schema.get("$defs", {})

    def walk(node: Any, depth: int = 0) -> Any:
        if depth > 20:
            return {}
        if isinstance(node, dict):
            if "$ref" in node:
                target = defs.get(node["$ref"].split("/")[-1], {})
                return walk(copy.deepcopy(target), depth + 1)
            return {k: walk(v, depth) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v, depth) for v in node]
        return node

    return walk(schema)


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def _raise_for(resp: httpx.Response, who: str) -> None:
    if resp.status_code < 400:
        return
    text = re.sub(r"\s+", " ", resp.text[:1500])
    if resp.status_code == 429:
        # a *daily* quota (Gemini: "GenerateRequestsPerDay…") won't come back in a minute: park the provider
        # until the daily reset instead of re-trying it (and logging a failure) on every cycle
        daily = bool(re.search(r"PerDay|per day", text, re.IGNORECASE))
        raise CloudLimit(f"{who}: limit reached ({text})", DAILY_LIMIT_S if daily else _retry_after(resp))
    if resp.status_code == 503:
        raise CloudTimeout(f"{who}: overloaded (503)")
    if resp.status_code in (401, 403):
        raise CloudAuth(f"{who}: key rejected ({resp.status_code})")
    raise CloudError(f"{who}: HTTP {resp.status_code} {text}")


def _strip_fences(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    return m.group(1) if m else text


class _Cloud:
    name = "cloud"

    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None):
        self.api_key, self.model = api_key, model
        self.http = client or httpx.Client(timeout=TIMEOUT_S)

    def _chat(self, system: str, convo: list[dict], schema: dict, temperature: float) -> tuple[str, int, int]:
        raise NotImplementedError

    def structured[T: BaseModel](
        self,
        system: str,
        messages: list[dict],
        schema: type[T],
        temperature: float = 0.7,
        usage: Usage | None = None,
    ) -> T:
        usage = usage if usage is not None else Usage()
        if not self.api_key:
            raise CloudAuth(f"{self.name}: no API key in .env")
        js = inline_refs(schema.model_json_schema())
        hint = f"\n\nReply with JSON only, matching this JSON schema:\n{json.dumps(js, ensure_ascii=False)}"
        convo = [dict(m) for m in messages]
        convo[-1] = {**convo[-1], "content": str(convo[-1]["content"]) + hint}
        for attempt in range(FIX_ATTEMPTS + 1):
            try:
                text, tin, tout = self._chat(system, convo, js, temperature)
            except httpx.TimeoutException as e:
                raise CloudTimeout(f"{self.name} {self.model}: no answer within {TIMEOUT_S}s") from e
            except httpx.HTTPError as e:
                raise CloudError(f"{self.name}: network error {type(e).__name__}") from e
            usage.requests += 1
            usage.replies.append(text)
            usage.tokens_in += tin
            usage.tokens_out += tout
            try:
                return schema.model_validate_json(_strip_fences(text))
            except ValidationError as e:
                if attempt == FIX_ATTEMPTS:
                    raise CloudError(
                        f"{self.name}: invalid {schema.__name__} after {attempt + 1} tries"
                    ) from e
                usage.notes.append(f"fixing invalid JSON (try {attempt + 2})")
                convo += [
                    {"role": "assistant", "content": text[:4000]},
                    {
                        "role": "user",
                        "content": f"That JSON is invalid:\n{e}\nReturn the corrected JSON only.",
                    },
                ]
        raise AssertionError("unreachable")


class GeminiClient(_Cloud):
    name = "Gemini"

    def _chat(self, system, convo, schema, temperature):
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [
                {
                    "role": "model" if m["role"] == "assistant" else "user",
                    "parts": [{"text": str(m["content"])}],
                }
                for m in convo
                if m["role"] != "system"
            ],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": MAX_OUTPUT_TOKENS,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        url = f"{GEMINI_URL}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key}
        resp = self.http.post(url, json=body, headers=headers)
        if (
            resp.status_code == 400 and "responseJsonSchema" in resp.text
        ):  # older model: schema in prompt only
            body["generationConfig"].pop("responseJsonSchema")
            resp = self.http.post(url, json=body, headers=headers)
        _raise_for(resp, self.name)
        data = resp.json()
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no answer")
            raise CloudError(f"{self.name}: {reason}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        meta = data.get("usageMetadata") or {}
        tout = int(meta.get("candidatesTokenCount", 0)) + int(meta.get("thoughtsTokenCount", 0))
        return text, int(meta.get("promptTokenCount", 0)), tout

    def list_models(self) -> list[str]:
        """Text models this key may call with generateContent (for the portal's model menu)."""
        resp = self.http.get(
            f"{GEMINI_URL}/models", headers={"x-goog-api-key": self.api_key}, params={"pageSize": 200}
        )
        _raise_for(resp, self.name)
        names = []
        for m in resp.json().get("models", []):
            name = m.get("name", "").removeprefix("models/")
            if "generateContent" in m.get("supportedGenerationMethods", []) and not re.search(
                r"image|tts|audio|live|embed|vision|learnlm|aqa", name
            ):
                names.append(name)
        return names


def pick_gemini_model(names: list[str]) -> str:
    """Prefer the newest stable 'flash' model (fast, generous free tier); else the first text model."""
    flash = [n for n in names if "flash" in n and "lite" not in n and "preview" not in n and "exp" not in n]
    pool = flash or [n for n in names if "flash" in n] or names
    if not pool:
        return ""

    def version(n: str) -> tuple:
        nums = re.findall(r"\d+(?:\.\d+)?", n)
        return tuple(float(x) for x in nums[:2]) or (0.0,)

    return max(pool, key=version)


class GroqClient(_Cloud):
    name = "Groq"

    def _chat(self, system, convo, schema, temperature):
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *convo],
            "temperature": temperature,
            "max_completion_tokens": MAX_OUTPUT_TOKENS,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": schema, "strict": False},
            },
        }
        if "gpt-oss" in self.model:
            body["reasoning_effort"] = "low"  # it's a reasoning model; low keeps replies fast and cheap
        url = f"{GROQ_URL}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        resp = self.http.post(url, json=body, headers=headers)
        if resp.status_code == 400 and ("json_schema" in resp.text or "reasoning" in resp.text):
            body["response_format"] = {"type": "json_object"}
            body.pop("reasoning_effort", None)
            resp = self.http.post(url, json=body, headers=headers)
        _raise_for(resp, self.name)
        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
