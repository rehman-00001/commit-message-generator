# Decisions Log

**Scope:** Every design decision made for the Teacher LLM synthesis pipeline and
the dataset it consumes. This is the "why" document — `TEACHER_LLM_DESIGN.md`
is the "what".
**Last updated:** 2026-08-20 (D29 added)

**Status legend:**

- ✅ **LOCKED** — decided and final; do not change without a new decision here.
- ⏳ **PENDING** — decided in principle but a concrete value/content is still to
  be derived.
- ⛔ **SUPERSEDED** — replaced by a later decision (link given).

All decisions below are dated **2026-08-20** (the current design session), unless
a decision is explicitly noted as inherited from an earlier analysis.

---

## D1. Teacher LLM = Qwen 3.8 27B Q6 (150K+ context) ✅

- **Decision:** Use **Qwen 3.8 27B Q6** as the Teacher LLM for label synthesis.
  (Model name corrected per D24; originally written as "Qwen 3 27B".)
- **Rationale:** A 27B model is strong enough to write accurate, diff-grounded
  commit messages, while a 150K+ context window lets it absorb large diffs in a
  single call for the common case.
- **Alternatives considered:** Qwen 9B (the throwaway experiment's model) — too
  weak for high-quality labels at scale; a much larger model — unnecessary cost
  given 150K already covers the 65,530-token per-record cap.
- **Status:** ✅ LOCKED

## D2. Working token threshold = 90,000 ✅

- **Decision:** Gate at **90K tokens** (not the full 150K window).
- **Rationale:** Safety margin for prompt overhead, the reserved output budget,
  and token-estimation error. 88% of records are under 8K tokens, so the 90K
  gate is rarely the binding constraint for a single commit.
- **Alternatives considered:** 150K (no margin — risky); 32K (would force
  unnecessary batch processing).
- **Status:** ✅ LOCKED

## D3. Input = raw diff, no preprocessing ✅

- **Decision:** Feed the **raw git diff** to the Teacher with **no
  preprocessing** (no truncation, reformatting, header stripping, or pre-splitting).
- **Rationale:** The 27B model with a 90K budget handles most records (mean
  4,592 tokens) in one shot. Preprocessing adds complexity without benefit for
  the overwhelming majority, and risks corrupting the diff.
- **Alternatives considered:** Truncate to a fixed token budget (loses fidelity);
  strip `diff --git`/`index`/`@@` headers (saves little, risks parse issues).
- **Status:** ✅ LOCKED

## D4. Human commit message passed as untrusted context ✅

- **Decision:** Include the human-written commit message (subject + body) in the
  Teacher's input, with a **strict instruction** to treat it as a *hint to
  correct*, not the source of truth. The diff is authoritative.
- **Rationale:** A good human message sometimes carries information the diff
  cannot supply (e.g., a genuine work-item reference, the "why"). Passing it as
  context lets the Teacher rescue good messages while discarding bad ones.
- **Alternatives considered:** Omit it entirely (the throwaway 9B script's
  approach) — loses the occasional useful signal; treat it as the source of
  truth — would copy all its noise and errors.
- **Status:** ✅ LOCKED. (Note: this *upgrades* the throwaway 9B behavior.)

## D5. Token estimation via `utf8_bytes / 3.6` (no real tokenizer) ✅

- **Decision:** Estimate tokens as `utf8_bytes / 3.6`. Do **not** run a real
  tokenizer over the corpus for gating.
- **Rationale:** `chars/3.6` is the "nearly perfect middle" for code across
  tokenizers (Vaishnavi research). Qwen 3.8 27B Q6's large vocab is in the ~4.2
  chars/token regime, so 3.6 is well-calibrated. It is a ~1–3 second cost over
  the entire 400K corpus vs. an expensive full-tokenizer pass.
- **Bias:** LOW (under-estimates), which is the **safe** direction — compensated
  by the 1.15 buffer in D6.
- **Alternatives considered:** Real Qwen tokenizer (accurate but slow at 400K
  scale); `chars/4` (too high for Qwen's vocab, over-estimates → late gate).
- **Status:** ✅ LOCKED

## D6. Gate = `estimate_tokens * 1.15 >= 90_000` (15% safety factor) ✅

- **Decision:** Apply a **1.15 buffer** to the estimate before comparing to the
  90K threshold.
- **Rationale:** The estimate is low-biased; the buffer makes the gate trigger
  *early*, so we prefer an occasional unnecessary batch call over an overflowed
  prompt. Safe direction.
- **Alternatives considered:** 1.0 (no buffer — relies on the estimate being
  exact, which it isn't); 2.0 (too conservative — sends too much to the batch
  path).
- **Status:** ✅ LOCKED

## D7. Guards: generated/minified divisor 2.5; binary patch +2048 ✅

- **Decision:**
  - If a changed path matches a generated/minified/lockfile regex
    (`*/node_modules/*`, `*.min.js`, `package-lock.json`, …), use a **per-file
    divisor of 2.5** instead of 3.6 for that file.
  - If `binary_patch` is present, add a **flat +2,048 tokens** to the estimate.
- **Rationale:** Generated/minified/lockfile content is denser per byte than
  hand-written code, so 3.6 under-estimates it. Binary patches have a fixed,
  non-trivial cost.
- **Alternatives considered:** No guards (would under-estimate dense files and
  could overflow); a real tokenizer for just the flagged files (defeats the
  speed point).
- **Status:** ✅ LOCKED

## D8. Oversize path = batch / split / summarize ✅

- **Decision:** When a unit of work exceeds 90K: **split into batches →
  generate a batch-specific summary per chunk → combine summaries → generate the
  final commit message.**
- **Rationale:** A single 27B call cannot exceed ~90K tokens. Splitting keeps
  every call under budget while preserving full coverage via summaries.
- **Alternatives considered:** Truncate the overflow (loses information);
  drop the record (wastes a selected commit).
- **Status:** ✅ LOCKED

## D9. Splitting unit = Option A (by files) ✅

- **Decision:** Form batches **by files** — group whole files into batches that
  each fit the ~90K budget. **Fallback:** if a single file exceeds 90K on its
  own, cut *within* that file.
- **Rationale:** Whole-file batches are self-contained and make each batch
  summary coherent. Cutting mid-hunk (the alternative) produces incoherent
  fragments that summarize poorly.
- **Alternatives considered:** Option B — split by fixed token chunks (simpler
  but tears hunks); split by logical change (not mechanically determinable).
- **Status:** ✅ LOCKED

## D10. Oversized unit costs N+1 Teacher calls ✅

- **Decision:** An oversized unit costs **N + 1** calls: N × Prompt A (batch
  summaries) + 1 × Prompt B (final combine).
- **Rationale:** This is the direct consequence of D8 (N summaries + 1 combine).
  Documented explicitly so throughput/cost is predictable.
- **Alternatives considered:** — (this is a derived fact, not a choice).
- **Status:** ✅ LOCKED (derived)

## D11. Two system prompts: Prompt A (summarizer) + Prompt B (author) ✅

- **Decision:** Two distinct prompts. **Prompt A** summarizes one batch of
  file-diffs → batch summary (never sees the human message or format). **Prompt
  B** writes the final message from (human message, untrusted) + (raw diff OR
  combined summaries) + (assigned format spec).
- **Rationale:** Separates the "understand the code" concern (A) from the
  "format the message" concern (B), matching the conventions doc's central
  principle. Prompt B is the only stage that sees the human message and the
  assigned format.
- **Alternatives considered:** One monolithic prompt (couples understanding and
  formatting, harder to control, can't be reused for the batch path).
- **Status:** ✅ LOCKED (roles/interfaces). **Content: ⏳ PENDING** (see
  `OPEN_ITEMS.md` §4).

## D12. Output format: WE control it — 3 styles × 2 sizes, exactly one per commit, no 3× duplication ✅

- **Decision:** The Teacher does **not** mirror the input commit's format. The
  pipeline assigns **exactly one** format per commit from **3 styles
  (plain / `[TICKET]` / `feat(scope)`) × 2 sizes (subject-only /
  subject+body)**. No multi-render (3× duplication).
- **Rationale:** See D13 (why not mirroring) and D14 (no invented identifiers).
  One label per commit keeps the dataset honest and avoids duplicate semantic
  evidence.
- **Alternatives considered:** Mirror input format (poisons data, D13);
  multi-render augmentation (conventions doc §14.4) — inflates corpus with
  duplicates, not our approach.
- **Status:** ✅ LOCKED

## D13. Why NOT pure mirroring — the "other bucket" problem ✅

- **Decision:** Do **not** mirror the input commit's format.
- **Rationale:** The corpus has a **~10–18% "other" bucket** that doesn't fit
  the 3-style model: non-ticket bracketed tags (`[CC]`, `[noop]`, `[compiler]`,
  `[LayoutNG]`), component prefixes (`reactor:`, `metrics:`), emoji-only
  subjects (`:evergreen_tree:`, `:lipstick: #47475`), and trailing `(#NNNN)` PR
  refs (near-universal on GitHub, orthogonal to style). Mirroring would teach
  the model to emit PR refs, emoji, and bot phrasing — training-data poisoning.
- **Alternatives considered:** Pure mirroring (rejected — poisoning);
  mirroring with a post-hoc cleanup pass (still lets the model learn the noise
  before cleanup; rejected).
- **Status:** ✅ LOCKED. (This is Ranjitha's critical finding.)

## D14. Never invent identifiers ✅

- **Decision:** The Teacher must **never invent** ticket/issue IDs, people,
  Change-Ids, or breaking-change claims. PR refs are never emitted.
- **Rationale:** A diff cannot supply a PR/ticket number; inventing one is
  hallucination. The deployment model has no way to know these. This carries
  forward the throwaway 9B script's "do not add an issue/ticket ID" instruction,
  which is correct for the primary objective.
- **Alternatives considered:** Allow the model to carry over a ticket from the
  untrusted human message only when present (permitted — D4 allows *keeping* a
  genuine reference the human supplied, but never *inventing* one).
- **Status:** ✅ LOCKED

## D15. Style assignment = strict N/3 ✅

- **Decision:** Distribute the three styles **strictly evenly** — ~1/3 each
  (236,510 → ~78,837 per style; 400K → ~133,333 per style). Deterministic
  (stable round-robin or hash of `sample_path`).
- **Rationale:** The natural distribution is skewed (plain ~47–53%, conventional
  ~25–35%, ticket ~6–10%). Strict N/3 forces balanced style coverage so the
  model doesn't over-learn plain and under-learn the rarer styles.
- **Alternatives considered:** Preserve natural distribution (skewed coverage);
  weight by some quality heuristic (unjustified, less predictable).
- **Status:** ✅ LOCKED

## D16. Type (subject-only vs subject+body) = composite deterministic rule ✅

- **Decision:** The type is decided by a **composite deterministic rule**
  evaluated in order. **Not** inherited blindly from the input.

  Rule (evaluated in order):
  1. Force **subject-only** if the `lockfile_only` flag
     (`lockfile_count == files_changed`) OR `binary_patch == true`.
  2. Else, if `changed_lines > 27` → **subject+body**.
  3. Else, if `changed_lines < 18` → **subject-only**.
  4. Else (gray zone 18–27) → tiebreak with the input `has_body`.
- **Rationale:** `changed_lines` is the best single size signal (Spearman 0.135,
  accuracy 56% at T=22.5). Body-presence is a weak, noisy function of diff size
  (cumulative body-rate only swings ~8 pts across the full range). The
  gray-zone tiebreaker and the mechanical-diff overrides carry the real weight.
- **Alternatives considered:**
  - **(A)** Pure inherited type from input — rejected, doesn't account for diff
    size.
  - **(B)** Single threshold with no tiebreaker — rejected, 56% accuracy too low
    without the tiebreaker.
  - **(C)** Dual-signal rule — deferred, single signal + tiebreaker is sufficient
    for v1.
- **Status:** ✅ LOCKED

## D17. Dataset size = 240K target (20K × 12 languages), 236,510 achievable ✅

- **Decision:** The target is **240,000** labels (20K × 12 supported languages),
  but CSS is short by 3,490 records in the pool (only **16,510** CSS records
  exist), so the **actual total is 236,510** (11 languages × 20K + 16,510 CSS).
  Expand to the full 400K pool only if training on 236,510 is unsatisfactory.
- **Rationale:** 20K per language gives balanced language coverage; the CSS
  shortfall is a pool fact, not a policy choice. 236,510 keeps synthesis cost
  bounded while staying within 1.5% of the 240K target.
- **Alternatives considered:** Start at 400K (expensive, slower to iterate);
  start smaller (e.g., 50K) — too small to be representative.
- **Supersession note:** originally "start 200K, expand to 400K"; refined in
  this session to 240K target / 236,510 achievable (see D25).
- **Status:** ✅ LOCKED

## D18. Smart distribution = assign formats so all 3 styles are equal ✅

- **Decision:** The label distribution is the "smart distribution": formats are
  assigned so all three styles are equally represented (this is D15's N/3 made
  concrete at the dataset level).
- **Rationale:** Same as D15 — balanced style coverage.
- **Alternatives considered:** — (restatement of D15 at the dataset level).
- **Status:** ✅ LOCKED

## D19. The 9B script is a throwaway; discard in a couple days ✅

- **Decision:** Treat `generate_9b_commit_messages.py` (the two-stage
  summary→message 9B eval) as a **throwaway experiment**, NOT production. It
  will be discarded in a couple of days.
- **Rationale:** It was a quick smoke test of the synthesis concept on a 10-sample
  draw with a 9B model. The real pipeline is the 27B Teacher (D1).
- **Carry-forward:** Its "do not add an issue/ticket ID" instruction (D14) and
  its two-stage summary/message structure (D11) are carried forward as good
  practice.
- **Alternatives considered:** Keep it as the production path (wrong model,
  sample size, and it omits the human-message context of D4).
- **Status:** ✅ LOCKED (SUPERSEDED as the production path; retained only as a
  reference for D11/D14)

## D20. Dataset read pattern = stream, never load all 400K into memory ✅

- **Decision:** The Teacher script **streams** `reports/**/candidate-*.jsonl`,
  joining `raw/<sample_path>/` per record. It never loads all 400K records into
  memory.
- **Rationale:** The pool is ~1.84B diff-tokens; loading it all is infeasible.
  Streaming keeps memory flat and is resumable.
- **Alternatives considered:** Load into a DataFrame (infeasible at 400K × large
  diffs); SQLite in-memory index (defeats the point).
- **Status:** ✅ LOCKED

## D21. The dataset is read-only for the Teacher script ✅

- **Decision:** The Teacher script **never mutates** the pool. It reads
  `reports/**/candidate-*.jsonl` + `raw/<sample_path>/` and writes synthesized
  labels to a **separate** output file.
- **Rationale:** The pool is a shared, expensive artifact (built by stages
  01–03). Mutating it risks corrupting the source of truth.
- **Alternatives considered:** Write labels back into the candidate records
  (couples the pool to the label policy; rejected).
- **Status:** ✅ LOCKED

## D22. Join key = `sample_path` = `<short-slug>/<commit_id>` ✅

- **Decision:** Records are joined across files by `sample_path`, which is
  `<short-slug>/<commit_id>` (e.g., `avalonia/05878ba7...`).
- **Rationale:** `sample_path` appears in both the selection index and the
  candidate records, and maps directly to the `raw/<short-slug>/<commit_id>/`
  directory. It is the stable, unambiguous key.
- **Alternatives considered:** `commit_id` alone (ambiguous — the same SHA
  could appear under different slugs across repos); `repository` + `commit_id`
  (works but `sample_path` already encodes both and matches the raw layout).
- **Status:** ✅ LOCKED

## D23. reports/ is the PRIMARY input (richest record) ✅

- **Decision:** The Teacher's primary input is the
  `reports/<slug>/candidate-NNNNN.jsonl` record (not the selection index),
  joined to `raw/` for the diff and body.
- **Rationale:** The candidate record is the **richest**: it has `subject`,
  `has_body`, `diff_tokens`, `files_changed`, `changed_lines`, size flags,
  `diff_sha256` — everything needed for gating (D5–D7) and format assignment
  (D15, D16). The selection index has only `message_format`, `sample_path`,
  `source_shard`/`source_line`, `selection_rank` (no subject).
- **Alternatives considered:** Drive off the selection index (lacks the size
  metrics needed for gating/assignment).
- **Status:** ✅ LOCKED

## D24. Teacher LLM model name = Qwen 3.8 27B Q6 ✅

- **Decision:** The Teacher LLM is **Qwen 3.8 27B Q6** (correction from the
  earlier "Qwen 3 27B" naming used in D1).
- **Rationale:** The deployed model is Qwen 3.8 27B in Q6 quantization; docs
  must name it exactly.
- **Alternatives considered:** — (naming correction, not a design choice).
- **Status:** ✅ LOCKED

## D25. Dataset size = 240K target, 236,510 achievable ✅

- **Decision:** Target is **240K** (20K × 12 languages). CSS is capped at
  **16,510** (pool exhausted — 3,490 short of 20K), making the actual total
  **236,510**. Format assignment is strict N/3 on the actual total:
  **~78,837 per format**.
- **Rationale:** Equal per-language distribution is the locked downsampling
  strategy; the CSS cap is a pool fact. N/3 applies to the actual total so all
  three styles stay balanced.
- **Alternatives considered:** Top up CSS from other languages (breaks language
  balance); accept the 3,490 shortfall (chosen).
- **Status:** ✅ LOCKED

## D26. Canonical 12 supported languages ✅

- **Decision:** The 12 supported languages are: **TypeScript, C#, Go, Python,
  Java, C, C++, JavaScript, Rust, Kotlin, HTML, CSS**. The `language` field in
  the dataset is clean — 1:1 mapping, no case issues, no nulls.
- **Rationale:** Confirmed from 3 sources and matches `DEFAULT_LANGUAGES` in
  `04_build_balanced_training_pool.py`. `non-code` (48,000 records in the 400K
  pool) is NOT a supported language and is excluded from the 236,510.
- **Alternatives considered:** — (factual confirmation, not a choice).
- **Status:** ✅ LOCKED

## D27. Playwright disabled — shell-only script execution ✅

- **Decision:** Playwright is **DISABLED**. All scripts must be written to disk
  and executed in shell (bash), never in a browser. Standing constraint for all
  work on this project.
- **Rationale:** Browser-based script execution is unavailable/unreliable in
  this environment; bash is the only supported execution path.
- **Alternatives considered:** — (environment constraint).
- **Status:** ✅ LOCKED

## D28. `lockfile_count` is multi-ecosystem; type-rule override uses `lockfile_only` ✅

- **Decision:** `lockfile_count` is **multi-ecosystem** (13 filenames: JS/TS
  npm/yarn/pnpm/bun, Go `go.sum`, Rust `cargo.lock`, Python poetry/pipfile, Ruby
  `gemfile`, PHP `composer`). The type-rule override (D16, step 1) uses the
  `lockfile_only` flag (`lockfile_count == files_changed`), **NOT**
  `lockfile_count > 0`, to avoid over-aggressively forcing subject-only on mixed
  commits that touch a lockfile alongside real code.
- **Rationale:** A lockfile touched *alongside* real code changes is a normal,
  meaningful commit that should still get a body. Only a commit that touches
  *nothing but* lockfiles is mechanical enough to force subject-only. Using
  `> 0` would mis-classify those mixed commits.
- **Alternatives considered:** `lockfile_count > 0` (over-aggressive — forces
  subject-only on mixed commits); a per-ecosystem whitelist in the rule (the
  count already encodes the ecosystems, so a flag is simpler).
- **Status:** ✅ LOCKED

## D29. Ticket/JIRA format (style 2) — the Teacher GENERATES a plausible ticket ID ✅

- **Decision:** The existing human-written commits do not contain ticket IDs.
  The Teacher must **generate** one intentionally when the assigned style is the
  ticket style. This is the **ONE controlled exception** to the anti-
  hallucination rules, applying **ONLY to the ticket-ID token** (not to factual
  claims about code).

  **Format (LOCKED, no other shapes):** `[PREFIX-NUMBER]` where:
  - PREFIX = 3-8 uppercase letters (A-Z, no digits)
  - separator = one literal hyphen `-`
  - NUMBER = 3-8 digits (0-9, no letters)

  The Teacher freely generates any plausible prefix (not from a fixed list).
  The prefix should look like a plausible project/team acronym. The number
  should look like a plausible ticket sequence. No other shapes: no suffixes, no
  sub-numbers, no mixed formats, no spaces.
- **Rationale:** A ticket ID is a formatting token, not a factual claim about
  the code. The model is trained to produce the SHAPE of a ticket-prefixed
  commit; a plausible fake ID is what a real one looks like. This
  "controlled hallucination" is correct for training purposes.
- **Alternatives considered:**
  - **(A)** Fixed list of project symbols — rejected, restricts the model to a
    few symbols.
  - **(B)** `[TICKET]` placeholder — rejected, teaches the model to emit a
    literal placeholder instead of a realistic ID.
  - **(C)** Extract from human commit — rejected, the human commits don't have
    ticket IDs.
- **Status:** ✅ LOCKED

---

## Index by status

| Status | Decisions |
|---|---|
| ✅ LOCKED | D1, D2, D3, D4, D5, D6, D7, D8, D9, D10, D12, D13, D14, D15, D16, D17, D18, D19, D20, D21, D22, D23, D24, D25, D26, D27, D28, D29 |
| ⏳ PENDING (value/content) | D11 (prompt content) |
| ⛔ SUPERSEDED | D19 (superseded as the production path; retained as reference) |
