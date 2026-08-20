# Prompts — Teacher LLM Synthesis

The system prompts for the **Teacher LLM synthesis pipeline** (Qwen 3.8 27B Q6),
which turns the 400K-commit `training-pool-v1` into accurate, format-controlled
training labels. Design: `docs/TEACHER_LLM_DESIGN.md`. Decisions:
`docs/DECISIONS_LOG.md` (D11 roles, D13 no-mirroring, D14 no-invented-IDs).

Each prompt file here is **self-contained** — the shared anti-hallucination
instructions are inlined, not referenced. The synthesis script reads a file,
substitutes the `{{PLACEHOLDER}}` tokens, and sends the result to the Teacher as
one prompt.

## The three prompts

| File | Name | When used | Output |
|---|---|---|---|
| `prompt_a_direct.md` | **Prompt A** — Direct Commit Message | Small diffs (≤ 90K tokens), single-shot, **~88% of commits** | the final commit message |
| `prompt_b_summarize.md` | **Prompt B** — Chunk Summarizer | Oversized diffs (> 90K tokens), **per-chunk**, ~12% of commits | a batch summary (**not** a commit message) |
| `prompt_c_from_summaries.md` | **Prompt C** — Commit Message from Summaries | Oversized diffs (> 90K tokens), **final step** after all chunks are summarized, ~12% of commits | the final commit message |

**Shared block.** `shared_instructions.md` holds the verbatim-identical shared
anti-hallucination block. It is a **source of truth for review only** — do NOT
concatenate it into the prompts. Prompt A inlines it unchanged; Prompt C inlines
it with the SOURCE OF TRUTH section replaced by the **LOSSY SUMMARIES** variant;
Prompt B inlines a **modified batch-scoped subset** (source of truth scoped to
"this batch's diff", rules 1–5 scoped to the batch, grounding rule scoped to the
batch; rules 6 and 7 omitted because a summary has no assigned message format and
no preamble/suffix concern in the same sense).

## Naming mapping (A/B/C here vs. the design doc's A/B)

This directory uses a **3-prompt** naming (A/B/C) because the design doc's
**Prompt B** (Commit Message Author) is *two different prompts* depending on its
input — the raw diff or the combined summaries — so it is split into two files
here. The design doc (`TEACHER_LLM_DESIGN.md` §5.5) uses a **2-prompt** naming.

| Here (file) | Design doc (`TEACHER_LLM_DESIGN.md` §5.5) | Role |
|---|---|---|
| `prompt_a_direct.md` (Prompt A) | **Prompt B — Commit Message Author**, raw-diff path | diff → message |
| `prompt_b_summarize.md` (Prompt B) | **Prompt A — Batch Summarizer** | batch diff → batch summary |
| `prompt_c_from_summaries.md` (Prompt C) | **Prompt B — Commit Message Author**, summaries path | summaries → message |

The design doc's "Prompt B" is therefore the *union* of this repo's Prompt A and
Prompt C; the design doc's "Prompt A" is this repo's Prompt B.

## The placeholder system

Placeholders use **`{{DOUBLE_BRACE}}`** syntax. The synthesis script does a plain
string substitution (no template engine). Tokens used:

| Token | Used in | Substituted with |
|---|---|---|
| `{{FORMAT_STYLE}}` | A, C | The **style key** substituted into the prompt. One of: `plain`, `ticket`, `conventional`. The Teacher then emits the corresponding **output pattern**: `plain` → `<imperative summary>`; `ticket` → `[PREFIX-NUMBER] <msg>` (Teacher generates the ID, D29); `conventional` → `type(scope): <msg>`. (Do NOT substitute the literal string `[TICKET]` or `feat(scope)` — those are output patterns, not style keys.) |
| `{{TYPE}}` | A, C | `subject-only` or `subject+body` (the assigned size, D16 rule) |
| `{{TICKET_ID_BLOCK}}` | A, C | For the `[TICKET]` style: an instruction that the Teacher generates a plausible ticket ID: [PREFIX-NUMBER] where PREFIX is 3-8 uppercase letters (A-Z, no digits) and NUMBER is 3-8 digits. This is the one controlled exception to the anti-hallucination rules. See D29 in `DECISIONS_LOG.md`. For other styles: empty. |
| `{{MECHANICAL_FILES_NOTE}}` | A, B | A note when the diff is mechanical (lockfile-only / binary, per D16 step 1), else empty. |
| `{{DIFF}}` | A | The raw `diff.patch` content, verbatim (D3 — no preprocessing). |
| `{{HUMAN_COMMIT}}` | A, C | The human-written subject + body (untrusted context, D4). |
| `{{COMBINED_SUMMARIES}}` | C | All batch summaries concatenated, in order. |
| `{{BATCH_DIFF}}` | B | One batch's raw file-diffs (whole files, D9). |
| `{{BATCH_NUMBER}}` | B | `i` (1-based batch index). |
| `{{TOTAL_BATCHES}}` | B | `N` (total batches for this unit). |

