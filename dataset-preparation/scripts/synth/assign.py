"""Deterministic format-style and type assignment for Teacher LLM synthesis.

The pipeline assigns **exactly one** format per commit (D12):

* **Style** (D15) — strict N/3 distribution across ``plain``, ``ticket``,
  and ``conventional``.
* **Type / size** (D16) — composite deterministic rule based on
  ``changed_lines``, ``lockfile_only``, and ``binary_patch``.

Neither the style nor the type is inherited from the input commit's own
format (D13 — no mirroring).
"""

from __future__ import annotations

import random
from typing import Any

from synth import config

# ---------------------------------------------------------------------------
# Style keys (D15)
# ---------------------------------------------------------------------------
_STYLE_ORDER: tuple[str, ...] = ("plain", "ticket", "conventional")


# ---------------------------------------------------------------------------
# Style assignment — strict N/3 (D15)
# ---------------------------------------------------------------------------
def assign_style(records: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    """Assign a format style to each record using a strict N/3 split.

    The three styles (``plain``, ``ticket``, ``conventional``) are
    distributed as evenly as possible: each gets ``n // 3`` slots and the
    remainder (``n % 3``) is distributed one-per-style in the fixed order
    ``plain → ticket → conventional``.

    The style list is shuffled with *seed* before assignment, so the
    mapping from record → style is deterministic and reproducible.

    Args:
        records: Candidate records.  Each record is mutated in place with an
            ``assigned_style`` key.
        seed: Integer seed for the shuffle.

    Returns:
        The same list (mutated).
    """
    n = len(records)
    if n == 0:
        return records

    per = n // 3
    remainder = n % 3

    styles: list[str] = []
    for style in _STYLE_ORDER:
        styles.extend([style] * per)

    # Distribute the remainder one-per-style in fixed order.
    for i in range(remainder):
        styles.append(_STYLE_ORDER[i])

    rng = random.Random(seed)
    rng.shuffle(styles)

    for record, style in zip(records, styles, strict=False):
        record["assigned_style"] = style

    return records


# ---------------------------------------------------------------------------
# Type assignment — composite deterministic rule (D16, LOCKED)
# ---------------------------------------------------------------------------
def assign_type(record: dict[str, Any]) -> str:
    """Apply the D16 composite rule to decide the output size.

    Rule (evaluated in order, first match wins):

    1. ``lockfile_count == files_changed`` (lockfile-only, D28) **or**
       ``binary_patch`` → ``"subject_only"``.
    2. ``changed_lines > TYPE_THRESHOLD_HIGH`` (27) → ``"subject_and_body"``.
    3. ``changed_lines < TYPE_THRESHOLD_LOW`` (18) → ``"subject_only"``.
    4. Gray zone (18–27) → ``"subject_and_body"`` if the input has a body,
       else ``"subject_only"``.

    Args:
        record: Candidate record.  Must contain ``files_changed``,
            ``changed_lines``, ``lockfile_count``, ``binary_patch``, and
            ``has_body``.

    Returns:
        ``"subject_only"`` or ``"subject_and_body"``.
    """
    files_changed = int(record.get("files_changed") or 0)
    lockfile_count = int(record.get("lockfile_count") or 0)
    changed_lines = int(record.get("changed_lines") or 0)
    binary_patch = bool(record.get("binary_patch"))
    has_body = bool(record.get("has_body"))

    # Step 1 — mechanical overrides (D16 step 1, D28).
    lockfile_only = files_changed > 0 and lockfile_count == files_changed
    if lockfile_only or binary_patch:
        return "subject_only"

    # Step 2 — large diffs get a body.
    if changed_lines > config.TYPE_THRESHOLD_HIGH:
        return "subject_and_body"

    # Step 3 — small diffs stay subject-only.
    if changed_lines < config.TYPE_THRESHOLD_LOW:
        return "subject_only"

    # Step 4 — gray zone: tiebreak with the input's body presence.
    return "subject_and_body" if has_body else "subject_only"


def _apply_subject_only_quota(
    records: list[dict[str, Any]],
    seed: int,
    completed_types: dict[str, str] | None = None,
) -> None:
    """Downgrade ``subject_and_body`` → ``subject_only`` to hit the target ratio.

    The D16 composite rule alone yields roughly 57 % ``subject_and_body`` /
    43 % ``subject_only`` on the current pool.  This post-hoc pass enforces
    ``config.SUBJECT_AND_BODY_FRACTION`` (default 0.30) so that
    ``subject_only`` commits carry a clear majority (~70 : 30).

    When *completed_types* is provided (resume mode), already-synthesized
    commits are counted at their **stored** type rather than their newly
    computed type.  This prevents the quota from demoting a record whose
    output file already exists with a different type — which would break the
    final dataset ratio on resume.

    Demotion order (deterministic, small diffs first):

    1. Gray-zone diffs (``TYPE_THRESHOLD_LOW <= changed_lines <=
       TYPE_THRESHOLD_HIGH``) with a body — demoted first.
    2. Large diffs (``changed_lines > TYPE_THRESHOLD_HIGH``) — demoted last,
       only if tier 1 cannot supply enough.

    Within each tier the records are shuffled deterministically with *seed*
    before demotion, so the choice is reproducible.  Mechanical overrides
    (lockfile-only / binary patch) are already ``subject_only`` and are never
    touched.

    If the effective count of ``subject_and_body`` is already at or below the
    quota, nothing changes.

    Args:
        records: Records already mutated by :func:`assign_types` (each has an
            ``assigned_type`` key).  Mutated in place.
        seed: Integer seed for the deterministic shuffle.
        completed_types: Optional mapping of ``sample_path`` → stored
            ``assigned_type`` for already-successful outputs.  When present,
            those records are excluded from demotion and counted at their
            stored type.
    """
    n = len(records)
    if n == 0:
        return

    target_sab = int(n * config.SUBJECT_AND_BODY_FRACTION)

    # Count subject_and_body using stored types for completed records.
    sab_count = 0
    sab_indices: list[int] = []
    for i, r in enumerate(records):
        sp = r.get("sample_path", "")
        effective_type = (
            completed_types.get(sp, r["assigned_type"])
            if completed_types
            else r["assigned_type"]
        )
        if effective_type == "subject_and_body":
            sab_count += 1
            # Only non-completed records are eligible for demotion.
            if not (completed_types and sp in completed_types):
                sab_indices.append(i)

    if sab_count <= target_sab:
        return

    # Tier 1 — gray zone (18–27 lines).
    gray = [
        i
        for i in sab_indices
        if config.TYPE_THRESHOLD_LOW
        <= int(records[i].get("changed_lines") or 0)
        <= config.TYPE_THRESHOLD_HIGH
    ]
    # Tier 2 — large diffs (> 27 lines).
    large = [
        i
        for i in sab_indices
        if int(records[i].get("changed_lines") or 0) > config.TYPE_THRESHOLD_HIGH
    ]

    rng = random.Random(seed)
    rng.shuffle(gray)
    rng.shuffle(large)

    excess = sab_count - target_sab
    to_demote: set[int] = set()

    for tier in (gray, large):
        if excess <= 0:
            break
        take = min(excess, len(tier))
        to_demote.update(tier[:take])
        excess -= take

    for i in to_demote:
        records[i]["assigned_type"] = "subject_only"


def assign_types(
    records: list[dict[str, Any]],
    seed: int = 42,
    completed_types: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Apply :func:`assign_type` to every record, then enforce the type ratio.

    Each record is mutated in place with an ``assigned_type`` key.  After the
    per-record D16 rule, :func:`_apply_subject_only_quota` demotes a
    deterministic subset of ``subject_and_body`` records (gray-zone first,
    then large diffs) to ``subject_only`` so the overall split matches
    ``config.SUBJECT_AND_BODY_FRACTION`` (default 30 % subject+body / 70 %
    subject-only).

    Args:
        records: Candidate records.
        seed: Integer seed for the deterministic quota shuffle.
        completed_types: Optional mapping of ``sample_path`` → stored
            ``assigned_type`` for already-successful outputs (resume mode).

    Returns:
        The same list (mutated).
    """
    for record in records:
        record["assigned_type"] = assign_type(record)
    _apply_subject_only_quota(records, seed, completed_types)
    return records
