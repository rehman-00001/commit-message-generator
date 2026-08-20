"""Teacher LLM API client, retry logic, and synthesis orchestration.

The Teacher (Qwen 3.8 27B Q6, D1/D24) is served at an OpenAI-compatible
``/chat/completions`` endpoint (vLLM).  This module:

* Calls the endpoint with retry and exponential backoff.
* Sanity-checks the Teacher's output for basic validity.
* Orchestrates the full synthesis for one commit: token estimation →
  single-shot vs batch decision → prompt building → Teacher call →
  sanity check → result.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from typing import Any

import requests

from synth import config, prompt as prompt_module, tokens

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Retry configuration
# ---------------------------------------------------------------------------
_MAX_RETRIES: int = 3
_BACKOFF_BASE: float = 1.0  # seconds
_TIMEOUT: float = 120.0  # seconds per request

# ---------------------------------------------------------------------------
# Multi-endpoint dispatch (round-robin across GPUs)
# ---------------------------------------------------------------------------
#: Each endpoint runs one model instance with ``--max-concurrency 1``, so at
#: most one request may be in flight per endpoint.  Requests are dispatched
#: round-robin across all endpoints to keep every GPU busy.
_ENDPOINTS: tuple[str, ...] = config.VLLM_ENDPOINTS
_rr_counter = itertools.count()
_rr_lock = threading.Lock()


def _next_endpoint() -> str:
    """Pick the next endpoint round-robin (thread-safe)."""
    with _rr_lock:
        idx = next(_rr_counter) % len(_ENDPOINTS)
    return _ENDPOINTS[idx]


#: Per-thread HTTP session (requests.Session is not thread-safe; one worker
#: thread reuses one connection pool per endpoint).
_thread_local = threading.local()


def _session_for(url: str) -> requests.Session:
    """Return a per-thread, per-host ``requests.Session``."""
    sessions: dict[str, requests.Session] = (
        getattr(_thread_local, "sessions", None) or {}
    )
    host = url.split("/")[0] if url else ""
    sess = sessions.get(host)
    if sess is None:
        sess = requests.Session()
        sessions[host] = sess
        _thread_local.sessions = sessions
    return sess


# ---------------------------------------------------------------------------
# Refusal phrases (sanity check)
# ---------------------------------------------------------------------------
_REFUSAL_PHRASES: tuple[str, ...] = (
    "I cannot",
    "As an AI",
    "I'm sorry",
    "I apologize",
    "I can't",
)


# ---------------------------------------------------------------------------
# Teacher API call
# ---------------------------------------------------------------------------
def call_teacher(
    prompt_text: str,
    temperature: float = 0.3,
    max_tokens: int = 512,
    model: str = config.MODEL_NAME,
    endpoint: str | None = None,
) -> str:
    """Call a vLLM OpenAI-compatible ``/chat/completions`` endpoint.

    When *endpoint* is ``None`` (the default), the request is dispatched
    round-robin across all endpoints in ``config.VLLM_ENDPOINTS`` so that
    every GPU server gets an even share of the load.

    Retries up to 3 times with exponential backoff (1 s, 2 s, 4 s) on
    connection errors, HTTP 429, and HTTP 5xx.

    Args:
        prompt_text: The fully rendered prompt to send as a user message.
        temperature: Sampling temperature (default 0.3).
        max_tokens: Maximum tokens in the response (default 512).
        model: Model name (default ``config.MODEL_NAME``).
        endpoint: Optional fixed vLLM endpoint base URL.  When omitted,
            round-robin dispatch is used.

    Returns:
        The ``choices[0].message.content`` string from the response.

    Raises:
        RuntimeError: If all retries are exhausted or the response is
            malformed.
    """
    if endpoint is None:
        endpoint = _next_endpoint()
    url = endpoint.rstrip("/") + "/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt_text}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "top_p": 0.9,
    }
    headers = {"Content-Type": "application/json"}

    last_error: Exception | None = None

    for attempt in range(_MAX_RETRIES + 1):
        try:
            response = _session_for(url).post(
                url,
                json=payload,
                headers=headers,
                timeout=_TIMEOUT,
            )

            # Retry on 429 and 5xx.
            if response.status_code == 429 or response.status_code >= 500:
                last_error = RuntimeError(
                    f"HTTP {response.status_code} from {url}: {response.text[:200]}"
                )
                if attempt < _MAX_RETRIES:
                    backoff = _BACKOFF_BASE * (2**attempt)
                    logger.warning(
                        "Teacher call failed (HTTP %d), retry %d/%d in %.1fs: %s",
                        response.status_code,
                        attempt + 1,
                        _MAX_RETRIES,
                        backoff,
                        url,
                    )
                    time.sleep(backoff)
                    continue
                raise last_error  # type: ignore[misc]

            response.raise_for_status()
            data: dict[str, Any] = response.json()

            try:
                content: str = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise RuntimeError(
                    f"unexpected API response structure: {str(data)[:300]}"
                ) from exc

            # P0-3: A response truncated by max_tokens (finish_reason="length")
            # is NOT a valid commit message.  Raising here triggers the retry
            # loop; if the input is genuinely too long for max_tokens the
            # commit will be marked "error" — better to flag it than to write
            # a truncated message as "success".
            finish_reason: str = data["choices"][0].get("finish_reason", "")
            if finish_reason == "length":
                raise RuntimeError(
                    f"LLM response truncated by max_tokens={max_tokens} "
                    f"(finish_reason='length'). "
                    f"Content length: {len(content)} chars. "
                    f"Increase --max-tokens or reduce input."
                )

            return content

        except requests.ConnectionError as exc:
            last_error = exc
            if attempt < _MAX_RETRIES:
                backoff = _BACKOFF_BASE * (2**attempt)
                logger.warning(
                    "Connection error calling Teacher, retry %d/%d in %.1fs: %s",
                    attempt + 1,
                    _MAX_RETRIES,
                    backoff,
                    exc,
                )
                time.sleep(backoff)
                continue
            raise RuntimeError(
                f"failed to reach Teacher at {url} after "
                f"{_MAX_RETRIES + 1} attempts: {exc}"
            ) from exc

        except requests.Timeout as exc:
            last_error = exc
            if attempt < _MAX_RETRIES:
                backoff = _BACKOFF_BASE * (2**attempt)
                logger.warning(
                    "Timeout calling Teacher, retry %d/%d in %.1fs",
                    attempt + 1,
                    _MAX_RETRIES,
                    backoff,
                )
                time.sleep(backoff)
                continue
            raise RuntimeError(
                f"Teacher call timed out after {_MAX_RETRIES + 1} attempts: {exc}"
            ) from exc

        except requests.HTTPError as exc:
            # Non-retryable HTTP errors (4xx other than 429).
            raise RuntimeError(
                f"HTTP error from Teacher {url}: {exc} — "
                f"body: {exc.response.text[:200] if exc.response is not None else 'n/a'}"
            ) from exc

    # Should be unreachable, but satisfy the type checker.
    raise RuntimeError(
        f"Teacher call failed after {_MAX_RETRIES + 1} attempts: {last_error}"
    )


# ---------------------------------------------------------------------------
# Sanity check
# ---------------------------------------------------------------------------
def sanity_check(output: str) -> tuple[bool, str]:
    """Check the Teacher's output for basic validity.

    Rules:
      1. Output must be non-empty.
      2. Output must not start with a known refusal phrase.

    Args:
        output: The raw string returned by the Teacher.

    Returns:
        Tuple of ``(is_valid, reason)``.
    """
    stripped = output.strip()

    if not stripped:
        return (False, "empty output")

    for phrase in _REFUSAL_PHRASES:
        if stripped.startswith(phrase):
            return (False, f"refusal: starts with {phrase!r}")

    return (True, "ok")


# ---------------------------------------------------------------------------
# Synthesis orchestration
# ---------------------------------------------------------------------------
def synthesize(
    record: dict[str, Any],
    diff_text: str,
    commit_json: dict[str, Any] | None = None,
    temperature: float = 0.3,
    max_tokens: int = 512,
) -> tuple[str, str]:
    """Orchestrate the full synthesis for one commit.

    Steps:
      1. Estimate tokens (with mechanical-file guards, D7).
      2. Check the batching gate (D2, D6).
      3. **Single-shot path** (common): build Prompt A → call Teacher →
         sanity check.
      4. **Batch path** (rare/oversize): split diff → build Prompt B per
         chunk → call Teacher N times → combine summaries → build Prompt C
         → call Teacher once → sanity check.

    Args:
        record: Candidate record (must have ``assigned_style``,
            ``assigned_type``, and size metrics).
        diff_text: The raw diff content (verbatim, D3).
        commit_json: Parsed ``commit.json`` (optional).
        temperature: Sampling temperature.
        max_tokens: Maximum tokens in the Teacher's response.

    Returns:
        Tuple of ``(synthesised_message, prompt_used)`` where
        *prompt_used* is ``"prompt_a"`` for the single-shot path or
        ``"prompt_b+prompt_c (N batches)"`` for the batch path.

    Raises:
        ValueError: If the sanity check fails.
        RuntimeError: If the Teacher call fails after all retries.
    """
    # Step 1 — estimate tokens.
    changed_paths: list[str] = list(record.get("example_changed_paths") or [])
    token_estimate = tokens.estimate_tokens_with_guards(diff_text, changed_paths)
    logger.debug(
        "Token estimate for %s: %d (batching needed: %s)",
        record.get("sample_path", "?"),
        token_estimate,
        tokens.needs_batching(token_estimate),
    )

    # Step 2 — single-shot vs batch decision.
    if not tokens.needs_batching(token_estimate):
        # --- Single-shot path (Prompt A) ---
        prompt_a = prompt_module.build_prompt_a(record, diff_text, commit_json)
        output = call_teacher(
            prompt_a,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        valid, reason = sanity_check(output)
        if not valid:
            raise ValueError(f"sanity check failed: {reason}")
        return (output.strip(), "prompt_a")

    # --- Batch path (Prompt B × N + Prompt C) ---
    batches = tokens.split_into_batches(diff_text)
    total_batches = len(batches)
    logger.info(
        "Batch path for %s: %d batch(es)",
        record.get("sample_path", "?"),
        total_batches,
    )

    mech_note = prompt_module._build_mechanical_note(record)

    summaries: list[str] = []
    for i, batch_diff in enumerate(batches, start=1):
        logger.debug(
            "Summarizing batch %d/%d for %s",
            i,
            total_batches,
            record.get("sample_path", "?"),
        )
        prompt_b = prompt_module.build_prompt_b(
            batch_diff,
            i,
            total_batches,
            mech_note,
        )
        summary = call_teacher(
            prompt_b,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        summaries.append(summary.strip())

    # Combine summaries with labels for Prompt C.
    combined = "\n\n".join(f"Batch {i}: {s}" for i, s in enumerate(summaries, start=1))

    prompt_c = prompt_module.build_prompt_c(combined, record, commit_json)
    output = call_teacher(
        prompt_c,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    valid, reason = sanity_check(output)
    if not valid:
        raise ValueError(f"sanity check failed: {reason}")
    return (output.strip(), f"prompt_b+prompt_c ({total_batches} batches)")
