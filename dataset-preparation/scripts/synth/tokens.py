"""Token estimation, batching gate, and diff splitting.

Token estimation uses the byte-length heuristic (D5): ``utf8_bytes / 3.6``.
A 15 % safety factor (D6) makes the gate trigger early.  Mechanical-file
guards (D7) use a denser divisor (2.5) when the diff contains generated,
minified, or lockfile content.

The batching gate and file-based split implement the oversize path
(D8, D9).  Under the current pool parameters (per-record cap 65 530 tokens)
the batch path is effectively unreachable for single commits, but it is
implemented for future-proofing and multi-commit batching.
"""

from __future__ import annotations

import re
from typing import Any

from synth import config

# ---------------------------------------------------------------------------
# Binary patch guard (D7)
# ---------------------------------------------------------------------------
_BINARY_PATCH_MARKER: str = "GIT binary patch"
_BINARY_PATCH_TOKENS: int = 2048


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------
def estimate_tokens(text: str) -> int:
    """Estimate the token count of *text* using the byte-length heuristic.

    Formula (D5): ``int(utf8_bytes / TOKEN_DIVISOR)``.

    Guard (D7): if the text contains a binary patch marker, add a flat
    ``+2048`` tokens.

    Args:
        text: The text to estimate (typically a raw diff).

    Returns:
        Estimated token count (lower-bound; the 1.15 safety factor is
        applied separately by :func:`needs_batching`).
    """
    tokens = int(len(text.encode("utf-8")) / config.TOKEN_DIVISOR)
    if _BINARY_PATCH_MARKER in text:
        tokens += _BINARY_PATCH_TOKENS
    return tokens


def _has_mechanical_path(changed_paths: list[str]) -> bool:
    """Return True if any path matches a mechanical pattern (D7)."""
    for path in changed_paths:
        for pattern in config.MECHANICAL_PATH_PATTERNS:
            if re.search(pattern, path):
                return True
    return False


def estimate_tokens_with_guards(
    diff_text: str,
    changed_paths: list[str],
) -> int:
    """Estimate tokens with the mechanical-file guard (D7).

    If any changed path matches a mechanical pattern (``node_modules/``,
    ``*.min.*``, ``package-lock.json``, ``*.map``), the divisor is lowered
    to 2.5 for the **entire** diff (conservative simplification — the real
    rule is per-file, but applying the denser divisor globally is safe:
    it over-estimates, which triggers the gate early).

    Args:
        diff_text: The raw diff content.
        changed_paths: List of file paths changed in the diff.

    Returns:
        Estimated token count.
    """
    if _has_mechanical_path(changed_paths):
        tokens = int(len(diff_text.encode("utf-8")) / 2.5)
    else:
        tokens = estimate_tokens(diff_text)

    # Binary patch guard applies on top of either divisor.
    if _BINARY_PATCH_MARKER in diff_text:
        tokens += _BINARY_PATCH_TOKENS

    return tokens


# ---------------------------------------------------------------------------
# Batching gate (D2, D6)
# ---------------------------------------------------------------------------
def needs_batching(token_estimate: int) -> bool:
    """Return True if the estimate crosses the 90 K batching threshold.

    Gate (D6): ``estimate * 1.15 >= 90_000``.

    Args:
        token_estimate: Output of :func:`estimate_tokens` or
            :func:`estimate_tokens_with_guards`.

    Returns:
        True if the diff should be split into batches.
    """
    return token_estimate * config.TOKEN_SAFETY_FACTOR >= config.BATCH_THRESHOLD_TOKENS


# ---------------------------------------------------------------------------
# Diff splitting by files (D9)
# ---------------------------------------------------------------------------
def _parse_file_sections(diff_text: str) -> list[str]:
    """Split a diff into per-file sections.

    Sections are delimited by lines starting with ``"diff --git "``.  Each
    section includes its ``diff --git`` header line and all subsequent lines
    up to (but not including) the next ``diff --git`` line.

    Args:
        diff_text: The full diff content.

    Returns:
        List of file-section strings.
    """
    sections: list[str] = []
    current_lines: list[str] = []

    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current_lines:
                sections.append("".join(current_lines))
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines:
        sections.append("".join(current_lines))

    return sections


def _split_oversized_section(section: str, max_tokens: int) -> list[str]:
    """Cut a single oversized file section into line-based chunks.

    Fallback for when one file exceeds *max_tokens* on its own (D9).
    Chunks are accumulated line-by-line until the token estimate reaches
    *max_tokens*.

    Args:
        section: The oversized file-section text.
        max_tokens: Maximum token budget per chunk.

    Returns:
        List of chunk strings.
    """
    chunks: list[str] = []
    current_lines: list[str] = []
    current_tokens = 0

    for line in section.splitlines(keepends=True):
        line_tokens = int(len(line.encode("utf-8")) / config.TOKEN_DIVISOR)
        if current_tokens + line_tokens >= max_tokens and current_lines:
            chunks.append("".join(current_lines))
            current_lines = [line]
            current_tokens = line_tokens
        else:
            current_lines.append(line)
            current_tokens += line_tokens

    if current_lines:
        chunks.append("".join(current_lines))

    return chunks


def split_into_batches(diff_text: str, max_tokens: int = 90_000) -> list[str]:
    """Split a diff into batches that each fit within *max_tokens*.

    Splitting strategy (D9, Option A — by files):
      1. Parse the diff into per-file sections (``diff --git`` boundaries).
      2. Group sections into batches, accumulating until the batch would
         exceed *max_tokens*.
      3. If a single section exceeds *max_tokens*, cut it into line-based
         chunks (D9 fallback).

    Args:
        diff_text: The full diff content.
        max_tokens: Maximum token budget per batch (default 90 000).

    Returns:
        List of batch diff strings.  Each string is self-contained text
        suitable for the batch summarizer prompt.
    """
    if not diff_text.strip():
        return []

    sections = _parse_file_sections(diff_text)
    if not sections:
        return [diff_text]

    batches: list[str] = []
    current_batch: list[str] = []
    current_tokens = 0

    for section in sections:
        section_tokens = estimate_tokens(section)

        # Fallback: single file exceeds the budget — cut it.
        if section_tokens >= max_tokens:
            # Flush the current batch first.
            if current_batch:
                batches.append("".join(current_batch))
                current_batch = []
                current_tokens = 0
            # Split the oversized section into chunks.
            batches.extend(_split_oversized_section(section, max_tokens))
            continue

        # Accumulate into the current batch.
        if current_tokens + section_tokens > max_tokens and current_batch:
            batches.append("".join(current_batch))
            current_batch = [section]
            current_tokens = section_tokens
        else:
            current_batch.append(section)
            current_tokens += section_tokens

    if current_batch:
        batches.append("".join(current_batch))

    return batches
