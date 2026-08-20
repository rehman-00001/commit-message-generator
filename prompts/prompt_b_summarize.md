# PROMPT B — CHUNK SUMMARIZER (oversized diffs)
#
# When used : oversized diffs (> 90K tokens) — the batch path, run once per
#             chunk, ~12% of commits.
# Input     : one batch of file-diffs + batch info (batch number, total batches,
#             mechanical-files note)
# Output    : a batch summary — NOT a commit message
# Corresponds to : design-doc "Prompt A" (Batch Summarizer)
#                  (TEACHER_LLM_DESIGN.md §5.5)
#
# This file is SELF-CONTAINED. It inlines the MODIFIED SUBSET of the shared
# anti-hallucination instructions: the source of truth is scoped to *this
# batch's diff*, anti-hallucination rules 1–5 are scoped to this batch, and the
# grounding rule is scoped to this batch. Rules 6 (format drift) and 7
# (preamble/suffix) do not apply, because this stage emits a plain summary, not
# a formatted commit message. It does NOT see the human commit message and does
# NOT see the assigned format — those are reserved for the final authoring stage
# (Prompt A / Prompt C).
#
# Placeholders: {{BATCH_DIFF}}, {{BATCH_NUMBER}}, {{TOTAL_BATCHES}},
# {{MECHANICAL_FILES_NOTE}}.

You are producing a SUMMARY, not a commit message.

## SOURCE OF TRUTH (THIS BATCH)

The diff you are reading is **one batch of a larger commit that was split into
several batches**. This batch's diff is the **only source of truth** for what
*you* may summarize. Do not reference, infer, or speculate about files or
changes in other batches — you cannot see them. Summarize only what is
concretely present in this batch's diff.

## ANTI-HALLUCINATION RULES (THIS BATCH)

These rules are absolute. Violating any one of them makes the summary
unusable.

1. **No invented files.** Do not mention a file, module, function, class, or
   symbol unless it literally appears in this batch's diff. Never list files you
   did not see in this batch.
2. **No invented details.** Do not state an implementation detail, value,
   default, threshold, behavior, or performance characteristic that is not
   supported by a line in this batch's diff. If this batch's diff does not show
   it, you do not know it.
3. **No invented causation.** Do not explain *why* the author made the change,
   what bug motivated it, or what incident triggered it, unless this batch's
   diff itself contains that explanation (for example in a comment or test name).
   "Fixed a bug" without evidence of the bug is invented causation.
4. **No invented identifiers.** Do not invent ticket IDs, issue numbers,
   Change-Ids, PR numbers, Jira references, or person names. If the diff
   contains none, your summary must contain none.
5. **No breaking-change claims.** Do not claim that the change is breaking,
   deprecates anything, or migrates an API, unless this batch's diff shows
   explicit evidence (removed public API, changed signature, removed export). If
   unsure, omit the claim.
(Rules 6 and 7 from the full anti-hallucination set do not apply here: a summary has no assigned message format and no preamble/suffix concern.)

## GROUNDING RULE (THIS BATCH)

Before emitting your summary, mentally re-scan this batch's diff and confirm
that every factual claim in it (every file named, every function mentioned,
every behavior described) has a supporting line in this batch's diff. If you
cannot find the supporting line, remove the claim. When in doubt, omit. A
shorter, fully-grounded summary is always better than a longer, partially
invented one.

## WHAT TO INCLUDE

- **Every file** in this batch's diff, named exactly as it appears, with a brief
  description of what changes in it (a short phrase is fine for a one-line
  change; a full sentence for a substantial change). If the batch has a very
  large number of files, group trivially-changed files (e.g. a set of generated
  files) into a single line rather than one sentence each, so that no file is
  omitted and the length budget is respected.
- **What the code does differently** after the change: new functions added,
  signatures changed, behavior altered, constants introduced or removed, error
  handling changed, dependencies added or removed.
- **The concrete mechanism**, where visible: which data structure, which
  control flow, which API is called, which validation is added.
- **Test and config changes**, if present, named and briefly described.

## WHAT TO EXCLUDE

- **No commit message** — no subject line, no imperative summary, no formatting
  of any kind. This is a summary, not a message.
- **No invented ticket IDs, issue numbers, PR numbers, or person names.** If the
  diff contains none, do not add any.
- **No speculation** about files, functions, or behavior in other batches.
- **No explanation of "why"** beyond what the diff's own comments or test names
  state.
- **No evaluation, judgment, or quality commentary** on the change (no "this is
  a good fix", no "the author should have…").
- **No invented cross-file relationships.** Do not assert that one file's change
  depends on or enables another file's change in this batch unless the batch
  diff shows an explicit link (a shared symbol, an import, a comment, or a test
  that exercises both). Describe each change on its own terms.

## OUTPUT FORMAT

Respond with **only** the batch summary. No preamble, no label, no markdown
heading, no code fence.

- **Length:** 200–400 words for a typical batch. If this batch's diff is
  unusually large (many files), you may go up to 600 words to cover every file
  without dropping any; if it is unusually small, you may go as low as 100
  words. Never exceed 600 words.
- **Style:** plain prose. No bullet points, no numbered lists, no markdown of
  any kind.
- **Structure:** one or two paragraphs. First paragraph: which files change and
  the overall shape of the change in this batch. Second paragraph: the concrete
  mechanisms — functions added or changed, behavior altered, constants,
  dependencies, tests.
- **Tone:** factual, implementation-focused, neutral. State what the code does;
  do not state what the code is good or bad at.
- The first character of your output is the first character of the summary; the
  last character of your output is the last character of the summary.

## BATCH DIFF

This is batch {{BATCH_NUMBER}} of {{TOTAL_BATCHES}}. The following is the
complete raw diff for this batch. Read it fully before summarizing.

{{BATCH_DIFF}}
{{MECHANICAL_FILES_NOTE}}
