# Teacher LLM Synthesis Pipeline — Design

**Status:** Design phase (LOCKED decisions marked ✅; PENDING items in `OPEN_ITEMS.md`)
**Last updated:** 2026-08-20
**This is the most important document in the project. Read it fully.**

---

## 0. TL;DR

We have a 400K-commit pool of real, balanced, quality-filtered git diffs. The
human-written commit messages that ship with them are noisy, low-quality, and
format-inconsistent. Rather than train on those, we **synthesize accurate
training labels** with a powerful **Teacher LLM (Qwen 3.8 27B Q6)**, one commit at
a time.

The Teacher reads the **raw diff** plus the **human commit message as untrusted
context**, and produces an accurate commit message **in a format we assign
deterministically** (not the format the input used). The target is **240K**
labels (20K × 12 languages); CSS is capped at 16,510 (pool exhausted), making
the **actual total 236,510**.

```
┌────────────────────────────────────────────────────────────────────┐
│  For each selected commit (streamed from training-pool-v1):        │
│                                                                    │
│   reports/candidate record  ──►  raw/diff.patch  +  commit.json    │
│   (metrics, size flags)         (the diff, the human msg)          │
│                    │                                                │
│                    ▼                                                │
│        TOKEN GATE  (estimate_tokens * 1.15 >= 90_000 ?)            │
│          ┌─────────┴──────────┐                                    │
│          ▼ single-shot        ▼ batch path                          │
│     Prompt B (author)     Prompt A ×N (batch summaries)            │
│     (diff → message)       → combine → Prompt B (summaries → msg)  │
│          └─────────┬──────────┘                                    │
│                    ▼                                                │
│        FORMAT ASSIGN (deterministic)                                │
│          style: plain | [TICKET] | feat(scope)   (strict N/3)      │
│          size:   subject-only | subject+body    (composite rule,   │
│                                          D16 — LOCKED)             │
│                    ▼                                                │
│        training record:  (diff  ─►  synthesized message)            │
└────────────────────────────────────────────────────────────────────┘
```

---

## 1. Purpose and why we synthesize

**The problem.** Real-world commit messages are low-quality training labels:

- Many are terse, generic, or wrong ("update", "fix stuff", "WIP", "fixup!").
- They carry repository-specific noise we do *not* want the model to learn:
  trailing PR refs `(#47475)`, bot phrasing, emoji-only subjects, ticket
  boilerplate.
- Their **format distribution is skewed and inconsistent** across the 89
  repositories. A few large repos dominate.
- ~10–18% don't even fit the 3-style model cleanly (see §8, "the other bucket").

**The solution.** Use a much stronger model (27B vs. the ~2B target) as a
*teacher* to write accurate, clean, training-worthy messages. The teacher:

1. Grounds itself in the **raw diff** (the only source of truth).
2. Uses the **human commit message as a hint to correct**, never the source.
3. Emits content in **exactly the format we assign** — so the training labels
   are accurate *and* format-controlled.

This is the classic **distillation / synthetic-label** approach: a strong model
teaches a small model on high-quality, controlled labels.

> The conventions doc (`commit_message_conventions_support.md`) central principle —
> *"separate understanding the change from formatting the message"* — is applied
> here at dataset-construction time.
> The Teacher does the "understanding" (diff → semantics); the deterministic
> format assignment does the "formatting".

---

## 2. Teacher model

| Property | Value |
|---|---|
| Model | **Qwen 3.8 27B Q6** |
| Context window | **150K+ tokens** |
| Working threshold | **90,000 tokens** (safety margin under the window) |
| Serving | OpenAI-compatible `/chat/completions` endpoint |

The 90K threshold is a deliberate safety margin: even though the model can take
150K+, we gate at 90K so that prompt overhead, the reserved output budget, and
the token-estimation error all fit comfortably inside the window.

> **Note on the throwaway 9B script.** The existing `generate_9b_commit_messages.py`
> uses a Qwen 9B model. That is a disposable experiment (see
> `PROJECT_OVERVIEW.md` §4). The real Teacher is 27B. The 9B script's
> "do not add an issue/ticket ID" instruction is carried forward as a good
> practice (Decision D14).

---

## 3. Input per commit

For each commit the Teacher receives:

