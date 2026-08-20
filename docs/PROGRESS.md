# Progress Report — commit-message-generator

**Status:** ✅ **READY FOR FULL RUN**
**Last updated:** 2026-08-20
**Phase:** Dataset preprocessing / label synthesis (Stage 05a)

---

## 1. Executive Summary

**What it is.** commit-message-generator is an ML system that trains a small
(~2B-parameter) encoder-decoder model to generate high-quality,
conventional-style commit messages from raw git diffs.

**Where we are.** We are in the **dataset preprocessing / label synthesis**
phase. The 400K-commit pool (`training-pool-v1`) already exists and is
balanced; the work in this session was to build the **Teacher LLM synthesis
pipeline** that turns that pool into accurate, format-controlled training
labels.

**What we accomplished in this session.**
- Ran a full project analysis and locked **29 design decisions (D1–D29)** in
  `DECISIONS_LOG.md` — the entire pipeline is now spec-complete.
- Wrote **6 documentation files** and **5 prompt files** (3 prompts A/B/C +
  shared anti-hallucination block + README), production-ready with worked
  examples and 9 anti-hallucination rules.
- Built the modular **`synth` package (10 modules)** and ran a **10/10-pass
  live smoke test** against the real vLLM Teacher endpoint.

**Current status: READY FOR FULL RUN.** The pipeline is implemented,
dry-run-tested, and live-smoke-tested. The only remaining step is the full
236,510-commit synthesis run, which is gated only on a few scheduling
decisions (concurrency, Deepika gate timing).

**Key numbers.** Target **236,510** commits (20K × 11 languages + 16,510
CSS) · **12** supported languages · **3** styles × **2** types ·
**10/10** smoke-test commits synthesized successfully with 0 errors and 0
format drift.

---

## 2. What We Did (chronological narrative)

The story of the session, in the order it happened.

### 2.1 Project Analysis & Understanding

Ranjitha analyzed the codebase and established the lay of the land:

- The system is a **5-stage pipeline**: (01) collect repositories, (02)
  parse/extract commits, (03) build a balanced training pool, (04) train the
  encoder-decoder, (05) generate labels. Stages 01–03 and 04 are implemented;
  the current work is the real Stage 05.
- A **400K-commit pool** (`training-pool-v1`) already exists and is balanced
  across 89 repositories.
- There is a **9B throwaway script**
  (`generate_9b_commit_messages.py`) — a small two-stage (summary → message)
  experiment against a Qwen 9B model over a 10-sample draw.

User corrections that shaped the framing:

- **Stage 05b (the 9B script) is throwaway** — it will be discarded in a couple
  of days. It is *not* the production path. Only two of its practices are
  carried forward: the "do not add a ticket ID" instruction (D14) and the
  two-stage summary/message structure (D11).
- **We are in dataset-preprocessing**, not model training.
- **The pool is 400K commits** (not a smaller sample).
- **Human commit messages are low-quality** — terse, generic, noisy, and
  format-inconsistent. We will **not** train on them directly.
- **We will synthesize with a Teacher LLM** to produce accurate,
  format-controlled labels (the classic distillation / synthetic-label
  approach).

### 2.2 Design Decisions (the Q&A session)

The session's core was a Q&A session where each design question was resolved
and logged in `DECISIONS_LOG.md`. The decisions, in the order they were made:

1. **Teacher LLM = Qwen 3.8 27B Q6** (D1, D24). Corrected from an earlier
   "Qwen 3 27B" naming — the deployed model is Qwen 3.8 27B in Q6 quantization.
   150K+ context window.
2. **Input = raw diff + human commit as untrusted context** (D3, D4). The diff
   is the only source of truth; the human message is a *hint to correct*, never
   the source.
3. **Token estimation = `utf8_bytes / 3.6` + a 1.15 safety factor** (D5, D6).
   Vaishnavi researched tokenizer characteristics; `chars/3.6` is the "nearly
   perfect middle" for code, and the 1.15 buffer makes the gate trigger early
   (the safe direction). No real tokenizer is run over the corpus.
4. **Oversize handling = split by files, N+1 calls, 3 prompts** (D8–D11).
   When a unit exceeds 90K tokens: split into batches by whole files (with a
   line-cut fallback), generate one **Prompt B** (summarizer) per batch, then
   one **Prompt C** (from-summaries) to combine. Cost = N + 1 calls.
