"""Load and render Teacher LLM prompt templates.

The three prompt files (A, B, C) are self-contained Markdown documents with
``{{DOUBLE_BRACE}}`` placeholders.  This module reads them from
``config.PROMPTS_DIR`` and performs plain string substitution (no template
engine).

Placeholder system (see ``prompts/README.md``):

* **Prompt A** (``prompt_a_direct.md``) — direct commit message, single-shot.
  Placeholders: ``FORMAT_STYLE``, ``TYPE``, ``TICKET_ID_BLOCK``,
  ``MECHANICAL_FILES_NOTE``, ``DIFF``, ``HUMAN_COMMIT``.

* **Prompt B** (``prompt_b_summarize.md``) — batch summarizer, per-chunk.
  Placeholders: ``BATCH_DIFF``, ``BATCH_NUMBER``, ``TOTAL_BATCHES``,
  ``MECHANICAL_FILES_NOTE``.

* **Prompt C** (``prompt_c_from_summaries.md``) — message from summaries,
  final step.
  Placeholders: ``FORMAT_STYLE``, ``TYPE``, ``TICKET_ID_BLOCK``,
  ``COMBINED_SUMMARIES``, ``HUMAN_COMMIT``.

After substitution **no** ``{{...}}`` tokens may remain — the function
raises ``ValueError`` if any are found.
"""

from __future__ import annotations

import re
from typing import Any

from synth import config

# ---------------------------------------------------------------------------
# Placeholder pattern (used for post-substitution validation)
# ---------------------------------------------------------------------------
_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")

# ---------------------------------------------------------------------------
# Mechanical-files note (D7, D16 step 1)
# ---------------------------------------------------------------------------
_MECHANICAL_NOTE: str = (
    "NOTE: This diff contains mechanical/generated files "
    "(lockfiles, minified, or vendored). Focus your message on the "
    "meaningful code changes; the mechanical changes are context only."
)


# ---------------------------------------------------------------------------
# Low-level loading and rendering
# ---------------------------------------------------------------------------
def _strip_doc_header(content: str) -> str:
    """Remove the leading Markdown doc-comment header from a prompt file.

    The prompt files begin with a block of ``#``-prefixed comment lines
    (documentation for humans, not part of the prompt sent to the Teacher).
    The first non-``#`` line marks the start of the actual prompt.

    Args:
        content: Raw file content.

    Returns:
        Content with the leading ``#`` header lines removed.
    """
    lines = content.splitlines(keepends=True)
    start = 0
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped and not stripped.startswith("#"):
            start = i
            break
    else:
        # Entire file is comments (shouldn't happen, but be safe).
        return ""
    return "".join(lines[start:])


def load_prompt(filename: str) -> str:
    """Read a prompt template file from the prompts directory.

    The leading ``#``-prefixed doc-comment header is stripped — it is
    documentation for humans, not part of the prompt sent to the Teacher.

    Args:
        filename: File name relative to ``config.PROMPTS_DIR``
            (e.g. ``"prompt_a_direct.md"``).

    Returns:
        The file content with the doc header removed.

    Raises:
        FileNotFoundError: If the prompt file does not exist.
    """
    path = config.PROMPTS_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"prompt file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OSError(f"cannot read prompt file {path}: {exc}") from exc
    return _strip_doc_header(raw)


def render_prompt(template: str, **placeholders: str) -> str:
    """Substitute ``{{KEY}}`` placeholders in *template*.

    Every token in *placeholders* is replaced with its value.  After
    substitution the function checks that no ``{{...}}`` tokens remain;
    if any do, a ``ValueError`` is raised.

    Args:
        template: The prompt template with ``{{KEY}}`` placeholders.
        **placeholders: Mapping of placeholder name → replacement value.

    Returns:
        The rendered prompt string.

    Raises:
        ValueError: If unsubstituted placeholders remain after substitution.
    """
    result = template
    for key, value in placeholders.items():
        result = result.replace("{{" + key + "}}", value)

    leftover = _PLACEHOLDER_RE.findall(result)
    if leftover:
        raise ValueError(f"unsubstituted placeholders: {leftover}")
    return result


# ---------------------------------------------------------------------------
# Human-commit formatting helper
# ---------------------------------------------------------------------------
def _build_human_commit(
    record: dict[str, Any],
    commit_json: dict[str, Any] | None,
) -> str:
    """Build the ``HUMAN_COMMIT`` placeholder value.

    The human commit is **untrusted context** (D4) — a hint to correct,
    never the source of truth.

    Args:
        record: Candidate record (has ``subject`` and ``has_body``).
        commit_json: Parsed ``commit.json`` (has ``subject`` and ``body``),
            or ``None`` if unavailable.

    Returns:
        The formatted human-commit string, or a sentinel if no subject is
        available.
    """
    if commit_json is not None:
        subject = commit_json.get("subject", "") or ""
        body = commit_json.get("body", "") or ""
    else:
        subject = record.get("subject", "") or ""
        body = ""

    subject = subject.strip()
    body = body.strip()

    if not subject:
        return "(no human commit message provided)"

    if body:
        return subject + "\n\n" + body
    return subject


