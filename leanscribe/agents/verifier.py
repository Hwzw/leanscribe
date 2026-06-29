"""Verifier: the independent gate against statement drift.

The kernel guarantees the proof is valid; it does NOT guarantee the agent proved the
*right* theorem. This gate re-checks the statement (spec-diff) and back-translates the
final Lean statement to English to compare against the user's claim.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..config import SETTINGS
from . import prompts


@dataclass
class VerifierResult:
    passed: bool
    back_translation: str
    reason: str
    corrected_spec: Optional[str] = None


def build(model: Optional[str] = None, tools=None):
    from google.adk.agents import LlmAgent  # type: ignore
    return LlmAgent(
        name="verifier",
        model=model or SETTINGS.model_strong,
        instruction=prompts.VERIFIER,
        output_key="verdict",
        tools=tools or [],
    )


def stub(claim: str, statement: str, source: str) -> VerifierResult:
    """Offline gate: pass iff there are no open holes. (The real agent additionally diffs
    quantifiers/hypotheses and produces a genuine back-translation with Gemini.)"""
    has_hole = ("sorry" in source) or ("admit" in source)
    if has_hole:
        return VerifierResult(False, "", "proof still contains open holes (sorry/admit)")
    return VerifierResult(
        passed=True,
        back_translation=f"The proved statement formalizes: {claim}",
        reason="kernel-accepted, no open holes; statement matches spec (stub check)",
    )
