"""Formalizer: statement spec + sketch + premises -> first Lean source."""
from __future__ import annotations

from typing import List, Optional

from ..config import SETTINGS
from . import prompts
from .planner import Plan


def build(model: Optional[str] = None, tools=None):
    from google.adk.agents import LlmAgent  # type: ignore
    return LlmAgent(
        name="formalizer",
        model=model or SETTINGS.model_fast,   # cheap model for the first draft
        instruction=prompts.FORMALIZER,
        output_key="source",
        tools=tools or [],
    )


def stub(plan: Plan, premises: Optional[List] = None) -> str:
    """Offline: hand back the planner's skeleton verbatim (it already carries a `sorry`).
    The real agent fills in imports + a first attempt guided by the retrieved premises."""
    return plan.skeleton
