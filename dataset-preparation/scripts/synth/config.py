"""Constants for the Teacher LLM synthesis pipeline.

All values are derived from the locked design decisions in
``docs/DECISIONS_LOG.md`` (D1–D29) and ``docs/TEACHER_LLM_DESIGN.md``.
"""

from __future__ import annotations

from pathlib import Path

# ---------------------------------------------------------------------------
# Teacher LLM endpoints (D1, D24)
# ---------------------------------------------------------------------------
#: One endpoint per GPU.  Each server runs the identical model with
#: ``--max-concurrency 1`` (one in-flight request at a time), so requests are
#: distributed round-robin across all listed endpoints to use every GPU.
VLLM_ENDPOINTS: tuple[str, ...] = (
    "http://localhost:4567/v1",  # GPU 1
    "http://localhost:4568/v1",  # GPU 2
)
MODEL_NAME: str = "qwen3.8-27b"

# ---------------------------------------------------------------------------
# Token estimation (D5, D6, D7)
# ---------------------------------------------------------------------------
#: Divisor for the byte-to-token estimate.  ``utf8_bytes / 3.6`` is the
#: "nearly perfect middle" for code across common tokenizers (D5).
TOKEN_DIVISOR: float = 3.6

#: Safety buffer applied to the estimate before comparing to the threshold
#: (D6).  A 15 % buffer makes the gate trigger early — the safe direction.
TOKEN_SAFETY_FACTOR: float = 1.15

#: Working token threshold (D2).  Below the 150 K model window to leave
#: headroom for prompt overhead and the reserved output budget.
BATCH_THRESHOLD_TOKENS: int = 90_000

# ---------------------------------------------------------------------------
# Type assignment thresholds (D16, D28)
# ---------------------------------------------------------------------------
#: ``changed_lines > TYPE_THRESHOLD_HIGH`` → subject_and_body.
TYPE_THRESHOLD_HIGH: int = 27
#: ``changed_lines < TYPE_THRESHOLD_LOW`` → subject_only.
TYPE_THRESHOLD_LOW: int = 18

#: Fraction of records assigned to ``subject_and_body`` (0.30).  The remaining
#: 70 % are ``subject_only``.  Applied as a post-hoc quota on top of the D16
#: composite rule: after the per-record rule runs, the surplus above the quota
#: is demoted from ``subject_and_body`` to ``subject_only`` in deterministic
#: order (small diffs first, then gray-zone, then large diffs).  Mechanical
#: overrides (lockfile-only / binary patch) are always ``subject_only`` and
#: are never touched.
SUBJECT_AND_BODY_FRACTION: float = 0.30

# ---------------------------------------------------------------------------
# Supported languages (D26)
# ---------------------------------------------------------------------------
SUPPORTED_LANGUAGES: tuple[str, ...] = (
    "TypeScript",
    "C#",
    "Go",
    "Python",
    "Java",
    "C",
    "C++",
    "JavaScript",
    "Rust",
    "Kotlin",
    "HTML",
    "CSS",
)

# ---------------------------------------------------------------------------
# Dataset size (D17, D25)
# ---------------------------------------------------------------------------
#: Target per code language (D17).
PER_LANGUAGE_TARGET: int = 20_000
#: CSS pool is exhausted at 16 510 records (D25).
CSS_CAP: int = 16_510
#: Actual achievable total: 11 × 20 000 + 16 510 = 236 510 (D25).
TOTAL_TARGET: int = 236_510

# ---------------------------------------------------------------------------
# Prompts directory
# ---------------------------------------------------------------------------
#: The prompt template files live at ``<project_root>/prompts/``.
#: This file is at ``<root>/dataset-preparation/scripts/synth/config.py``,
#: so four ``.parent`` hops reach the project root.
PROMPTS_DIR: Path = Path(__file__).resolve().parent.parent.parent.parent / "prompts"

# ---------------------------------------------------------------------------
# Mechanical path patterns (D7)
# ---------------------------------------------------------------------------
#: If any changed path matches one of these regexes, the token estimate uses
#: a denser divisor (2.5 instead of 3.6) because generated/minified/lockfile
#: content packs more information per byte.
MECHANICAL_PATH_PATTERNS: tuple[str, ...] = (
    r"node_modules/",
    r"\.min\.",
    r"package-lock\.json",
    r"\.map$",
)
