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
    ADK agent generates these with Gemini; both feed the same best-of-N selection. ORDER
    matters: the orchestrator only compiles the first `best_of_n`, so the most-likely closer
    for the detected shape leads. The hintless competition closers (`nlinarith`, `positivity`,
    `gcongr`) sit here; the LLM repair agent supplies the hint-bearing variants when needed."""
    raw = target.goal_state or ""
    goal = raw.lower()
    cands: List[str] = []
    if tactic_suggestion:
        cands.append(tactic_suggestion)

    has_ineq = any(s in raw for s in ("≤", "<", "≥", ">"))
    has_dvd = ("∣" in raw) or ("dvd" in goal)
    has_eq = "=" in raw
    has_cast = ("↑" in raw) or ("cast" in goal)
    has_arith = has_dvd or has_ineq or any(s in raw for s in ("+", "-", "*", "%", "^"))

    if has_cast:                          # normalize coercions FIRST — norm_cast may close outright;
        cands += ["norm_cast", "push_cast"]  # push_cast reshapes ↑(k+1)->↑k+1 for the next tactic
    if has_ineq:                          # competition inequalities: try nonlinear first
        cands += ["nlinarith", "linarith", "positivity", "gcongr"]
    if has_dvd:
        cands += ["omega", "decide"]
    if has_eq and not has_ineq:           # ring / field identities
        cands += ["ring", "field_simp", "ring_nf"]
    if has_arith:
        cands += ["omega", "norm_num"]
    if premises:                          # retrieved lemmas, verbatim
        cands += [f"exact {p.name}" for p in premises[:2] if getattr(p, "name", "")]
    # general fallbacks; `aesop` (Mathlib's strong hint-less closer) after cheap `simp`
    cands += ["simp", "aesop", "decide", "exact?"]

    seen, out = set(), []                 # de-dup, preserve order
    for c in cands:
        if c and c not in seen:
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