5. **Format control: WE control the format** (D12, D13). 3 styles
   (plain / `[TICKET]` / `feat(scope)`), **no mirroring** of the input commit's
   format (the ~10–18% "other" bucket would poison the data — Ranjitha's
   critical finding), and **no 3× duplication** (one label per commit).
6. **Style assignment = strict N/3** (D15). Each style gets ~1/3 of the
   dataset, deterministically.
7. **Type (size) decision = the D16 composite rule** (D16, D28). A
   deterministic rule, not inherited from the input: (1) force subject-only if
   `lockfile_only` or `binary_patch`; (2) `changed_lines > 27` → body;
   (3) `changed_lines < 18` → subject-only; (4) gray zone 18–27 → tiebreak with
   the input's `has_body`.
8. **Dataset size = 240K target, 236,510 achievable** (D17, D25). 20K per
   language across 12 languages, but CSS is capped at 16,510 (pool exhausted —
   3,490 short).
9. **12 languages confirmed** (D26). Canonical list: TypeScript, C#, Go,
   Python, Java, C, C++, JavaScript, Rust, Kotlin, HTML, CSS. `non-code` is
   excluded.
10. **Downsampling = equal distribution** (D25). 20K per language; CSS capped.
11. **Playwright DISABLED** (D27). All scripts written to disk and executed in
    shell (bash) — never in a browser. A standing, non-negotiable constraint.
12. **Ticket ID: the Teacher GENERATES one** (D29). For the ticket style, the
    Teacher generates a plausible `[PREFIX-NUMBER]` ID (3–8 uppercase letters +
    hyphen + 3–8 digits). This is the ONE controlled exception to the
    anti-hallucination rules — a formatting token, not a factual claim.
13. **Output structure = `synthesised/<repo-slug>/<commit_id>/`** with 4 files
    (`diff.patch`, `original_commit_message.txt`,
    `synthesised_commit_message.txt`, `metadata.json`).

### 2.3 Documentation

Six documentation files were created and then updated multiple times as
decisions locked (model name, dataset size, D16 rule, D24–D29):

| File | Role |
|---|---|
| `docs/CONTEXT.md` | Short resume file (<20 lines) for a fresh session |
| `docs/PROJECT_OVERVIEW.md` | What the project is, tech stack, pipeline stages, invariants |
| `docs/TEACHER_LLM_DESIGN.md` | The most important doc — the full Stage 05 design |
| `docs/DECISIONS_LOG.md` | Every design decision + rationale (D1–D29) |
| `docs/DATASET_SPEC.md` | The 400K pool spec: schemas, join key, read pattern, all counts |
| `docs/OPEN_ITEMS.md` | Everything still pending/undecided |

### 2.4 Prompt Design & Creation

- Ranjitha designed **3 prompts (A / B / C)** with full anti-hallucination
  rules.
- Nandhini created **5 prompt files** under `prompts/`:
  `prompt_a_direct.md`, `prompt_b_summarize.md`,
  `prompt_c_from_summaries.md`, `shared_instructions.md`, and `README.md`.
- Ranjitha reviewed the drafts and found **4 MAJOR issues + 5
  anti-hallucination gaps**.
- Nandhini applied **11 fixes**: worked examples, imperative mood, word
  budget, consistency, README disambiguation, rules 8–9, anti-hedging, and
  body scope-creep control.
- **Final state:** 9 anti-hallucination rules in A/C, 5 in B, worked examples
  included, production-ready.

> Note on naming: this directory uses a **3-prompt** naming (A/B/C) because the
> design doc's "Prompt B" (Commit Message Author) is two different prompts
> depending on its input (raw diff vs. combined summaries), so it is split into
> two files. `prompts/README.md` documents the mapping.

### 2.5 Data Analysis

- **Ranjitha — language distribution:** 12 languages + `non-code` (48,000
  records). CSS is short by 3,490 (only 16,510 records in the pool).
- **Nandhini — type threshold analysis:** `changed_lines` is the best single
  size signal (Spearman 0.135, ~56% accuracy at the chosen threshold). Gray
  zone is 18–27 `changed_lines`. This analysis **derived the D16 rule**.
- **Ranjitha — `lockfile_count` investigation:** 13 filenames across JS/TS, Go,
  Rust, Python, Ruby, PHP ecosystems. The type-rule override uses the
  `lockfile_only` flag (`lockfile_count == files_changed`), not `> 0` (D28).
