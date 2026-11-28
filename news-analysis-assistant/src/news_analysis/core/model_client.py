"""Model client interface and default unavailable-provider adapter."""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
from time import perf_counter
from typing import Protocol

import httpx

from news_analysis.core.config import ModelConfig
from news_analysis.core.exceptions import (
    ModelUnavailableError,
    ProviderRateLimitError,
    ProviderTransientError,
)


@dataclass(frozen=True)
class ModelResponse:
    """Normalized response returned by any ModelClient implementation."""

    text: str
    provider: str
    model: str
    tokens: int | None = None
    cost: float | None = None
    latency_ms: float = 0.0


class ModelClient(Protocol):
    """Abstract interface for all LLM calls."""

    config: ModelConfig

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        """Execute a text generation call against the configured model."""
        ...


class UnavailableModelClient:
    """Fail-explicit adapter when the configured provider/model has no usable client.

    Never invents an API endpoint or substitutes a different model.
    """

    def __init__(self, config: ModelConfig, reason: str | None = None) -> None:
        self.config = config
        self._reason = reason or (
            f"No usable client is available in this environment for configured "
            f"provider '{config.provider}' and model '{config.model}' "
            f"(loaded from {config.config_path}). Update config/models.yaml or "
            f"configure a supported provider adapter."
        )

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        raise ModelUnavailableError(self._reason)


