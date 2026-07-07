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

# A candidate that is a WHOLE patched file, not a tactic. The live repair agent sometimes
# answers with a full corrected source; rather than mining its lines into bogus "tactics",
# the team wraps it with this marker and best-of-N scores the file as-is — the oracle
# judges it against the tactic candidates like any other.
FULL_SOURCE = "@@FULL_SOURCE@@\n"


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


def _insert_at_diagnostic(source: str, tactic: str, line: int) -> str:
    """Insert `tactic` as a continuation of the tactic block that a diagnostic points at.

    Lean reports `unsolved goals` at the line that OPENS the block whose goals were left
    open (a `by`, a `·` bullet, a `have … := by`), which can be arbitrarily deep inside the
    proof — appending at the end of the file lands the fix in the wrong scope (the exact
    failure the 2026-07-06 kernel trace exposed: 6 iterations of correctly-diagnosed
    candidates all rejected on placement). So: walk forward past every line more indented
    than the diagnostic line (that block's body), and insert AFTER the body's last line, at
    the body's own indentation — a syntactic continuation of the unfinished block. Placement
    the heuristic still gets wrong is compiler-caught and discarded by best-of-N."""
    lines = source.splitlines()
    i = max(0, min(len(lines) - 1, line - 1))          # diagnostic position, 0-based
    base = len(lines[i]) - len(lines[i].lstrip())
    j = i
    for k in range(i + 1, len(lines)):
        if not lines[k].strip():
            continue                                    # blanks don't end a block
        if len(lines[k]) - len(lines[k].lstrip()) <= base:
            break
        j = k
    inner = lines[j]
    indent = " " * (len(inner) - len(inner.lstrip())) if j != i else " " * (base + 2)
    block = "\n".join(indent + ln if ln.strip() else "" for ln in tactic.split("\n"))
    return "\n".join(lines[: j + 1] + [block] + lines[j + 1:]) + "\n"


def apply(source: str, tactic: str, target: Optional[Sorry] = None) -> str:
    """Splice `tactic` in place of the first open hole (`sorry`/`admit`).

    `tactic` is usually a single closing tactic, but recursive hole-filling splices a
    *multi-line* sub-proof block here. A single line keeps the original behaviour exactly;
    a block re-indents its continuation lines to sit under the hole (the enclosing `by`),
    so the spliced sub-proof is syntactically well-placed. Indentation the model still gets
    wrong is caught by the compiler and discarded by best-of-N — never a correctness risk."""
    if tactic.startswith(FULL_SOURCE):
        # A whole patched file from the repair agent: hand it to the oracle verbatim.
        return tactic[len(FULL_SOURCE):]
    m = _HOLE.search(source)
    if m is None:
        # No explicit hole (`unsolved goals` error). When the diagnostic's position is
        # known, continue the exact block that left goals open — see _insert_at_diagnostic.
        if target is not None and target.line > 0:
            return _insert_at_diagnostic(source, tactic, target.line)
        # No position either: append at the indentation of the LAST code line, so a
        # continuation of the enclosing block — e.g. one more `_ = … := by …` step of an
        # unfinished `calc` — lands syntactically inside it.
        code_lines = [ln for ln in source.rstrip().splitlines() if ln.strip()]
        last = code_lines[-1] if code_lines else ""
        base = last[: len(last) - len(last.lstrip())] or "  "
        indented = tactic.replace("\n", "\n" + base)
        return source.rstrip() + f"\n{base}{indented}\n"
    if "\n" not in tactic:
        # Single tactic: replace verbatim (slice avoids re.sub backreference interpretation).
        return source[:m.start()] + tactic + source[m.end():]
    line_start = source.rfind("\n", 0, m.start()) + 1
    prefix = source[line_start:m.start()]                    # the hole line, up to the hole
    base = prefix[: len(prefix) - len(prefix.lstrip())]      # its leading indentation
    lines = tactic.split("\n")
    if prefix.strip() == "":
        # Hole on its own line (`  sorry`): first tactic stays inline where the hole was;
        # continuation lines sit at the hole's own indentation.
        block = lines[0] + "".join(
            "\n" + (base + ln if ln.strip() else "") for ln in lines[1:])
    else:
        # Inline hole (`… := by sorry`): drop the whole block onto fresh lines, indented one
        # level deeper than the enclosing statement so it reads as that `by`'s tactic block.
        deep = base + "  "
        block = "".join("\n" + (deep + ln if ln.strip() else "") for ln in lines)
    return source[:m.start()] + block + source[m.end():]


def stub(source: str, target: Sorry, premises=None, tactic_suggestion=None) -> str:
    """Convenience single-shot patch (first candidate). The orchestrator normally calls
    candidate_tactics + apply for true best-of-N."""
    tactics = candidate_tactics(target, premises, tactic_suggestion)
    return apply(source, tactics[0] if tactics else "exact?")