- **Ranjitha — SQLite analysis:** Stage 04 uses a disposable SQLite index for
  7-dimension allocation; the synth package does *not* need it. A memory bug
  was found in `main.py` (it loads all 400K records into memory, a D20
  violation) but is acceptable with 30GB+ RAM — flagged for later.

### 2.6 Synthesis Script (the `synth` package)

Nandhini built a **modular synth package (10 modules)** under
`dataset-preparation/scripts/synth/`:

| Module | Responsibility |
|---|---|
| `__init__.py` | Package marker; exposes `main` |
| `__main__.py` | `python -m synth` entry point |
| `config.py` | All constants derived from D1–D29 (endpoint, token divisor, thresholds, languages, sizes) |
| `pool.py` | Pool streaming, ground-truth read, downsampling (D25), limit |
| `assign.py` | Style assignment (N/3, D15) and type assignment (D16 rule) |
| `tokens.py` | Token estimation (D5/D7), batching gate (D2/D6), diff splitting (D9) |
| `prompt.py` | Load + render the A/B/C prompt templates (placeholder substitution) |
| `teacher.py` | vLLM call (retry + exponential backoff), sanity check, synthesis orchestration |
| `output.py` | 4-file-per-commit output writing, metadata, resume check |
| `main.py` | CLI + orchestration (ThreadPoolExecutor, dry-run, progress, final summary) |

**Features:**
- Pool streaming (`reports/**/candidate-*.jsonl`), SHA-256-verified join to
  `raw/<sample_path>/`.
- Downsampling to **236,510** (20K/language, CSS capped at 16,510).
- Style assignment (strict N/3) and type assignment (D16 composite rule).
- Token estimation + batching gate (D5–D7).
- Prompt rendering (A/B/C) with placeholder validation.
- vLLM call with retry (3) + exponential backoff (1s/2s/4s) on 429/5xx/timeout.
- Sanity check (rejects empty / refusal output).
- Output writing: 4 files per commit under `synthesised/<slug>/<commit_id>/`.
- Resume support (skips commits with `synthesis_status == "success"`).
- Concurrency via `ThreadPoolExecutor` (default 4 workers).
- Dry-run mode (assignment summary + a sample rendered prompt, no LLM calls).

**Dry-run smoke test: PASS** — loaded 400K, downsampled to 236,510, assigned
styles/types, rendered a sample Prompt A. No LLM calls made.

### 2.7 Live Smoke Test

Ran `python -m synth --limit 10 --verbose`:

- **vLLM endpoint confirmed up** at `localhost:3456/v1`, model
  `qwen38-27b-q6-155k`.
- **10/10 commits synthesized successfully, 0 errors, ~63s end-to-end.**
- **Quality:** 0 format drift, 0 grounding failures, 0 ticket-ID failures, 0
  hedging, 0 preamble. All subjects in imperative mood, all ≤72 chars.
- Sample outputs (ticket, conventional, plain) all correct — synthesized
  messages were often **more detailed** than the originals.
- **Verdict: PASS — ready for full run.**

