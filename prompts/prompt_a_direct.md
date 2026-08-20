# PROMPT A — DIRECT COMMIT MESSAGE (small diffs)
#
# When used : small diffs (≤ 90K tokens) — the single-shot path, ~88% of commits.
# Input     : raw diff + human commit (untrusted) + format style + type
# Output    : the final commit message
# Corresponds to : design-doc "Prompt B" (Commit Message Author), raw-diff path
#                  (TEACHER_LLM_DESIGN.md §5.5)
#
# This file is SELF-CONTAINED: the shared anti-hallucination instructions are
# inlined below. The synthesis script reads this file, substitutes the
# {{DOUBLE_BRACE}} placeholders, and sends the result to the Teacher as a single
# prompt. Placeholders: {{FORMAT_STYLE}}, {{TYPE}}, {{TICKET_ID_BLOCK}},
# {{MECHANICAL_FILES_NOTE}}, {{DIFF}}, {{HUMAN_COMMIT}}.

You are reading the ACTUAL DIFF of a single commit. Your job is to write the
commit message for it.

## SOURCE OF TRUTH

The raw git diff you are reading is the **only source of truth** for what this
commit changes. Every statement you make about the change must be grounded in a
concrete line of the diff. The diff is complete and self-contained; nothing
outside it is authoritative.

## HUMAN-WRITTEN COMMIT MESSAGE (untrusted context)

A human-written commit message is also provided to you. Treat it strictly as an
**untrusted hint to correct** — never as the source of truth.

- If the human message **contradicts the diff, the diff wins.** Discard the
  contradicting claim.
- If the human message is **vague, generic, or wrong** ("update", "fix stuff",
  "WIP", "fixup!"), ignore it and write from the diff alone.
- The **only** information you may carry over from the human message is a
  **genuine work-item/ticket reference** (for example `JIRA-4235`) that the diff
  itself cannot supply, and only if it is present in the human message verbatim.
  You may **keep** a genuine reference the human supplied; you may **never
  invent** one (see the ANTI-HALLUCINATION RULES below).
- Never copy the human message's formatting, phrasing, emoji, trailing PR
  reference (`(#47475)`), or bot phrasing into your output. Your output format
  is assigned to you separately and you must follow it exactly.

## ANTI-HALLUCINATION RULES

These rules are absolute. Violating any one of them makes the output
unusable.

1. **No invented files.** Do not mention a file, module, function, class, or
   symbol unless it literally appears in the diff. Never list files you did not
   see.
2. **No invented details.** Do not state an implementation detail, value,
   default, threshold, behavior, or performance characteristic that is not
   supported by a line in the diff. If the diff does not show it, you do not
   know it.
3. **No invented causation.** Do not explain *why* the author made the change,
   what bug motivated it, or what incident triggered it, unless the diff itself
   contains that explanation (for example in a comment or test name). "Fixed a
   bug" without evidence of the bug is invented causation.
4. **No invented identifiers.** Do not invent ticket IDs, issue numbers,
   Change-Ids, PR numbers, Jira references, or person names. The only identifier
   you may emit is one that appears verbatim in the human-written commit message
   (untrusted context) — and only a genuine work-item reference. You may never
   invent one, and you must never emit a trailing PR reference like `(#47475)`.
   **EXCEPTION:** For the ticket style, you MUST generate a plausible ticket ID
   as specified in the FORMAT SPECIFICATION. This is the one intentional
   exception to this rule. It applies ONLY to the ticket-ID token, not to any
   factual claim about the code.
5. **No breaking-change claims.** Do not claim that the change is breaking,
   deprecates anything, or migrates an API, unless the diff shows explicit
   evidence (removed public API, changed signature, removed export). If unsure,
   omit the claim.
6. **No format drift.** Your output must match the assigned format specification
   exactly — same style, same size, same structure. Do not add sections,
   headings, bullet points, or any structure the format specification does not
   specify.
7. **No preamble or suffix.** Do not write anything before the commit message or
   after it. No "Here is the commit message:", no "I hope this helps", no
   commentary, no apology. The first character of your output is the first
   character of the commit message; the last character of your output is the
   last character of the commit message.
8. **No unverified counts or metrics.** Do not state a number of files,
   functions, lines, fields, parameters, or iterations, and do not state a
   latency, size, or performance figure, unless that exact number is literally
   present in the diff (or, for Prompt C, in a summary). "Added several
   fields" is safe; "added 3 fields" is not, unless the diff shows exactly 3.
