"""Structured-output calls to Claude or to an OpenAI-compatible endpoint."""

import json
import os
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-haiku-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_TIMEOUT_S = 180.0


class ExtractionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class StructuredLLM(Protocol):
    model: str

    def parse(self, system: str, user: str, schema: type[T], effort: str = "medium") -> T: ...


class ClaudeLLM:
    """Claude through the Anthropic SDK, with typed output.

    A server-side fallback is enabled, so a request the model declines on policy
    grounds is re-run on a fallback model inside the same call.
    """

    def __init__(self, model: str = DEFAULT_MODEL, timeout_s: float = 180.0):
        import anthropic

        self.model = model
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(timeout=timeout_s, max_retries=2)

    def parse(self, system: str, user: str, schema: type[T], effort: str = "medium") -> T:
        anthropic = self._anthropic
        try:
            response = self._client.beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except TypeError as exc:
            # Raised by the SDK before any request when no credential can be found.
            if "authentication" not in str(exc):
                raise
            raise ExtractionError(
                "llm_not_configured",
                "No Anthropic credentials. Set ANTHROPIC_API_KEY, or CLAIMS_BASE_URL and "
                "CLAIMS_MODEL, or run with --units-only.",
            ) from exc
        except anthropic.AuthenticationError as exc:
            raise ExtractionError("llm_auth_failed", "The Anthropic API key was rejected.") from exc
        except anthropic.RateLimitError as exc:
            raise ExtractionError("llm_rate_limited", "The Anthropic rate limit was hit.") from exc
        except anthropic.APIStatusError as exc:
            raise ExtractionError("llm_api_error", f"Anthropic API error: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ExtractionError("llm_connection_failed", "Could not reach Anthropic.") from exc

        if response.stop_reason == "refusal":
            raise ExtractionError("llm_refused", "The model declined this request.")
        if response.stop_reason == "max_tokens" or response.parsed_output is None:
            raise ExtractionError("llm_incomplete", "The model returned an incomplete answer.")
        return response.parsed_output


def _parse_json(text: str, schema: type[T]) -> T:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ExtractionError("llm_invalid_output", "The model did not return JSON.")
    try:
        return schema.model_validate_json(text[start : end + 1])
    except ValidationError as exc:
        raise ExtractionError(
            "llm_invalid_output", "The model's JSON did not match the expected format."
        ) from exc


class OpenAICompatibleLLM:
    """Any OpenAI-compatible server (Mistral, Ollama, OpenRouter, Gemini...)."""

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None,
        timeout_s: float = 180.0,
        reasoning_effort: str | None = None,
    ):
        import openai

        self.model = model
        self.reasoning_effort = reasoning_effort
        self._openai = openai
        self._client = openai.OpenAI(
            # Local servers such as Ollama need a value here but ignore it.
            base_url=base_url, api_key=api_key or "not-needed", timeout=timeout_s, max_retries=1
        )

    def parse(self, system: str, user: str, schema: type[T], effort: str = "medium") -> T:
        openai = self._openai
        shape = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        request = {
            "model": self.model,
            "messages": [
                {"role": "system",
                 "content": f"{system}\n\nReply with only a JSON object matching this schema:\n{shape}"},
                {"role": "user", "content": user},
            ],
        }
        if self.reasoning_effort:
            request["reasoning_effort"] = self.reasoning_effort
        use_json_mode = True
        for attempt in range(2):  # smaller models occasionally return malformed JSON
            try:
                try:
                    extra = {"response_format": {"type": "json_object"}} if use_json_mode else {}
                    response = self._client.chat.completions.create(**request, **extra)
                except openai.APIStatusError as exc:
                    if not use_json_mode or exc.status_code not in {400, 422, 501}:
                        raise
                    use_json_mode = False
                    response = self._client.chat.completions.create(**request)
            except openai.AuthenticationError as exc:
                raise ExtractionError("llm_auth_failed", "The API key was rejected.") from exc
            except openai.RateLimitError as exc:
                raise ExtractionError("llm_rate_limited", "The rate limit was hit.") from exc
            except openai.APIStatusError as exc:
                raise ExtractionError("llm_api_error", f"API error: {exc.message}") from exc
            except openai.APITimeoutError as exc:
                raise ExtractionError(
                    "llm_timeout", "The model timed out. Raise CLAIMS_TIMEOUT_S."
                ) from exc
            except openai.APIConnectionError as exc:
                raise ExtractionError("llm_connection_failed", "Could not reach the endpoint.") from exc

            if not response.choices or response.choices[0].finish_reason == "length":
                raise ExtractionError("llm_incomplete", "The model returned an incomplete answer.")
            try:
                return _parse_json(response.choices[0].message.content or "", schema)
            except ExtractionError:
                if attempt == 1:
                    raise
        raise ExtractionError("llm_invalid_output", "The model did not return valid JSON.")


def _timeout_from_env() -> float:
    value = os.environ.get("CLAIMS_TIMEOUT_S", "").strip()
    if not value:
        return DEFAULT_TIMEOUT_S
    if not value.isdigit() or int(value) < 1:
        raise ExtractionError("llm_bad_config", "CLAIMS_TIMEOUT_S must be a positive number.")
    return float(value)


def llm_from_env() -> StructuredLLM:
    """CLAIMS_BASE_URL selects an OpenAI-compatible server; otherwise Claude is used."""
    model = os.environ.get("CLAIMS_MODEL", "").strip()
    base_url = os.environ.get("CLAIMS_BASE_URL", "").strip()
    timeout_s = _timeout_from_env()
    if base_url:
        if not model:
            raise ExtractionError("llm_bad_config", "Set CLAIMS_MODEL when CLAIMS_BASE_URL is set.")
        return OpenAICompatibleLLM(
            model,
            base_url,
            os.environ.get("CLAIMS_API_KEY", "").strip(),
            timeout_s=timeout_s,
            reasoning_effort=os.environ.get("CLAIMS_REASONING_EFFORT", "").strip() or None,
        )
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise ExtractionError(
            "llm_not_configured",
            "No model is set up. Set ANTHROPIC_API_KEY, or CLAIMS_BASE_URL and CLAIMS_MODEL "
            "(see .env.example), or run with --units-only.",
        )
    return ClaudeLLM(model or DEFAULT_MODEL, timeout_s=timeout_s)
