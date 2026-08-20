# CONTEXT — resume file

**Current Task:** Design the Teacher LLM (Qwen 3.8 27B Q6) synthesis pipeline that turns the 400K-commit pool (`training-pool-v1`) into accurate training labels.

**Key Decisions:**
- We control output format (3 styles × 2 sizes, strict N/3, no mirroring, no 3× duplication); human commit = untrusted context; never invent IDs.
- Token gate `utf8_bytes/3.6 * 1.15 >= 90_000`; oversize → split-by-files + summarize (N+1 calls, Prompt A + B); target 240K (20K × 12 langs), actual 236,510 (CSS capped at 16,510).
- Read-only pool: stream `reports/**/candidate-*.jsonl` → join `raw/<sample_path>/` (SHA-256 verify); never load all 400K into memory.

**Next Steps:**
- ~~Derive the size-rule threshold from data~~ — **RESOLVED (D16)**: composite deterministic rule LOCKED (`changed_lines > 27` → body, `< 18` → subject-only, gray zone 18–27 → tiebreak; lockfile_only/binary force subject-only). See D16/D28 in `DECISIONS_LOG.md`.
- Exact 400K style count via streaming regex pass (conventions §13.3). Downsampling is RESOLVED (D25: 236,510).
- Write Prompt A/B + the synthesis script (design is LOCKED; see `TEACHER_LLM_DESIGN.md`).
