"""The agents' brain: a local Ollama model returning schema-validated Pydantic objects.

Ollama constrains generation to the JSON schema; Pydantic then validates it. If a
small model still produces something invalid, the error goes back to it for a fix.
"""

import logging
import subprocess
import time
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

FIX_ATTEMPTS = 2
# Small models in JSON mode can get stuck emitting whitespace forever; cap every reply and
# give each request a deadline. A truncated reply fails validation and is retried.
MAX_OUTPUT_TOKENS = 3072
CONTEXT_TOKENS = 8192  # Ollama's default is 4096, too small for long-video chapters + reviews
REQUEST_TIMEOUT_S = 240
UNLOAD_WAIT_S = 45  # how long a model may take to leave memory before its runner is ended
log = logging.getLogger(__name__)
# Models with a "thinking" mode: turned off — it slows replies and can leak into the JSON.
THINKING_MODELS = ("qwen3", "deepseek-r1", "gpt-oss", "magistral", "gemma4")


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def structured[T: BaseModel](
        self, system: str, messages: list[dict], schema: type[T], temperature: float | None = None
    ) -> T: ...

    def unload(self) -> None: ...


class OllamaLLM:
    def __init__(
        self,
        model: str,
        host: str,
        temperature: float = 0.7,
        client: Any | None = None,
        max_loaded_gb: float = 0.0,
        idle_minutes: float = 10.0,
    ):
        import ollama

        self.model = model
        self.temperature = temperature
        # Ollama's MLX runner keeps growing (gemma4:12b: 7.7 GB fresh, +~0.6 GB per request, 16 GB after
        # a few hours) and never gives it back; past this size the model is reloaded fresh. 0 = never.
        self.max_loaded_gb = max_loaded_gb
        self.keep_alive = f"{max(0.0, idle_minutes):g}m"  # Ollama unloads the model after this idle time
        self.client = client or ollama.Client(host=host, timeout=REQUEST_TIMEOUT_S)

    def structured[T: BaseModel](
        self, system: str, messages: list[dict], schema: type[T], temperature: float | None = None
    ) -> T:
        convo = [{"role": "system", "content": system}, *messages]
        for attempt in range(FIX_ATTEMPTS + 1):
            try:
                resp = self.client.chat(
                    model=self.model,
                    messages=convo,
                    format=schema.model_json_schema(),
                    options={
                        "temperature": self.temperature if temperature is None else temperature,
                        "num_predict": MAX_OUTPUT_TOKENS,
                        "num_ctx": CONTEXT_TOKENS,
                        "repeat_penalty": 1.1,
                    },
                    keep_alive=self.keep_alive,
                    **({"think": False} if self.model.startswith(THINKING_MODELS) else {}),
                )
            except Exception as e:  # timeout, Ollama not running, model not pulled
                raise LLMError(f"{self.model} request failed: {type(e).__name__}: {e}") from e
            content = resp.message.content or ""
            self._trim()
            try:
                return schema.model_validate_json(content)
            except ValidationError as e:
                content = content.strip()[:4000]  # don't feed a runaway reply back in full
                if attempt == FIX_ATTEMPTS:
                    raise LLMError(f"{self.model} returned invalid {schema.__name__}: {e}") from e
                convo += [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"That JSON is invalid:\n{e}\nReturn the corrected JSON."},
                ]
        raise AssertionError("unreachable")

    def unload(self, wait_s: float = UNLOAD_WAIT_S) -> None:
        """Free the model's memory before the MLX voice / video models load (16 GB Mac) — and make sure
        it is gone: Ollama's MLX runner can hang in "Stopping…" under memory pressure, holding ~8 GB while
        the voice models swap. If it is still loaded after `wait_s`, that one runner process is ended
        (Ollama starts a fresh one on the next request)."""
        try:
            self.client.generate(model=self.model, prompt="", keep_alive=0)
        except Exception as e:
            log.warning("unloading %s: %s", self.model, e)
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if not self._loaded():
                return
            time.sleep(1)
        if self._loaded():
            log.warning("%s still loaded after %.0fs — ending its stuck runner", self.model, wait_s)
            subprocess.run(["pkill", "-f", f"ollama runner --model {self.model}( |$)"], check=False)

    def _trim(self) -> None:
        """Reload the model fresh once it has grown past max_loaded_gb (see __init__)."""
        if self.max_loaded_gb <= 0:
            return
        size = self._loaded_size()
        if size is not None and size > self.max_loaded_gb * 1e9:
            log.info("%s grew to %.1f GB in memory: reloading it fresh", self.model, size / 1e9)
            self.unload()

    def _loaded_size(self) -> float | None:
        """Bytes this model takes in memory now (None = not loaded / unknown)."""
        try:
            running = self.client.ps()
        except Exception:
            return None
        models = getattr(running, "models", None) or (
            running.get("models", []) if isinstance(running, dict) else []
        )
        for m in models:
            get = m.get if isinstance(m, dict) else lambda k, m=m: getattr(m, k, None)
            if self.model in (get("model"), get("name")):
                return float(get("size") or 0) or None
        return None

    def _loaded(self) -> bool:
        try:
            running = self.client.ps()
        except Exception:
            return False
        models = getattr(running, "models", None) or (
            running.get("models", []) if isinstance(running, dict) else []
        )
        names = {getattr(m, "model", None) or getattr(m, "name", None) or (m.get("model") if isinstance(m, dict) else None)
                 for m in models}  # fmt: skip
        return self.model in names


