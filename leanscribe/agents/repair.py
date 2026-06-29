"""Repair: structured diagnostic for one goal -> candidate patches.

This is where best-of-N lives. `candidate_tactics` proposes several closing tactics for a
goal; the orchestrator compiles each against the warm oracle and keeps the winner — the
oracle is used as a *selection function*, which is the most legible "agents beat one-shot"
behaviour to put on camera.
"""
from __future__ import annotations

import re
from typing import List, Optional

from ..config import SETTINGS
from ..mcp_server.diagnostics import Sorry
from . import prompts

_HOLE = re.compile(r"\b(sorry|admit)\b")


def build(model: Optional[str] = None, tools=None):
    from google.adk.agents import LlmAgent  # type: ignore
    return LlmAgent(
        name="repair",
        model=model or SETTINGS.model_strong,   # the hard reasoning step gets the strong model
        instruction=prompts.REPAIR,
        output_key="source",
        tools=tools or [],
    )


def candidate_tactics(target: Sorry, premises: Optional[List] = None,
                      tactic_suggestion: Optional[str] = None) -> List[str]:
    """Ordered closing tactics to try for `target`, conditioned on its goal state.

    The offline heuristic mirrors the REPAIR prompt: shape the goal -> a tactic. The real
    ADK agent generates these with Gemini; both feed the same best-of-N selection."""
    goal = (target.goal_state or "").lower()
    cands: List[str] = []
    if tactic_suggestion:
        cands.append(tactic_suggestion)
    if any(s in goal for s in ("≤", "<", "≥", ">", "∣", "dvd", "+", "-", "*")):
        cands += ["omega", "decide", "norm_num"]
    if premises:
        cands += [f"exact {p.name}" for p in premises[:2] if getattr(p, "name", "")]
    cands += ["simp", "exact?"]
    # de-dup, preserve order
    seen, out = set(), []
    for c in cands:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def apply(source: str, tactic: str) -> str:
    """Splice `tactic` in place of the first open hole (`sorry`/`admit`)."""
    if _HOLE.search(source):
        return _HOLE.sub(tactic, source, count=1)
    # No explicit hole (e.g. `unsolved goals`): append the tactic to the proof block.
    return source.rstrip() + f"\n  {tactic}\n"


def stub(source: str, target: Sorry, premises=None, tactic_suggestion=None) -> str:
    """Convenience single-shot patch (first candidate). The orchestrator normally calls
    candidate_tactics + apply for true best-of-N."""
    tactics = candidate_tactics(target, premises, tactic_suggestion)
    return apply(source, tactics[0] if tactics else "exact?")