| Input | Source | Role |
|---|---|---|
| **Raw git diff** | `raw/<slug>/<commit_id>/diff.patch` | **Ground truth.** No preprocessing. SHA-256 verified against the candidate record's `diff_sha256`. |
| **Human-written commit message** | `raw/<slug>/<commit_id>/commit.json` (`subject`, `body`) | **Untrusted context.** A hint to correct, never the source of truth. |
| **Candidate metrics** | `reports/<slug>/candidate-*.jsonl` | Size/complexity flags used for gating and format assignment. |

### 3.1 The diff is raw, with no preprocessing

The diff is fed to the Teacher **as-is**. We do not truncate, reformat, strip
headers, or split it before the token gate. Rationale: the Teacher is a 27B
model with a 90K working budget; most records are far below it (mean 4,592
tokens, 88% under 8K). Preprocessing would add complexity without benefit for
the vast majority of records.

### 3.2 The human message is untrusted context

The human commit message is included, but the Teacher is given a **strict
instruction**: treat it as a *hint to correct*, not the source of truth. The
diff is authoritative. If the human message contradicts the diff, the diff wins.
This lets the Teacher rescue bad human messages while still benefiting from the
occasional good one (e.g., a correct ticket reference that the diff alone cannot
reveal).

> This is different from the throwaway 9B script, which deliberately does *not*
> pass the human message at all ("do not mention the original commit message").
> Passing it as untrusted context is a deliberate upgrade: it lets the Teacher
> keep genuine work-item references the diff cannot supply, while still being
> bound to the diff for content.

---

## 4. Token estimation (no real tokenizer — for speed)

We do **not** run a real tokenizer over the 400K corpus to gate records. That
would be slow. Instead we estimate tokens from byte length.

### 4.1 The formula

```
tokens ≈ utf8_bytes / 3.6
```

- **Why 3.6:** Across common tokenizers, `chars/3.6` is the "nearly perfect
  middle" for code. Qwen 3.8 27B Q6's large vocabulary puts it in the ~4.2
  chars/token regime, so dividing by 3.6 is well-calibrated (a slight
  under-estimate, which is the *safe* direction — see §4.3).
  *(Source: Vaishnavi research.)*

### 4.2 The gate

```
if estimate_tokens * 1.15 >= 90_000:
    → batch path (oversize handling, §5)
else:
    → single-shot (Prompt B on the raw diff)
```

The **1.15 safety factor** (15% buffer) multiplies the estimate before comparing
to the 90K threshold. Combined with the low-biased estimate, this makes the gate
trigger *early* — i.e., we send a record to the (more expensive but correct)
batch path slightly before it would truly overflow. That is the safe direction:
we prefer an occasional unnecessary batch call over an overflowed prompt.

### 4.3 Guards

| Guard | Trigger | Effect |
|---|---|---|
| **Generated/minified path** | A changed path matches a regex like `*/node_modules/*`, `*.min.js`, `package-lock.json` | Use a **per-file divisor of 2.5** (not 3.6) for that file — generated/minified/lockfile content is denser per byte. |
| **Binary patch present** | `binary_patch == true` in the candidate record | Add a **flat +2,048 tokens** to the estimate. |

### 4.4 Cost

Applying the estimation + gate across the **entire 400K corpus costs ~1–3
seconds** (it is pure byte-length arithmetic, no model calls). This is why we
can afford to gate every record individually.

> **Important finding.** The pool is **already hard-capped at 65,530 tokens per
> record** — the selection process (stage 03) excluded anything larger
> (`max_context_tokens: 65536`, `training_context_limit_exceeded` quality
> exclusion, 10,269 records). Therefore **NO individual commit exceeds the 90K
> gate.** The batch path (§5) is only relevant if the Teacher ever **batches
> multiple commits per API call**. See §5.4.

---

## 5. Oversize handling (batch / split / summarize)

This section describes the path taken when a unit of work exceeds the 90K
token budget. Given §4.4, a single commit never does — so in practice this path
is used to **batch multiple commits into one Teacher call** (a throughput
optimization), or as a future-proofing safety net.

### 5.1 Threshold and strategy

- **Threshold:** 90,000 tokens.
- **If a unit exceeds it:** split into batches → generate a **batch-specific
  summary per chunk** → combine the summaries → generate the final commit
  message.

### 5.2 Splitting unit — Option A (by files)