class MlxTunedLLM:
    """Your fine-tuned writer (base + LoRA adapter) served in-process with MLX. JSON isn't grammar-
    constrained here, so every reply is validated and fixed like Ollama's."""

    def __init__(self, base: str, adapter: str):
        self.base, self.adapter = base, adapter
        self._model = None

    def structured[T: BaseModel](
        self, system: str, messages: list[dict], schema: type[T], temperature: float | None = None
    ) -> T:
        import json

        from mlx_lm import generate, load
        from mlx_lm.sample_utils import make_sampler

        from src.finetune import _strip_fences

        if self._model is None:
            self._model = load(self.base, adapter_path=self.adapter)
        model, tok = self._model
        hint = f"\n\nAnswer with JSON only, matching this schema: {json.dumps(schema.model_json_schema())}"
        convo = [{"role": "system", "content": system}, *messages]
        convo[-1] = {**convo[-1], "content": convo[-1]["content"] + hint}
        for attempt in range(FIX_ATTEMPTS + 1):
            prompt = tok.apply_chat_template(
                convo, add_generation_prompt=True, tokenize=False, enable_thinking=False
            )
            text = generate(model, tok, prompt=prompt, max_tokens=MAX_OUTPUT_TOKENS, verbose=False,
                            sampler=make_sampler(temp=0.7 if temperature is None else temperature))  # fmt: skip
            try:
                return schema.model_validate_json(_strip_fences(text))
            except ValidationError as e:
                if attempt == FIX_ATTEMPTS:
                    raise LLMError(f"tuned model returned invalid {schema.__name__}: {e}") from e
                convo += [
                    {"role": "assistant", "content": text[:4000]},
                    {
                        "role": "user",
                        "content": f"That JSON is invalid:\n{e}\nReturn the corrected JSON only.",
                    },
                ]
        raise AssertionError("unreachable")

    def unload(self) -> None:
        self._model = None


class RoutedLLM:
    """Writing steps the tuned model was trained on go to it; everything else (and any failure) to Ollama."""

    def __init__(self, base: OllamaLLM, tuned: MlxTunedLLM, kinds: set[str]):
        self.base, self.tuned, self.kinds = base, tuned, kinds

    def structured(self, system, messages, schema, temperature=None):
        if schema.__name__ in self.kinds:
            try:
                return self.tuned.structured(system, messages, schema, temperature)
            except LLMError:
                pass  # fall back to the base model for this step
        return self.base.structured(system, messages, schema, temperature)

    def unload(self) -> None:
        self.base.unload()
        self.tuned.unload()


def get_mac_llm(settings) -> "OllamaLLM | RoutedLLM":
    base = OllamaLLM(
        settings.ollama_model,
        settings.ollama_host,
        settings.ollama_temperature,
        max_loaded_gb=settings.ollama_max_loaded_gb,
        idle_minutes=settings.ollama_idle_minutes,
    )
    from src.finetune import TRAINED_KINDS, active_adapter

    adapter = active_adapter(settings)
    if adapter is None:
        return base
    return RoutedLLM(base, MlxTunedLLM(settings.finetune_base_model, str(adapter)), set(TRAINED_KINDS))


def get_llm(settings) -> LLM:
    """Cloud writers first when switched on in the portal (AI writer page), this Mac's model as the fallback.
    The on/off and order are read for every call, so the chain is used even while the writer is off."""
    from src.ai_writer import ChainLLM

    return ChainLLM(settings, get_mac_llm(settings))
