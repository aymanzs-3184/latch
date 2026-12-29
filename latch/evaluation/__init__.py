"""Evaluation harness, metrics and the eval gate. See docs/plans/evaluation.md.

The single-case runner uses latch.jobs.logic (pure helpers shared with production).
Batch metrics, reporting and the gate are separate implementation phases.
"""

from .runner import CaseResult, Components, run_case

__all__ = ["CaseResult", "Components", "run_case"]