Batches are formed **by files**: group the diff's files into batches that each
fit within the ~90K budget. This keeps each batch self-contained (whole files,
not torn hunks), which makes the per-batch summary coherent.

**Fallback:** if a *single file* exceeds 90K on its own, cut *within* that file
so the batch still fits. (Rare — and, per §4.4, currently impossible given the
65,530 per-record cap.)

### 5.3 Cost model — N+1 calls

An oversized unit costs **N + 1 Teacher calls**:

- **N** calls of **Prompt A** (one per batch, each summarizing that batch of
  file-diffs).
- **1** call of **Prompt B** (the final combine: reads the N batch summaries
  and emits the final commit message).

### 5.4 When the batch path is actually used

Because no single commit exceeds 65,530 tokens, the batch path is **not**
triggered by individual oversized diffs. It exists for:

1. **Multi-commit batching** — if we choose to send several small commits in one
   call to improve throughput, the combined payload could exceed 90K and would
   need the split/summarize/combine treatment.
2. **Future-proofing** — if the per-record cap is ever raised or the Teacher
   model's context is reduced, the gate + batch path already handle it.

### 5.5 The two system prompts

Two prompts are needed. **Content is not yet written (PENDING — see
`OPEN_ITEMS.md`)**; this section fixes their *roles* and *interfaces*.

#### Prompt A — Batch Summarizer

| | |
|---|---|
| **Role** | Summarize one batch of file-diffs into a batch-specific summary. |
| **Input** | One batch of raw file-diffs (whole files, ≤ ~90K tokens). |
| **Output** | A concise, factual, implementation-focused summary of what that batch of files changes. No commit message, no invented IDs. |
| **Analog** | The "summary" stage of the throwaway 9B script (carried forward). |

#### Prompt B — Commit Message Author

| | |
|---|---|
| **Role** | Write the final commit message. |
| **Input** | The human-written commit (untrusted context) **+** (either the raw diff **or** the combined batch summaries) **+** the assigned format spec (style + size). |
| **Output** | The final commit message in exactly the assigned style and size. |
| **Analog** | The "message" stage of the throwaway 9B script, upgraded: it now also receives the human message as untrusted context and an explicit format spec. |

**Key invariant:** Prompt B is the *only* stage that sees the human message and
the assigned format. Prompt A never sees either — it only summarizes code.

---

## 6. Output format — WE control it (NOT mirroring)

This is the single most consequential design decision. **The Teacher does NOT
mirror the input commit's format.** We assign exactly **one** format per commit,
deterministically. This is documented in depth as Decision D15 and the
"other bucket" problem in §8.

### 6.1 Three styles

| # | Style | Pattern | Example |
|---|---|---|---|
| 1 | **Plain text** | `<imperative summary>` | `Prevent stale cache entries after logout` |
| 2 | **Ticket prefix** | `[PREFIX-NUMBER] <msg>` — ticket ID **generated** by the Teacher (not extracted, not a placeholder) | `[KSRTC-4567] Refresh expired access tokens` |
| 3 | **Conventional** | `feat(scope) <msg>` | `feat(auth): refresh expired access tokens` |

> **Ticket style (style 2) — D29.** The Teacher **generates** a plausible
> ticket ID; the human commits contain no ticket IDs to extract. Format
> (LOCKED): `[PREFIX-NUMBER]` where PREFIX is 3-8 uppercase letters (A-Z, no
> digits), separator is one hyphen, and NUMBER is 3-8 digits. The prefix should
> look like a plausible project/team acronym; the number like a plausible
> ticket sequence. No other shapes. This is the ONE controlled exception to the
> anti-hallucination rules (see D29 in `DECISIONS_LOG.md`).

### 6.2 Two sizes

| Size | Output |
|---|---|
| **subject-only** | One subject line. |
| **subject+body** | Subject line + blank line + a 3–4 line body. |

That is **3 styles × 2 sizes = 6 possible label shapes**. Each commit gets
exactly **one** shape.

### 6.3 No 3× duplication

Each commit is assigned **exactly one** format. We do **not** render the same
diff into all three styles (the "multi-render augmentation" the conventions doc
describes in §14.4 is *not* our approach here). One commit → one label. This
avoids inflating the corpus with duplicate semantic evidence and keeps the
dataset honest.

---

## 7. Style assignment and type decision

### 7.1 Style assignment — strict N/3

