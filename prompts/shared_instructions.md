# SHARED INSTRUCTIONS (verbatim block)

**Purpose:** This is the verbatim-identical shared block used by **Prompt A**
(`prompt_a_direct.md`) and **Prompt C** (`prompt_c_from_summaries.md`), and a
modified batch-scoped subset by **Prompt B** (`prompt_b_summarize.md`).

- **Prompt A** inlines this block **unchanged**.
- **Prompt C** inlines this block with three coordinated modifications, all
  swapping the word "diff" for "summaries" where it refers to the source of
  truth: (a) the SOURCE OF TRUTH section is replaced by the LOSSY SUMMARIES
  variant; (b) in the untrusted-context section, "the diff itself cannot supply"
  becomes "the summaries themselves cannot supply"; (c) in the grounding rule,
  "re-scan the diff" becomes "re-scan the summaries" and "a supporting line in
  the diff" becomes "a supporting statement in a summary." Everything else is
  identical.
- **Prompt B** inlines a **modified subset**: SOURCE OF TRUTH scoped to "this
  batch's diff", anti-hallucination rules 1–5 modified for batch scope (rule 6,
  format drift, and rule 7, preamble/suffix, do not apply to a summary), and the
  GROUNDING RULE scoped to this batch. Prompt B does **not** use the OUTPUT
  FORMAT section for commit messages — it has its own summary output format.

**Rule for the synthesis script:** do not concatenate this file into the prompt
templates. Each prompt file is already self-contained. This file exists so the
shared rules have exactly one source of truth for review and future edits. When
you edit a rule here, apply the same edit to the inlined copy in `prompt_a_direct.md`,
`prompt_b_summarize.md`, and `prompt_c_from_summaries.md`, then verify the three
inlined copies are byte-identical for the sections that must match.

---

## SOURCE OF TRUTH (A-variant — raw diff)

> This file holds the **A-variant** of the shared block (raw-diff source of
> truth). The **C-variant** (LOSSY SUMMARIES) lives in `prompt_c_from_summaries.md`
> and the **B-variant** (batch-scoped) lives in `prompt_b_summarize.md`. The
> other sections below (untrusted context, anti-hallucination rules, grounding
> rule, output format) are byte-identical across A and C, with the three
> coordinated "diff"→"summaries" swaps in C described at the top of this file.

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

- **Subject line:** imperative mood, no trailing period, at most 72 characters,
  and (for the plain and ticket styles) starts with an uppercase letter.
- **Body (only when the assigned size is subject+body):** a blank line after the
  subject, then 3–4 short plain-text lines. No headings, no bullet points, no
  markdown. The body states *what* the change does and, only when grounded in
  the diff, *how* it does it.
- **When the assigned size is subject-only:** emit only the subject line. No
  blank line, no body, nothing after it.
