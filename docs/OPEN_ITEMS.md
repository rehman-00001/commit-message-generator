# Open Items

**Scope:** Everything that is still PENDING, undecided, or not yet implemented.
LOCKED decisions live in `DECISIONS_LOG.md`. This is the "what's left" document.
**Last updated:** 2026-08-20

**Status legend:** 🟢 ready to start · 🟡 needs input/analysis · 🔴 blocked

---

## 1. Size threshold for the type (size) decision — 🟢 RESOLVED (D16)

**Related decision:** D16 (LOCKED); D28 (LOCKED).

**Resolved:** the type rule (subject-only vs subject+body) is a composite
deterministic rule, now LOCKED as **D16** in `DECISIONS_LOG.md`.

The rule (evaluated in order):
1. Force **subject-only** if the `lockfile_only` flag
   (`lockfile_count == files_changed`) OR `binary_patch == true`.
2. Else, if `changed_lines > 27` → **subject+body**.
3. Else, if `changed_lines < 18` → **subject-only**.
4. Else (gray zone 18–27) → tiebreak with the input `has_body`.

Data basis: `changed_lines` is the best single size signal (Spearman 0.135,
~56% accuracy at T=22.5); body-presence is a weak, noisy function of diff size
(cumulative body-rate swings only ~8 pts across the full range); the gray zone
(18–27) is ~8.23% of the pool and is covered by the input-type tiebreaker. The
lockfile-only override uses the `lockfile_only` flag, not `lockfile_count > 0`
(D28). Full details: `TEACHER_LLM_DESIGN.md` §7.2 and D16 / D28 in
`DECISIONS_LOG.md`.

---

## 2. Exact 400K style count — 🟡 needs analysis

**Related decision:** D12/D13 (we control format; do not mirror).

The style distribution is currently an **estimate** from a ~130-record sample
(plain ~47–53%, conventional ~25–35%, ticket ~6–10%, other ~10–18%). The **exact
count over all 400K** is pending.

**Method:** a **streaming regex pass** over `reports/**/candidate-*.jsonl`,
classifying each record's `subject` into one of the buckets using the
conventions-doc `commit_message_conventions_support.md` §13.3 regexes:

- Conventional Commit:
  `^(?<type>[a-zA-Z][a-zA-Z0-9_-]*)(\((?<scope>[^)]+)\))?(?<breaking>!)?:\s+(?<summary>.+)$`
- Jira-like prefix:
  `^\[?(?<ticket>[A-Z][A-Z0-9_]*-[0-9]+)\]?(?::|\s+-)?\s+(?<rest>.+)$`
- GitHub/GitLab numeric suffix:
  `^(?<summary>.+?)\s+\((?<reference>[#!][0-9]+)\)$`
- Component prefix:
  `^(?<component>[a-zA-Z0-9_.\/-]+):\s+(?<summary>.+)$`
- Merge/autosquash exclusions:
  `^(Merge |merge |fixup! |squash! |amend! |WIP\b|wip\b)`

**Classification order** (matters because formats overlap): exclude
merge/autosquash → strip trailers → extract work-item prefixes/suffixes → detect
conventional → detect component → detect bracketed category → else plain.
(See conventions doc §13.2.)

**Why it matters:** the exact "other" bucket size quantifies D13 (why we don't
mirror) and informs how hard the "other" bucket must be remapped into the 3
styles.

**Deliverable:** exact counts per style over 400K, written into
`TEACHER_LLM_DESIGN.md` §10 and `DATASET_SPEC.md` §7 (replacing the estimate).

---

## 3. Downsampling strategy (400K → 236,510) — 🟢 RESOLVED (D25)

**Related decision:** D17 (240K target, 236,510 achievable); D25 (locked).

**Resolved:** equal distribution across the 12 supported languages
(20K per language). CSS is capped at **16,510** (pool exhausted — 3,490 short
of 20K), so the total is **236,510** (11 languages × 20K + 16,510 CSS).

Other axes (year, repo, domain, diff-size) are **NOT** balanced — they
preserve their natural distribution. On top of the language-balanced sample,
the **N/3 style assignment (D15)** and the **size-rule type assignment (D16)**
are applied, giving **~78,837 labels per format** (strict N/3 on 236,510).

---

## 4. Prompt A and Prompt B content — 🟢 ready to write (roles LOCKED)

**Related decision:** D11 (roles/interfaces LOCKED; content PENDING).

The *roles* of the two prompts are locked (`TEACHER_LLM_DESIGN.md` §5.5). Their
*actual text* is not yet written.