The three styles are distributed as **strictly evenly as possible**: each style
gets **~1/3 of the dataset**.

- At **236,510** labels (240K target; CSS capped at 16,510): **~78,837 per style**.
- At the full **400K** pool: **~133,333 per style** (not the current target).

The assignment is deterministic pipeline logic (e.g., a stable round-robin or a
hashed assignment keyed by `sample_path`), so it is reproducible and
reproducible under re-runs.

> Rationale: the natural corpus distribution is heavily skewed toward plain
> (~47–53%) and conventional (~25–35%), with ticket-prefix rare (~6–10%). If we
> mirrored, the model would over-learn plain and under-learn ticket/conventional.
> Strict N/3 forces balanced style coverage. See §8.

### 7.2 Type (size) decision — composite deterministic rule (D16, LOCKED)

Whether a commit gets **subject-only** vs **subject+body** is decided by a
**composite deterministic rule**, **not** inherited blindly from the input
commit's `message_format` / `has_body`. The rule is **LOCKED** (Decision D16 in
`DECISIONS_LOG.md`).

**The rule (evaluated in order):**

1. Force **subject-only** if the `lockfile_only` flag
   (`lockfile_count == files_changed`) OR `binary_patch == true`.
2. Else, if `changed_lines > 27` → **subject+body**.
3. Else, if `changed_lines < 18` → **subject-only**.
4. Else (gray zone 18–27) → tiebreak with the input `has_body`.

> The `lockfile_only` flag — not `lockfile_count > 0` — is used for the
> override, so mixed commits that touch a lockfile *alongside* real code are not
> over-aggressively forced to subject-only. See D28 in `DECISIONS_LOG.md`
> (lockfile_count is multi-ecosystem: 13 filenames across JS/TS, Go, Rust,
> Python, Ruby, PHP).

**Data-analysis findings (the rationale for the rule shape):**

- `changed_lines` is the **best single size signal**: Spearman 0.135 vs the
  input's body-presence, ~56% accuracy at the chosen threshold (T=22.5).
- Body-presence is a **weak, noisy** function of diff size — the cumulative
  body-rate only swings ~8 pts across the full `changed_lines` range. So a
  pure threshold cannot be relied on; the gray-zone tiebreaker and the
  mechanical-diff overrides (lockfile_only / binary) carry the real weight.
- The **gray zone (18–27)** is ~**8.23%** of the pool — small enough that the
  input `has_body` tiebreaker is a cheap, low-risk fallback for just those
  records.

- **Threshold for the rule: LOCKED** — `changed_lines > 27` → body,
  `< 18` → subject-only, gray zone 18–27 → tiebreak. See `OPEN_ITEMS.md` §1
  (now RESOLVED) and D16 / D28 in `DECISIONS_LOG.md`.

---

## 8. Why NOT pure format-mirroring (Ranjitha's critical finding)

This is the *reason* §6/§7 exist. **Pure mirroring — copying the input commit's
format — would poison the training data.** Here's why.

### 8.1 The "other" bucket

The real corpus has a **~10–18% "other" bucket** that doesn't fit the 3-style
model (plain / ticket / conventional) cleanly:

- **Bracketed scope tags that aren't tickets:** `[CC]`, `[noop]`, `[compiler]`,
  `[LayoutNG]`.
- **Component/subsystem prefixes:** `reactor: ...`, `metrics: ...`.
- **Emoji-only subjects:** `:evergreen_tree:`, `:lipstick: #47475`.
- **Trailing `(#NNNN)` PR refs:** near-universal on GitHub, and **orthogonal to
  style** (they attach to any style).

### 8.2 What mirroring would teach

If we mirrored the input format, the model would learn to emit:

- **PR refs** `(#47475)` — which it cannot know in deployment and which we
  explicitly do *not* want invented.
- **Emoji** subjects — not a style we want the model to default to.
- **Bot phrasing** — automation noise.
- **Inconsistent ticket placement** — bracketed, suffixed, colon-separated, etc.

That is training-data poisoning: the model would reproduce noise and
un-knowable metadata instead of accurate, clean, format-controlled messages.

### 8.3 The solution

