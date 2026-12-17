"""Official google-genai SDK client wrapper with capability map, retries, circuit breaker, and usage logging."""

from __future__ import annotations

import json
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any, Callable, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from extraction_core.tokens import (
    BudgetExceededError,
    check_budget,
    compute_max_output_tokens,
    record_usage,
)

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Capability map: newer Gemini models may deprecate temperature/top_p/top_k.
MODEL_CAPABILITIES: dict[str, set[str]] = {
    "gemini-3.8-flash": {"response_mime_type", "response_schema", "max_output_tokens", "media_resolution"},
    "gemini-3.5-flash-lite": {"response_mime_type", "response_schema", "max_output_tokens"},
    "gemini-3.1-pro-preview": {"response_mime_type", "response_schema", "max_output_tokens", "media_resolution"},
}

QUOTA_ROTATE_SUBSTRINGS = ("429", "resource_exhausted", "quota", "401", "unauthenticated")

RETRYABLE_SUBSTRINGS = (
    "429", "500", "502", "503", "504",
    "timeout", "timed out", "temporarily unavailable",
    "disconnected", "remoteprotocolerror", "connection reset",
)


class CircuitBreakerOpenError(RuntimeError):
    """Raised when consecutive Gemini failures exceed the circuit breaker threshold."""


class GeminiCancelledError(RuntimeError):
    """Raised when cooperative cancellation is triggered during retry backoff."""


def format_friendly_extraction_error(exc: Exception | str) -> str:
    """Translate raw Gemini/token/network exceptions into clear, actionable user messages."""
    raw = str(exc) or type(exc).__name__
    low = raw.lower()

    if isinstance(exc, BudgetExceededError) or "budget" in low or "token cap" in low:
        return "Token budget limit reached. Partial results are saved where available — please try again later or increase your token cap in .env."
    if any(k in low for k in ("api_key_invalid", "expired", "unauthenticated", "permission_denied", "401", "403", "invalid api key")):
        return "Your Gemini API key or token has expired or is invalid. Please try again later after updating GEMINI_API_KEY in .env."
    if any(k in low for k in ("429", "resource_exhausted", "quota", "rate limit")):
        return "AI token quota is temporarily exhausted. Please try again later (or add backup keys in GEMINI_API_KEYS)."
    if any(k in low for k in ("503", "504", "unavailable", "deadline_exceeded", "timeout", "timed out")):
        return "The AI service is temporarily busy or timed out. Please try again later."
    if any(k in low for k in ("getaddrinfo", "connection", "network", "dns", "ssl")):
        return "Unable to connect to the AI service. Please check your internet connection and try again later."
    if isinstance(exc, CircuitBreakerOpenError) or "circuit breaker" in low:
        return "AI extraction is temporarily paused due to repeated service errors. Please try again later."
    return f"Extraction could not be completed: {raw}. Please try again later."


