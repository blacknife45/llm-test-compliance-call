"""LLM providers + response cache.

Settings that matter for consistency and cost:
  - temperature 0      -> same transcript gives the same answer (as far as the API allows)
  - JSON output mode   -> no free text to parse
  - cache on disk      -> re-running a test or a demo never pays twice
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "results" / "cache"

DEFAULT_MODELS = {
    "gemini": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    "anthropic": os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5"),
    "openai": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
}


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str
    cached: bool = False
    seconds: float = 0.0


class LLMError(RuntimeError):
    pass


def _cache_key(provider: str, model: str, system: str, user: str) -> str:
    return hashlib.sha256(f"{provider}|{model}|{system}|{user}".encode()).hexdigest()[:24]


def _call_gemini(model, system, user, max_tokens) -> LLMResponse:
    from google import genai
    from google.genai import types

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise LLMError("GEMINI_API_KEY is not set (see .env.example).")
    client = genai.Client(api_key=key)
    resp = client.models.generate_content(
        model=model,
        contents=user,
        config=types.GenerateContentConfig(
            system_instruction=system or None,
            temperature=0,
            max_output_tokens=max_tokens,
            response_mime_type="application/json",
        ),
    )
    u = resp.usage_metadata
    return LLMResponse(resp.text or "", getattr(u, "prompt_token_count", 0) or 0,
                       getattr(u, "candidates_token_count", 0) or 0, model)


def _call_anthropic(model, system, user, max_tokens) -> LLMResponse:
    import anthropic

    if not os.getenv("ANTHROPIC_API_KEY"):
        raise LLMError("ANTHROPIC_API_KEY is not set (see .env.example).")
    client = anthropic.Anthropic()
    msg = client.messages.create(
        model=model, max_tokens=max_tokens, temperature=0,
        system=system or anthropic.NOT_GIVEN,
        messages=[{"role": "user", "content": user}],
    )
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return LLMResponse(text, msg.usage.input_tokens, msg.usage.output_tokens, model)


def _call_openai(model, system, user, max_tokens) -> LLMResponse:
    from openai import OpenAI

    if not os.getenv("OPENAI_API_KEY"):
        raise LLMError("OPENAI_API_KEY is not set (see .env.example).")
    client = OpenAI()
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    resp = client.chat.completions.create(
        model=model, messages=messages, temperature=0, max_tokens=max_tokens,
        response_format={"type": "json_object"},
    )
    return LLMResponse(resp.choices[0].message.content or "", resp.usage.prompt_tokens,
                       resp.usage.completion_tokens, model)


_RETRYABLE = ("429", "500", "502", "503", "504", "UNAVAILABLE", "RESOURCE_EXHAUSTED",
              "overloaded", "rate limit", "high demand", "timeout", "timed out")
RETRY_WAITS = [5, 15, 30, 60]   # seconds between attempts (free tiers get busy)


def _with_retries(call):
    """Retry busy/rate-limit errors with growing waits. Other errors fail at once."""
    for attempt, wait in enumerate([0] + RETRY_WAITS):
        if wait:
            print(f"    model busy, retrying in {wait}s (attempt {attempt + 1}/{len(RETRY_WAITS) + 1})")
            time.sleep(wait)
        try:
            return call()
        except LLMError:
            raise
        except Exception as e:  # provider SDK errors
            if not any(k.lower() in str(e).lower() for k in _RETRYABLE) or attempt == len(RETRY_WAITS):
                raise LLMError(f"LLM call failed: {e}") from e


_PROVIDERS = {"gemini": _call_gemini, "anthropic": _call_anthropic, "openai": _call_openai}


def complete(provider: str, system: str, user: str, model: str | None = None,
             max_tokens: int = 4000, use_cache: bool = True, cache_only: bool = False) -> LLMResponse:
    """One LLM call. provider: gemini | anthropic | openai."""
    if provider not in _PROVIDERS:
        raise LLMError(f"Unknown provider '{provider}'.")
    model = model or DEFAULT_MODELS[provider]
    key = _cache_key(provider, model, system, user)
    path = CACHE_DIR / f"{key}.json"

    if use_cache and path.exists():
        d = json.loads(path.read_text(encoding="utf-8"))
        return LLMResponse(d["text"], d["input_tokens"], d["output_tokens"], d["model"], cached=True)
    if cache_only:
        raise LLMError("No cached answer for this input (cache-only mode). Run once with an API key first.")

    start = time.time()
    resp = _with_retries(lambda: _PROVIDERS[provider](model, system, user, max_tokens))
    resp.seconds = round(time.time() - start, 2)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(resp.__dict__, indent=2), encoding="utf-8")
    return resp