**Minor observation:** the batch path (Prompt B + C) was **not exercised** —
all 10 commits used Prompt A (max diff 58K tokens < 90K gate). This is
expected: the pool's per-record cap is 65,530 tokens, so no single commit
crosses the gate (see `prompts/README.md`, "Batch path — currently
unreachable").

---

## 3. What's Done (checklist)

| # | Item | Status |
|---|---|---|
| 1 | Project analysis & understanding | ✅ done |
| 2 | All 29 design decisions (D1–D29) | ✅ LOCKED |
| 3 | 6 documentation files created & maintained | ✅ done |
| 4 | 3 prompt files (A/B/C) + shared + README | ✅ production-ready |
| 5 | 9 anti-hallucination rules (A/C) + 5 (B) + worked examples | ✅ done |
| 6 | D16 type rule derived from data | ✅ done |
| 7 | D29 ticket-ID generation | ✅ done |
| 8 | 12 languages confirmed, 236,510 target | ✅ done |
| 9 | `synth` package (10 modules) | ✅ built & dry-run tested |
| 10 | Live smoke test (10 commits) | ✅ PASS |
| 11 | Output structure defined (4 files per commit) | ✅ done |

---

## 4. What's Pending / Next Steps

| # | Item | Notes |
|---|---|---|
| 1 | **Full run: 236,510 commits** — the main event | Command: `PYTHONPATH=dataset-preparation/scripts python3 -m synth --verbose` (or `--concurrency 8` for faster). Est. ~30–40 h at 4-way, ~15–20 h at 8-way. |
| 2 | Deepika quality gate on the synth package | Self-gate passed; formal gate pending (no code changes expected). |
| 3 | Batch path (Prompt B + C) — untested | Will **not** trigger on this dataset (65,530-token cap < 90K gate). Dead code for this run; keep for future-proofing. |
| 4 | Memory optimization (streaming downsample) | D20 violation — acceptable with 30GB+ RAM. Fix later if the pool grows. |
| 5 | Exact 400K style count | Lower priority now that we control format. |
| 6 | Post-synthesis validation | Format check, grounding spot-check, dedup check on the 236,510 messages. |
| 7 | Post-synthesis dataset build | Build the training dataset from the `synthesised/` folder. |

---

## 5. Key Metrics & Numbers

| Metric | Value |
|---|---|
| Pool | 400,000 commits (12 languages + non-code) |
| Target | **236,510** (20K × 11 + 16,510 CSS) |
| Styles | 3 (plain, ticket, conventional) × 2 types (subject_only, subject_and_body) |
| Style split | ~78,837 per style (N/3) |
| Type split | ~54% subject_only / ~46% subject_and_body (D16 rule) |
| Teacher | Qwen 3.8 27B Q6 (27.3B params, Q6_K, 158K context) at `localhost:3456/v1` |
| Smoke test | 10/10 pass, 0 errors, ~63s, 0 format drift, 0 grounding failures |
| Full-run estimate | 15–40 hours depending on concurrency |

---

## 6. File Inventory

Files created/modified in this session:

**Docs (created, then updated as decisions locked):**
- `docs/CONTEXT.md`
- `docs/PROJECT_OVERVIEW.md`
- `docs/TEACHER_LLM_DESIGN.md`
- `docs/DECISIONS_LOG.md` (D1–D29)
- `docs/DATASET_SPEC.md`
- `docs/OPEN_ITEMS.md`

**Prompts (created, then updated with fixes):**
- `prompts/prompt_a_direct.md`
- `prompts/prompt_b_summarize.md`
- `prompts/prompt_c_from_summaries.md`
- `prompts/shared_instructions.md`
- `prompts/README.md`

**Synth package (created):**
- `dataset-preparation/scripts/synth/__init__.py`
- `dataset-preparation/scripts/synth/__main__.py`
- `dataset-preparation/scripts/synth/config.py`
- `dataset-preparation/scripts/synth/pool.py`
- `dataset-preparation/scripts/synth/assign.py`
- `dataset-preparation/scripts/synth/tokens.py`
- `dataset-preparation/scripts/synth/prompt.py`
- `dataset-preparation/scripts/synth/teacher.py`
- `dataset-preparation/scripts/synth/output.py`
- `dataset-preparation/scripts/synth/main.py`

**Output (created):**
- `dataset-preparation/outputs/synthesised/` — 10 commits from the smoke test
  (one directory per commit, each with 4 files).

**This report:**
- `docs/PROGRESS.md` (this file)

---

## 7. Open Questions / Decisions Needed

1. **When to start the full run?** Now, after the Deepika gate, or after the
   memory fix?
2. **Concurrency level for the full run?** 4 (default) or 8 (faster)?
3. **Fix the D20 memory bug before the full run?** Acceptable with 30GB+ RAM,
   but a design violation.
4. **Test the batch path (B + C)?** Won't trigger on this dataset, so likely
   skip.
5. **Post-synthesis validation plan?** What's the concrete plan for validating
   the 236,510 messages before training?

---

## 8. Resume Point

If this session is interrupted, pick up here:

- The `synth` package is **built and smoke-tested** (10/10 live, dry-run PASS).
- **Next action is the full run:**
  ```
  PYTHONPATH=dataset-preparation/scripts python3 -m synth --verbose --concurrency 8
  ```
- Use `--resume` to skip already-completed commits if the run is interrupted.
- **Monitor the output directory:**
  `dataset-preparation/outputs/synthesised/` — one subdirectory per commit,
  each containing `diff.patch`, `original_commit_message.txt`,
  `synthesised_commit_message.txt`, and `metadata.json`.
