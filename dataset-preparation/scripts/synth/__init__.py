"""Teacher LLM synthesis pipeline for commit-message-generator.

Turns the 400 K-commit ``training-pool-v1`` into accurate, format-controlled
training labels using the Qwen 3.8 27B Q6 Teacher LLM.

Design: ``docs/TEACHER_LLM_DESIGN.md``
Decisions: ``docs/DECISIONS_LOG.md`` (D1–D29)
"""

from synth.main import main

__all__ = ["main"]