# ---------------------------------------------------------------------------
# Mechanical-files note helper
# ---------------------------------------------------------------------------
def _build_mechanical_note(record: dict[str, Any]) -> str:
    """Build the ``MECHANICAL_FILES_NOTE`` placeholder value.

    Returns the note text if the record contains lockfile or generated/
    vendored files, else an empty string.

    Args:
        record: Candidate record.

    Returns:
        Note text or ``""``.
    """
    lockfile_count = int(record.get("lockfile_count") or 0)
    generated_count = int(record.get("generated_or_vendored_file_count") or 0)
    if lockfile_count > 0 or generated_count > 0:
        return _MECHANICAL_NOTE
    return ""


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------
def build_prompt_a(
    record: dict[str, Any],
    diff_text: str,
    commit_json: dict[str, Any] | None = None,
) -> str:
    """Build the Prompt A (direct, single-shot) prompt.

    Used for the common path — small diffs under the 90 K gate (~88 % of
    commits).  The Teacher reads the raw diff (D3) and the human commit
    (untrusted context, D4) and writes the final message in the assigned
    style and type.

    Args:
        record: Candidate record with ``assigned_style``, ``assigned_type``,
            ``subject``, ``has_body``, ``lockfile_count``,
            ``generated_or_vendored_file_count``.
        diff_text: The raw diff content (verbatim, no preprocessing — D3).
        commit_json: Parsed ``commit.json`` (optional; used for the body).

    Returns:
        The fully rendered prompt string.
    """
    template = load_prompt("prompt_a_direct.md")
    human_commit = _build_human_commit(record, commit_json)
    mech_note = _build_mechanical_note(record)

    # D29: the Teacher generates the ticket ID itself; no pre-filled block.
    ticket_block = ""

    return render_prompt(
        template,
        FORMAT_STYLE=record["assigned_style"],
        TYPE=record["assigned_type"],
        TICKET_ID_BLOCK=ticket_block,
        MECHANICAL_FILES_NOTE=mech_note,
        DIFF=diff_text,
        HUMAN_COMMIT=human_commit,
    )


def build_prompt_b(
    batch_diff: str,
    batch_num: int,
    total_batches: int,
    mechanical_note: str,
) -> str:
    """Build the Prompt B (batch summarizer) prompt.

    Used in the batch path — one call per chunk.  The Teacher summarizes
    one batch of file-diffs.  Prompt B **never** sees the human commit
    message or the assigned format (those are reserved for Prompt A / C).

    Args:
        batch_diff: The raw diff text for this batch.
        batch_num: 1-based batch index.
        total_batches: Total number of batches for this commit.
        mechanical_note: Mechanical-files note (see
            :func:`_build_mechanical_note`).

    Returns:
        The fully rendered prompt string.
    """
    template = load_prompt("prompt_b_summarize.md")
    return render_prompt(
        template,
        BATCH_DIFF=batch_diff,
        BATCH_NUMBER=str(batch_num),
        TOTAL_BATCHES=str(total_batches),
        MECHANICAL_FILES_NOTE=mechanical_note,
    )


def build_prompt_c(
    combined_summaries: str,
    record: dict[str, Any],
    commit_json: dict[str, Any] | None = None,
) -> str:
    """Build the Prompt C (message from summaries) prompt.

    Final step of the batch path — the Teacher reads the combined batch
    summaries (lossy source of truth) and the human commit (untrusted
    context) and writes the final message in the assigned style and type.

    Args:
        combined_summaries: All batch summaries concatenated with labels.
        record: Candidate record with ``assigned_style``, ``assigned_type``,
            ``subject``, ``has_body``.
        commit_json: Parsed ``commit.json`` (optional).

    Returns:
        The fully rendered prompt string.
    """
    template = load_prompt("prompt_c_from_summaries.md")
    human_commit = _build_human_commit(record, commit_json)

    # D29: the Teacher generates the ticket ID itself; no pre-filled block.
    ticket_block = ""

    return render_prompt(
        template,
        FORMAT_STYLE=record["assigned_style"],
        TYPE=record["assigned_type"],
        TICKET_ID_BLOCK=ticket_block,
        COMBINED_SUMMARIES=combined_summaries,
        HUMAN_COMMIT=human_commit,
    )