**We control the format.** The Teacher writes accurate *content*; the pipeline
assigns a clean, known *format* (one of the 3 styles × 2 sizes). The "other"
bucket is mapped into the 3 styles (e.g., a component prefix becomes a
conventional scope; a non-ticket bracketed tag is dropped in favor of the plain
style). PR refs are never emitted (the diff cannot supply a PR number, and we
do not invent one — Decision D14).

> The conventions doc's detection regexes (§13.3) are the tool for *recognizing*
> which bucket an input commit is in (used by the style-assignment and by the
> pending exact-400K style count). See `OPEN_ITEMS.md` §2.

---

## 9. Dataset size

| Scenario | Labels | Per style (N/3) |
|---|---:|---:|
| **Target** | **240,000** (20K × 12 languages) | ~80,000 |
| **Actual achievable (LOCKED, D25)** | **236,510** | **~78,837** |

**Target 240K, actual 236,510.** The downsampling strategy is **RESOLVED**
(Decision D25, `OPEN_ITEMS.md` §3): equal distribution across the 12 supported
languages (20K per language), but CSS is capped at **16,510** because the pool
is short by 3,490 CSS records. Other axes (year, repo, domain, diff-size) are
**not** balanced — they preserve their natural distribution.

> The full 400K pool remains available if 236,510 labels ever prove
> insufficient, but the locked plan is 236,510.

---

## 10. Dataset structure (source of labels)

The Teacher reads from `training-pool-v1`. Full schemas and verbatim samples are
in `DATASET_SPEC.md`. Summary:

| File | Role |
|---|---|
| `reports/<slug>/candidate-NNNNN.jsonl` | **RICHEST record.** PRIMARY INPUT. Has `subject`, `has_body`, `diff_tokens`, `files_changed`, `changed_lines`, size flags, `diff_sha256`. 400K records, 89 repo dirs, 1000-record shards. |
| `raw/<slug>/<commit_id>/commit.json` | Ground truth. `repository`, `commit_id`, `language`, `committed_at`, `subject`, `body`. |
| `raw/<slug>/<commit_id>/diff.patch` | The diff, SHA-256-verified against `diff_sha256`. |
| `selection-index.jsonl` | 400K lines; one per selected commit. `sample_path`, `message_format`, `source_shard`/`source_line`, `selection_rank`. No subject. |

**Join key:** `sample_path` = `<short-slug>/<commit_id>`.

**Read pattern (streaming):** stream `reports/**/candidate-*.jsonl`; for each
record, join `raw/<sample_path>/commit.json` (for the body) and
`raw/<sample_path>/diff.patch` (for the diff). **Never load all 400K into
memory.**

### Format distribution (exact, from `selection-summary.json`)

| `message_format` | Count | Share |
|---|---:|---:|
| `subject_only` | 195,103 | 48.8% |
| `subject_and_body` | 204,897 | 51.2% |

> This is the *input* commit's own type — used only as the tiebreaker in §7.2,
> not as the label's size.

### Diff size distribution (exact, from `selection-summary.json`)

| `context_bucket` | Count | Share |
|---|---:|---:|
| 0–8k | 352,000 | 88.0% |
| 8k–32k | 40,000 | 10.0% |
| 32k–64k | 8,000 | 2.0% |
| 64k–128k | 0 | hard-excluded |

- **Effective per-record cap:** 65,530 tokens (`max_context_tokens: 65536`).
- **Mean:** 4,592 tokens.
- **Total:** 1,836,991,623 tokens.

### Style distribution (ESTIMATED from ~130-record sample; exact count PENDING)

| Style | Estimated share |
|---|---:|
| plain | ~47–53% |
| conventional | ~25–35% |
| ticket-prefix | ~6–10% |
| "other"/ambiguous | ~10–18% |

> The exact 400K style count is pending a streaming regex pass using the
> conventions-doc §13.3 regexes. See `OPEN_ITEMS.md` §2.

---

## 11. Open items / next steps

Tracked in detail in `OPEN_ITEMS.md`. In order:

1. ~~**Size threshold for the type rule**~~ — **RESOLVED** (D16: composite
    deterministic rule, LOCKED). See §7.2 and D16 / D28 in `DECISIONS_LOG.md`.
2. **Exact 400K style count** — streaming regex pass.
3. ~~**Downsampling strategy**~~ — **RESOLVED** (D25: 20K/language, CSS capped
    at 16,510, total 236,510).
4. **Prompt A and Prompt B content.**
5. **The actual Teacher synthesis script.**