class DeepSeekModelClient:
    """Synchronous client for DeepSeek's official OpenAI-compatible chat API."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        self.config = config
        self._api_key = api_key

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        api_model = self.config.api_model or self.config.model
        base_url = (self.config.base_url or "https://api.deepseek.com").rstrip("/")
        started = perf_counter()
        try:
            response = httpx.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": api_model,
                    "messages": messages,
                    "temperature": temperature,
                    "thinking": {"type": "disabled"},
                    "stream": False,
                },
                timeout=90.0,
            )
            response.raise_for_status()
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError("DeepSeek returned an empty completion.")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 402:
                raise RuntimeError(
                    "DeepSeek reports insufficient account balance. Top up the API balance, then retry."
                ) from exc
            if exc.response.status_code == 401:
                raise RuntimeError(
                    "DeepSeek rejected the API key. Check the key in the backend .env file."
                ) from exc
            raise RuntimeError(
                f"DeepSeek API returned HTTP {exc.response.status_code}; check model access and API settings."
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Could not reach the DeepSeek API ({type(exc).__name__}).") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("DeepSeek API returned an invalid completion response.") from exc

        usage = payload.get("usage") or {}
        token_count = usage.get("total_tokens")
        return ModelResponse(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=token_count if isinstance(token_count, int) else None,
            latency_ms=(perf_counter() - started) * 1000,
        )


class OpenRouterModelClient:
    """Synchronous client for OpenRouter's OpenAI-compatible chat API."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        self.config = config
        self._api_key = api_key

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        api_model = self.config.api_model or self.config.model
        base_url = (self.config.base_url or "https://openrouter.ai/api/v1").rstrip("/")
        started = perf_counter()
        try:
            response = httpx.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": api_model,
                    "messages": messages,
                    "temperature": temperature,
                    "stream": False,
                },
                timeout=90.0,
            )
            response.raise_for_status()
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError("OpenRouter returned an empty completion.")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                raise RuntimeError(
                    "OpenRouter rejected the API key. Check OPENROUTER_API_KEY in the backend .env file."
                ) from exc
            if exc.response.status_code == 402:
                raise RuntimeError(
                    "OpenRouter could not serve this request. Confirm the selected model is a free :free variant and that your account is within its free limits."
                ) from exc
            if exc.response.status_code == 429:
                raise RuntimeError(
                    "OpenRouter free-model rate limit reached. Wait and retry, or try again tomorrow."
                ) from exc
            raise RuntimeError(
                f"OpenRouter API returned HTTP {exc.response.status_code}; check model access and API settings."
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Could not reach OpenRouter ({type(exc).__name__}).") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("OpenRouter API returned an invalid completion response.") from exc

        usage = payload.get("usage") or {}
        token_count = usage.get("total_tokens")
        return ModelResponse(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=token_count if isinstance(token_count, int) else None,
            latency_ms=(perf_counter() - started) * 1000,
        )


class ZaiModelClient:
    """Synchronous client for Z.ai's OpenAI-compatible chat completions API."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        self.config = config
        self._api_key = api_key

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        api_model = self.config.api_model or self.config.model
        base_url = (self.config.base_url or "https://api.z.ai/api/paas/v4").rstrip("/")
        started = perf_counter()
        try:
            response = httpx.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": api_model,
                    "messages": messages,
                    "temperature": temperature,
                    "thinking": {"type": "disabled"},
                    "stream": False,
                },
                timeout=90.0,
            )
            response.raise_for_status()
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError("Z.ai returned an empty completion.")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise RuntimeError(
                    "Z.ai rejected the API key or this key lacks GLM access. Check ZAI_API_KEY and the Z.ai API account."
                ) from exc
            if exc.response.status_code == 429:
                raise RuntimeError(
                    "Z.ai rate limit reached. Wait briefly and retry, or check the account's quota and billing."
                ) from exc
            raise RuntimeError(
                f"Z.ai API returned HTTP {exc.response.status_code}; check GLM model access and API settings."
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Could not reach the Z.ai API ({type(exc).__name__}).") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("Z.ai API returned an invalid completion response.") from exc

        usage = payload.get("usage") or {}
        token_count = usage.get("total_tokens")
        return ModelResponse(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=token_count if isinstance(token_count, int) else None,
            latency_ms=(perf_counter() - started) * 1000,
        )


class GeminiModelClient:
    """Synchronous client for Google's Gemini generateContent REST API."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        self.config = config
        self._api_key = api_key

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        api_model = self.config.api_model or self.config.model
        base_url = (self.config.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        started = perf_counter()
        try:
            response = httpx.post(
                f"{base_url}/models/{api_model}:generateContent",
                headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
                json=body,
                timeout=90.0,
            )
            response.raise_for_status()
            payload = response.json()
            parts = payload["candidates"][0]["content"]["parts"]
            text_parts = [part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
            text = "".join(text_parts)
            if not text.strip():
                raise RuntimeError("Gemini returned an empty completion.")
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            if status_code in (401, 403):
                raise RuntimeError(
                    "Google rejected the API key or this project lacks Gemini API access. Check GEMINI_API_KEY and the AI Studio project."
                ) from exc
            if status_code == 404:
                raise RuntimeError(
                    "Gemini could not access this model for the configured project. Confirm the model ID and that this project is eligible to use it."
                ) from exc
            if status_code == 429:
                raise ProviderRateLimitError(
                    "Gemini free-tier rate limit reached. Check the project's active limits in Google AI Studio and wait for quota to reset."
                ) from exc
            if status_code == 503:
                raise RuntimeError("Gemini is temporarily unavailable. Wait briefly and retry.") from exc
            raise RuntimeError(
                f"Gemini API returned HTTP {status_code}; check model access and API settings."
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Could not reach the Gemini API ({type(exc).__name__}).") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("Gemini API returned an invalid completion response.") from exc

        usage = payload.get("usageMetadata") or {}
        token_count = usage.get("totalTokenCount")
        return ModelResponse(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=token_count if isinstance(token_count, int) else None,
            latency_ms=(perf_counter() - started) * 1000,
        )


class OpenAICompatibleModelClient:
    """Adapter for Qwen Model Studio and Groq's OpenAI-compatible APIs."""

    def __init__(self, config: ModelConfig, api_key: str, key_name: str) -> None:
        self.config = config
        self._api_key = api_key
        self._key_name = key_name

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        started = perf_counter()
        try:
            response = httpx.post(
                f"{(self.config.base_url or '').rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.config.api_model or self.config.model,
                    "messages": messages,
                    "temperature": temperature,
                    "stream": False,
                },
                timeout=90.0,
            )
            response.raise_for_status()
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise RuntimeError(f"{self.config.provider} returned an empty completion.")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            label = "Alibaba Model Studio" if self.config.provider == "qwen" else "Groq"
            if status in (401, 403):
                raise RuntimeError(f"{label} rejected the API key. Check {self._key_name} in the backend .env file.") from exc
            if status == 429:
                raise ProviderRateLimitError(f"{label} rate limit reached for model '{self.config.model}'.") from exc
            if status >= 500:
                raise ProviderTransientError(f"{label} returned HTTP {status}; fallback may be used.") from exc
            raise RuntimeError(f"{label} API returned HTTP {status}; check model access and API settings.") from exc
        except httpx.HTTPError as exc:
            raise ProviderTransientError(f"Could not reach {self.config.provider} ({type(exc).__name__}); fallback may be used.") from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError(f"{self.config.provider} returned an invalid completion response.") from exc

        usage = payload.get("usage") or {}
        token_count = usage.get("total_tokens")
        return ModelResponse(
            text=text,
            provider=self.config.provider,
            model=self.config.model,
            tokens=token_count if isinstance(token_count, int) else None,
            latency_ms=(perf_counter() - started) * 1000,
        )


class FallbackModelClient:
    """Try the configured primary route, then its configured fallback on outage."""

    def __init__(self, primary: ModelClient, fallback: ModelClient) -> None:
        self.config = primary.config
        self._primary = primary
        self._fallback = fallback

    def generate(
        self,
        *,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.0,
    ) -> ModelResponse:
        started = perf_counter()
        try:
            return self._primary.generate(prompt=prompt, system_prompt=system_prompt, temperature=temperature)
        except (ModelUnavailableError, ProviderRateLimitError, ProviderTransientError) as primary_error:
            try:
                response = self._fallback.generate(prompt=prompt, system_prompt=system_prompt, temperature=temperature)
            except ModelUnavailableError as fallback_error:
                raise ModelUnavailableError(
                    f"Primary route failed ({primary_error}); fallback route is unavailable ({fallback_error})."
                ) from fallback_error
            return replace(response, latency_ms=(perf_counter() - started) * 1000)


def _build_provider_client(config: ModelConfig, api_key: str | None = None) -> ModelClient:
    """Build one provider adapter with its explicit environment credential."""
    if config.provider in {"qwen", "groq"}:
        key_name = "DASHSCOPE_API_KEY" if config.provider == "qwen" else "GROQ_API_KEY"
        key = api_key or os.environ.get(key_name)
        if key:
            return OpenAICompatibleModelClient(config, key, key_name)
        return UnavailableModelClient(
            config,
            f"{key_name} is missing for configured model '{config.model}'. Add it to the backend project's .env file and restart the API.",
        )
    if config.provider == "deepseek":
        key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if key:
            return DeepSeekModelClient(config, key)
        return UnavailableModelClient(
            config,
            f"DEEPSEEK_API_KEY is missing for configured model '{config.model}'. "
            "Add it to the backend project's .env file and restart the API.",
        )
    if config.provider == "openrouter":
        key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if key:
            return OpenRouterModelClient(config, key)
        return UnavailableModelClient(
            config,
            f"OPENROUTER_API_KEY is missing for configured model '{config.model}'. "
            "Add your OpenRouter API key to the backend project's .env file and restart the API.",
        )
    if config.provider == "zai":
        key = api_key or os.environ.get("ZAI_API_KEY")
        if key:
            return ZaiModelClient(config, key)
        return UnavailableModelClient(
            config,
            f"ZAI_API_KEY is missing for configured model '{config.model}'. "
            "Add your Z.ai API key to the backend project's .env file and restart the API.",
        )
    if config.provider == "google":
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if key:
            return GeminiModelClient(config, key)
        return UnavailableModelClient(
            config,
            f"GEMINI_API_KEY is missing for configured model '{config.model}'. "
            "Add your Google AI Studio API key to the backend project's .env file and restart the API.",
        )
    return UnavailableModelClient(config)


def build_model_client(
    config: ModelConfig,
    *,
    api_key: str | None = None,
    fallback_api_key: str | None = None,
) -> ModelClient:
    """Build configured primary and fallback clients without hardcoded call sites."""
    primary = _build_provider_client(config, api_key)
    if not config.fallback_provider or not config.fallback_model:
        return primary

    fallback_config = ModelConfig(
        provider=config.fallback_provider,
        model=config.fallback_model,
        api_model=config.fallback_api_model,
        base_url=config.fallback_base_url,
        config_path=config.config_path,
    )
    fallback = _build_provider_client(fallback_config, fallback_api_key)
    if isinstance(primary, UnavailableModelClient) and isinstance(fallback, UnavailableModelClient):
        return UnavailableModelClient(
            config,
            f"Primary and fallback model routes are unavailable. {primary._reason} {fallback._reason}",
        )
    return FallbackModelClient(primary, fallback)
