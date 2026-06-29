"""Planner: NL claim -> statement spec + have-skeleton + search hints."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from ..config import SETTINGS
from . import prompts


@dataclass
class Plan:
    statement: str                     # the exact Lean theorem signature
    sketch: str
    skeleton: str                      # Lean source with `have … := by sorry` steps
    hints: List[str] = field(default_factory=list)


def build(model: Optional[str] = None, tools=None):
    """Construct the real ADK LlmAgent. Imported lazily so the package works without ADK."""
    from google.adk.agents import LlmAgent  # type: ignore
    return LlmAgent(
        name="planner",
        model=model or SETTINGS.model_strong,
        instruction=prompts.PLANNER,
        output_key="plan",            # written into shared session state for downstream agents
        tools=tools or [],
    )


def stub(claim: str) -> Plan:
    """Deterministic offline planner so the loop runs without Gemini.

    Produces a syntactically plausible skeleton with a single `sorry`. The mock oracle
    only checks for open holes, so this is enough to exercise the full loop; the real
    ADK agent replaces this with a genuine formalization."""
    name = "auto_thm"
    statement = f"theorem {name} : True := by"   # placeholder; real planner emits the claim
    skeleton = f"import Mathlib\n\n{statement}\n  sorry  -- {claim}\n"
    return Plan(statement=statement, sketch=f"Restate and prove: {claim}",
                skeleton=skeleton, hints=_keyword_hints(claim))


def _keyword_hints(claim: str) -> List[str]:
    c = claim.lower()
    hints = []
    for kw, area in (("prime", "Nat.Prime"), ("divis", "Nat.dvd"), ("coprime", "Nat.Coprime"),
                     ("irrational", "Irrational"), ("sum", "Finset.sum"), ("mod", "ZMod")):
        if kw in c:
            hints.append(area)
    return hints or ["Nat", "Int"]