class GeminiClient:
    """The ONLY module in the codebase that calls the Gemini API."""

    def __init__(self, settings: Settings | None = None, api_key: str | None = None):
        self.settings = settings or get_settings()
        primary = api_key if api_key is not None else self.settings.gemini_api_key
        extras = [k.strip() for k in self.settings.gemini_api_keys.split(",") if k.strip()] if api_key is None else []
        self._api_keys: list[str] = list(dict.fromkeys([k for k in [primary, *extras] if k]))
        self._key_index = 0
        self._timeout_ms = max(10_000, self.settings.per_chunk_timeout_seconds * 1000)
        self._client = (
            genai.Client(api_key=self._api_keys[0], http_options=types.HttpOptions(timeout=self._timeout_ms))
            if self._api_keys
            else None
        )
        self._consecutive_failures = 0
        self._circuit_limit = 3

    def _rotate_key(self) -> bool:
        """Switch to the next backup Gemini API key if available. Returns True if rotated."""
        if self._key_index + 1 < len(self._api_keys):
            self._key_index += 1
            next_key = self._api_keys[self._key_index]
            logger.warning("Rotating Gemini API key to backup key #%d", self._key_index + 1)
            self._client = genai.Client(
                api_key=next_key,
                http_options=types.HttpOptions(timeout=self._timeout_ms),
            )
            return True
        return False

    def verify_models_at_startup(self) -> list[str]:
        """Call models.list() and log warnings if any configured model ID is missing."""
        if self._client is None:
            logger.warning("GEMINI_API_KEY not configured; skipping startup model verification.")
            return []
        try:
            available = {m.name.replace("models/", "") for m in self._client.models.list()}
        except Exception as exc:
            logger.warning("Could not verify Gemini models at startup: %s", exc)
            return []

        configured = [
            self.settings.model_primary,
            self.settings.model_cheap,
            self.settings.embedding_model,
        ]
        if self.settings.enable_escalation:
            configured.append(self.settings.model_escalate)

        missing = [m for m in configured if m and m not in available]
        for m in missing:
            logger.warning("Configured Gemini model '%s' was not found in models.list().", m)
        return missing

    def _build_config(
        self,
        model: str,
        response_schema: type[BaseModel],
        expected_lines: int = 40,
        media_resolution: str | None = None,
    ) -> types.GenerateContentConfig:
        caps = MODEL_CAPABILITIES.get(
            model,
            {"response_mime_type", "response_schema", "max_output_tokens"},
        )
        kwargs: dict[str, Any] = {}
        if "response_mime_type" in caps:
            kwargs["response_mime_type"] = "application/json"
        if "response_schema" in caps:
            kwargs["response_schema"] = response_schema
        if "max_output_tokens" in caps:
            kwargs["max_output_tokens"] = compute_max_output_tokens(expected_lines)
        if ("flash" in model and "lite" not in model) and hasattr(types, "ThinkingConfig"):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        if media_resolution and "media_resolution" in caps and hasattr(types, "MediaResolution"):
            kwargs["media_resolution"] = media_resolution
        return types.GenerateContentConfig(**kwargs)

    def generate_structured(
        self,
        *,
        model: str,
        prompt: str,
        response_schema: type[T],
        image_bytes: bytes | None = None,
        image_mime: str = "image/jpeg",
        expected_lines: int = 40,
        session: Session | None = None,
        job_id: str | None = None,
        client_id: int | None = None,
        image_hash: str | None = None,
        chunk_no: int = 1,
        cancel_check: Callable[[], bool] | None = None,
        timeout_seconds: int | None = None,
    ) -> tuple[T, dict[str, Any]]:
        """Call Gemini with structured JSON output, per-chunk timeout, retries, and usage logging."""
        if self._consecutive_failures >= self._circuit_limit:
            raise CircuitBreakerOpenError("Gemini circuit breaker open after repeated failures.")

        budget = check_budget(session, job_id=job_id, client_id=client_id, settings=self.settings)
        if budget.exceeded:
            raise BudgetExceededError(budget.warning or "Token budget exceeded")

        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY is not set; cannot call Gemini.")

        contents: list[Any] = []
        if image_bytes is not None:
            # Image part MUST come FIRST, then text
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime))
        contents.append(prompt)

        config = self._build_config(model=model, response_schema=response_schema, expected_lines=expected_lines)
        timeout = timeout_seconds or self.settings.per_chunk_timeout_seconds

        last_err: Exception | None = None
        max_attempts = 3 + max(0, len(self._api_keys) - 1)
        for attempt in range(1, max_attempts + 1):
            if cancel_check and cancel_check():
                raise GeminiCancelledError("Extraction cancelled before Gemini call")

            t0 = time.perf_counter()
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                fut = pool.submit(
                    self._client.models.generate_content,
                    model=model,
                    contents=contents,
                    config=config,
                )
                resp = fut.result(timeout=timeout)
                pool.shutdown(wait=False)

                latency_ms = int((time.perf_counter() - t0) * 1000)
                usage = getattr(resp, "usage_metadata", None)
                prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                output_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                thinking_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)

                raw_text = getattr(resp, "text", "") or ""
                parsed = response_schema.model_validate_json(raw_text)

                cost = record_usage(
                    session,
                    job_id=job_id,
                    image_hash=image_hash,
                    chunk_no=chunk_no,
                    model=model,
                    prompt_tokens=prompt_tok,
                    output_tokens=output_tok,
                    thinking_tokens=thinking_tok,
                    latency_ms=latency_ms,
                    status="ok",
                )
                self._consecutive_failures = 0
                return parsed, {
                    "prompt_tokens": prompt_tok,
                    "output_tokens": output_tok,
                    "thinking_tokens": thinking_tok,
                    "cost": cost,
                    "latency_ms": latency_ms,
                    "raw_json": raw_text,
                }
            except (FuturesTimeoutError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
                pool.shutdown(wait=False, cancel_futures=True)
                last_err = exc
                status = "timeout" if isinstance(exc, (FuturesTimeoutError, TimeoutError)) else "json_error"
            except Exception as exc:
                pool.shutdown(wait=False, cancel_futures=True)
                last_err = exc
                msg = str(exc).lower()
                if any(q in msg for q in QUOTA_ROTATE_SUBSTRINGS) and self._rotate_key():
                    status = "key_rotated"
                    record_usage(
                        session,
                        job_id=job_id,
                        image_hash=image_hash,
                        chunk_no=chunk_no,
                        model=model,
                        prompt_tokens=0,
                        output_tokens=0,
                        thinking_tokens=0,
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        status=status,
                    )
                    continue
                if not any(code in msg for code in RETRYABLE_SUBSTRINGS):
                    record_usage(
                        session,
                        job_id=job_id,
                        image_hash=image_hash,
                        chunk_no=chunk_no,
                        model=model,
                        prompt_tokens=0,
                        output_tokens=0,
                        thinking_tokens=0,
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        status="error",
                    )
                    self._consecutive_failures += 1
                    raise
                status = "retryable_error"

            record_usage(
                session,
                job_id=job_id,
                image_hash=image_hash,
                chunk_no=chunk_no,
                model=model,
                prompt_tokens=0,
                output_tokens=0,
                thinking_tokens=0,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                status=status,
            )
            if attempt < max_attempts:
                delay = (0.5 * (2 ** min(attempt - 1, 2))) + random.uniform(0.0, 0.25)
                slept = 0.0
                while slept < delay:
                    if cancel_check and cancel_check():
                        raise GeminiCancelledError("Extraction cancelled during retry backoff")
                    step = min(0.1, delay - slept)
                    time.sleep(step)
                    slept += step

        err_msg = str(last_err) or type(last_err).__name__
        is_transient = isinstance(last_err, (FuturesTimeoutError, TimeoutError)) or any(
            code in err_msg.lower() for code in ("503", "504", "unavailable", "deadline_exceeded", "timed out")
        )
        if is_transient and self._api_keys and image_bytes is not None:
            fallback_pool = [
                m
                for m in ("gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.8-flash", self.settings.model_cheap)
                if m and m != model
            ]
            for fb_model in fallback_pool:
                if cancel_check and cancel_check():
                    raise GeminiCancelledError("Extraction cancelled before fallback model")
                try:
                    fb_cfg = self._build_config(model=fb_model, response_schema=response_schema, expected_lines=expected_lines)
                    t0 = time.perf_counter()
                    pool = ThreadPoolExecutor(max_workers=1)
                    try:
                        fut = pool.submit(self._client.models.generate_content, model=fb_model, contents=contents, config=fb_cfg)
                        resp = fut.result(timeout=timeout)
                    finally:
                        pool.shutdown(wait=False, cancel_futures=True)
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    usage = getattr(resp, "usage_metadata", None)
                    prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                    output_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                    thinking_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
                    raw_text = getattr(resp, "text", "") or ""
                    parsed = response_schema.model_validate_json(raw_text)
                    cost = record_usage(
                        session,
                        job_id=job_id,
                        image_hash=image_hash,
                        chunk_no=chunk_no,
                        model=fb_model,
                        prompt_tokens=prompt_tok,
                        output_tokens=output_tok,
                        thinking_tokens=thinking_tok,
                        latency_ms=latency_ms,
                        status="ok_fallback",
                    )
                    self._consecutive_failures = 0
                    logger.warning("Primary model %s failed (%s); succeeded on fallback %s", model, err_msg, fb_model)
                    return parsed, {
                        "prompt_tokens": prompt_tok,
                        "output_tokens": output_tok,
                        "thinking_tokens": thinking_tok,
                        "cost": cost,
                        "latency_ms": latency_ms,
                        "raw_json": raw_text,
                    }
                except Exception as fb_exc:
                    last_err = fb_exc
                    err_msg = str(fb_exc) or type(fb_exc).__name__
                    continue

        self._consecutive_failures += 1
        raise RuntimeError(f"Gemini call failed after {max_attempts} attempts: {err_msg}") from last_err

    def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        model: str | None = None,
        dims: int | None = None,
        session: Session | None = None,
        job_id: str | None = None,
        client_id: int | None = None,
    ) -> list[list[float]]:
        """Embed a batch of texts using EMBEDDING_MODEL with usage/budget tracking."""
        if not texts:
            return []
        budget = check_budget(session, job_id=job_id, client_id=client_id, settings=self.settings)
        if budget.exceeded:
            raise BudgetExceededError(budget.warning or "Token budget exceeded")
        if self._client is None:
            raise RuntimeError("GEMINI_API_KEY is not set; cannot call Gemini embeddings.")

        emb_model = model or self.settings.embedding_model
        out_dims = dims or self.settings.embedding_dims
        t0 = time.perf_counter()
        resp = self._client.models.embed_content(
            model=emb_model,
            contents=texts,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=out_dims,
            ),
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        approx_tokens = sum(max(1, len(t) // 4) for t in texts)
        record_usage(
            session,
            job_id=job_id,
            image_hash=None,
            chunk_no=0,
            model=emb_model,
            prompt_tokens=approx_tokens,
            output_tokens=0,
            thinking_tokens=0,
            latency_ms=latency_ms,
            status="ok",
        )
        return [list(e.values) for e in resp.embeddings]