**Substitution rule:** replace every `{{TOKEN}}` with its value; an optional
token with no value is replaced with the empty string. After substitution, no
`{{` or `}}` may remain in the sent prompt (assert this in the script).

## Batch path (B + C) — currently unreachable for single commits

The pool is **hard-capped at 65,530 tokens per record** (stage-03 selection,
`max_context_tokens: 65536`; `training_context_limit_exceeded` excluded 10,269
records). The token gate is `estimate_tokens * 1.15 >= 90_000` (D2, D6). Because
no single commit exceeds 65,530 tokens, **no single commit ever crosses the 90K
gate**, so **Prompt B + Prompt C are effectively unreachable for single commits
under the current pool parameters.** The batch path exists for:

1. **Multi-commit batching** — sending several small commits in one Teacher call
   (a throughput optimization not yet adopted); and
2. **Future-proofing** — in case the per-record cap is raised or the Teacher's
   context shrinks.

In practice, ~88% of records are under 8K tokens and **every single-commit label
today is produced by Prompt A alone.**

## Loading and using the files (Python)

```python
import os
import re
from pathlib import Path
from openai import OpenAI

PROMPTS = Path(__file__).parent / "prompts"

def render(template: str, **values: str) -> str:
    """Substitute {{TOKEN}} placeholders; error if any remain."""
    out = template
    for token, value in values.items():
        out = out.replace("{{" + token + "}}", value)
    leftover = re.findall(r"\{\{([A-Z_]+)\}\}", out)
    if leftover:
        raise ValueError(f"unsubstituted placeholders: {leftover}")
    return out

def synthesize_direct(diff: str, human_commit: str,
                      style: str, type_: str,
                      ticket_block: str = "", mech_note: str = "") -> str:
    """Prompt A — single-shot, small diffs (the common path)."""
    template = (PROMPTS / "prompt_a_direct.md").read_text(encoding="utf-8")
    prompt = render(template, FORMAT_STYLE=style, TYPE=type_,
                    TICKET_ID_BLOCK=ticket_block, MECHANICAL_FILES_NOTE=mech_note,
                    DIFF=diff, HUMAN_COMMIT=human_commit)
    client = OpenAI(base_url=os.environ["TEACHER_BASE_URL"],
                    api_key=os.environ["TEACHER_API_KEY"])
    resp = client.chat.completions.create(
        model="qwen3.8-27b-q6",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
    )
    return resp.choices[0].message.content.strip()
```

Notes:

- **No preprocessing of the diff** (D3) — pass `diff.patch` bytes decoded as
  UTF-8, verbatim.
- The human commit is **untrusted context** (D4) — it is always passed to A and
  C, but the prompt instructs the Teacher to treat it as a hint to correct,
  never the source of truth.
- **Never invent identifiers** (D14) — with the ONE controlled exception of
  D29: for the `[TICKET]` style, the Teacher **generates** a plausible ticket ID
  ([PREFIX-NUMBER], 3-8 uppercase letters + one hyphen + 3-8 digits). The
  exception applies only to the ticket-ID token, never to factual claims about
  the code. For other styles, no ID is emitted at all.
- `temperature=0.2`, thinking disabled — a reasonable start carried forward from
  the throwaway 9B script (OPEN_ITEMS.md §4).
- The **batch path** is `prompt_b_summarize.md` × N (one per batch, `BATCH_NUMBER`
  1..N, `TOTAL_BATCHES` N) → concatenate the summaries → `prompt_c_from_summaries.md`
  once. Currently unreachable for single commits (see above).
