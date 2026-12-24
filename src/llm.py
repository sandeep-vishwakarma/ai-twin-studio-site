"""The agents' brain: a local Ollama model returning schema-validated Pydantic objects.

Ollama constrains generation to the JSON schema; Pydantic then validates it. If a
small model still produces something invalid, the error goes back to it for a fix.
"""

from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

FIX_ATTEMPTS = 2
# Small models in JSON mode can get stuck emitting whitespace forever; cap every reply and
# give each request a deadline. A truncated reply fails validation and is retried.
MAX_OUTPUT_TOKENS = 3072
CONTEXT_TOKENS = 8192  # Ollama's default is 4096, too small for long-video chapters + reviews
REQUEST_TIMEOUT_S = 240


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def structured[T: BaseModel](
        self, system: str, messages: list[dict], schema: type[T], temperature: float | None = None
    ) -> T: ...

    def unload(self) -> None: ...


class OllamaLLM:
    def __init__(self, model: str, host: str, temperature: float = 0.7, client: Any | None = None):
        import ollama

        self.model = model
        self.temperature = temperature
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
                    keep_alive="10m",
                )
            except Exception as e:  # timeout, Ollama not running, model not pulled
                raise LLMError(f"{self.model} request failed: {type(e).__name__}: {e}") from e
            content = resp.message.content or ""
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

    def unload(self) -> None:
        """Free the model's memory before the MLX voice / video models load (16 GB Mac)."""
        self.client.generate(model=self.model, prompt="", keep_alive=0)


def get_llm(settings) -> OllamaLLM:
    return OllamaLLM(settings.ollama_model, settings.ollama_host, settings.ollama_temperature)