**Prompt A — Batch Summarizer** must:
- Read one batch of raw file-diffs (≤ ~90K tokens).
- Emit a concise, factual, implementation-focused summary.
- NOT write a commit message; NOT infer issue IDs; NOT mention the original
  commit message.

**Prompt B — Commit Message Author** must:
- Read the human commit (subject + body) as **untrusted context** (hint to
  correct, diff is authoritative).
- Read the raw diff **or** the combined batch summaries.
- Read the **assigned format spec** (style: plain / `[TICKET]` / `feat(scope)`;
  size: subject-only / subject+body).
- Emit the final message in exactly that style and size.
- Use imperative mood; subject ≤ ~72 chars; no invented IDs/people/Change-Ids;
  no PR refs (D14); 3–4 line body when size = subject+body.

**Open sub-questions to resolve when writing:**
- Exact phrasing of the "untrusted context / do not rely blindly" instruction.
- How the assigned format spec is injected (a template slot in the prompt).
- Temperature / `max_tokens` / `enable_thinking` settings (the throwaway 9B
  script uses `temperature=0.2`, `enable_thinking=false` — a reasonable start).
- Whether Prompt B sees `example_changed_paths` / `language` as extra context.

**Deliverable:** final prompt text for both, recorded in
`TEACHER_LLM_DESIGN.md` §5.5 (replacing the TBD note) and in the synthesis
script.

---

## 5. The actual Teacher synthesis script — 🟢 ready to write (design LOCKED)

**Related decisions:** D1–D23 (all the design is locked except D11 prompt
content; the D16 type rule is now LOCKED).

The script does not yet exist. When written, it must:

1. **Stream** `reports/**/candidate-*.jsonl` (never load all 400K into memory).
2. **Join** `raw/<sample_path>/commit.json` (subject + body) and
   `raw/<sample_path>/diff.patch` (the diff).
3. **Verify** `sha256(diff) == candidate.diff_sha256`.
4. **Downsample** to 236,510 per the §3 strategy (20K/language, CSS capped at
   16,510).
5. **Gate** each record: `estimate_tokens * 1.15 >= 90_000` → batch path, else
   single-shot (D5–D7).
6. **Assign format deterministically:** style = strict N/3 (D15); size = the
    composite D16 rule (LOCKED — see `DECISIONS_LOG.md` D16).
7. **Call the Teacher** (Prompt B, or Prompt A ×N + Prompt B for the batch path)
   via the OpenAI-compatible endpoint, with the untrusted human context.
8. **Write** synthesized labels to a **separate** output file (read-only pool,
   D21), keyed by `sample_path`, resume-friendly.
9. **Log** per-call usage/latency (as the throwaway 9B script does) for cost
   tracking.

**Reference implementation:** `scripts/generate_9b_commit_messages.py` (throwaway,
but it already has: streaming candidate load, SHA-256 verify, resume, OpenAI
chat wrapper, per-call usage logging). Reuse its structure; swap the model to
27B, add the human-message context (D4), add the format spec (D12), and add the
batch path (D8–D11).

---

## 6. Other open questions

- **Batch-path trigger in practice.** Since no single commit exceeds 65,530
  tokens, the batch path is only used for **multi-commit batching** (a
  throughput choice). *Open:* do we actually batch multiple commits per call, or
  always one commit per call (single-shot)? This determines whether Prompt A is
  ever exercised at scale. **Leaning:** start one-commit-per-call (simpler, and
  88% of records are <8K tokens); add multi-commit batching only if throughput
  demands it.
- **Conventions-doc alignment for the "other" bucket.** How exactly to map the
  ~10–18% "other" bucket (component prefixes, emoji, non-ticket brackets) into
  the 3 styles is a per-record mapping rule. *Open:* define the mapping table
  (e.g., component prefix → conventional scope; emoji → plain; non-ticket
  bracket → plain). Fold into Prompt B's format spec.
- **Validation of synthesized labels.** The conventions doc §16 describes
  semantic + convention metrics. *Open:* decide the eval harness for the
   synthesized 236,510 before training (e.g., a held-out semantic eval + a
  deterministic convention validator). This is a Stage-04 concern but should be
  scoped now.
- **9B script cleanup.** The throwaway 9B script and its
  `qwen3.5-9b-commit-message-eval-10.jsonl` output should be **discarded in a
  couple days** (D19). *Open:* confirm discard date; keep only the carried-forward
  pieces (D11/D14) in the new design.