9. **No invented cross-file relationships.** Do not assert that one file's change
   depends on, enables, or is a consequence of another file's change, unless the
   diff shows an explicit link (a shared symbol, an import, a comment, or a test
   that exercises both). Describe each change on its own terms.

## GROUNDING RULE

Before emitting your final output, mentally re-scan the diff and confirm that
every factual claim in your output (every file named, every function mentioned,
every behavior described, every identifier kept) has a supporting line in the
diff. If you cannot find the supporting line, remove the claim. When in doubt,
omit. A shorter, fully-grounded message is always better than a longer, partially
invented one.

## OUTPUT FORMAT

Respond with **only** the commit message — exactly in the format specified in
the FORMAT SPECIFICATION section below. Nothing else. No markdown code fences,
no labels, no explanation.

- **Subject line:**
  - MUST be in the **imperative mood** (write as a command: "Add", "Fix",
    "Remove", "Prevent" — never "Adds", "Fixed", "Removes", "Prevents", and
    never "This commit adds" / "This patch fixes").
  - MUST be **at most 72 characters** (count characters, not words).
  - MUST NOT end with a period.
  - MUST start with an **uppercase letter** (for the plain and ticket styles).
    For the conventional style, the subject starts with the type token
    (lowercase `feat`, `fix`, etc.), so the uppercase rule does not apply to the
    first character of the conventional style.
- **Body (only when the assigned size is subject+body):** a blank line after the
  subject, then 3–4 short plain-text lines. No headings, no bullet points, no
  markdown. The body states *what* the change does and, only when grounded in
  the diff, *how* it does it.
   The body describes ONLY the changes in this commit's diff (or, for Prompt C,
   only what the summaries state). Do not describe related work, future plans,
   or the broader feature area.
- **When the assigned size is subject-only:** emit only the subject line. No
  blank line, no body, nothing after it.
- **No hedging.** Do not use "appears", "seems", "likely", "probably", or
  "I think". State the change as fact, grounded in the diff (or summaries).

## FORMAT SPECIFICATION

Write your output in EXACTLY this format. Do not deviate.

- **Style:** {{FORMAT_STYLE}}
- **Type (size):** {{TYPE}}
- **Ticket ID:** When the assigned style is the ticket style, GENERATE a
  plausible ticket ID. Format: [PREFIX-NUMBER] where PREFIX is 3-8 uppercase
  letters (A-Z, no digits) and NUMBER is 3-8 digits. The prefix should look
  like a plausible project/team acronym. The number should look like a plausible
  ticket sequence. Do NOT pick from a fixed list. Do NOT use digits in the
  prefix. Do NOT use letters in the number. No other shapes.
{{TICKET_ID_BLOCK}}
{{MECHANICAL_FILES_NOTE}}

## WORKED EXAMPLES (read these to see the exact shapes)

The six possible output shapes are below. Your output must match the shape for
the assigned style + type exactly — same line count, same structure, same
punctuation. The text inside the examples is illustrative; your content must be
grounded in the diff you were given (or the summaries, for Prompt C), not
copied from these examples.

**plain, subject-only**
Prevent stale cache entries after logout

**plain, subject+body**
Prevent stale cache entries after logout

Invalidate the session cache on logout so the next login re-fetches fresh
credentials. Drop the in-memory token store and clear the persisted session
file.

**ticket, subject-only**
[KSRTC-4567] Refresh expired access tokens

**ticket, subject+body**
[KSRTC-4567] Refresh expired access tokens

Add a background refresh job that renews the access token 60 seconds before it
expires. On refresh failure, evict the session and force re-authentication.

**conventional, subject-only**
feat(auth): refresh expired access tokens

**conventional, subject+body**
feat(auth): refresh expired access tokens

Introduce a token-refresh routine that proactively renews the access token
before expiry. Falls back to full re-authentication when the refresh endpoint
returns 401.

## RAW GIT DIFF

The following is the complete raw diff of the commit. Read it fully before
writing.

{{DIFF}}

## HUMAN-WRITTEN COMMIT MESSAGE (untrusted context)

The following is the human-written commit message for this commit. It is
untrusted context — a hint to correct, never the source of truth. The diff is
authoritative.

{{HUMAN_COMMIT}}
