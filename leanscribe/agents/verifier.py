"""Verifier: the independent gate against statement drift.

The kernel guarantees the proof is valid; it does NOT guarantee the agent proved the
*right* theorem. This gate re-checks the statement (spec-diff) and back-translates the
final Lean statement to English to compare against the user's claim.
"""
from __future__ import annotations

import re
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


# --- deterministic spec-diff (the anti-drift guard that does NOT rely on the LLM) ----
_STMT = re.compile(r"\b(?:theorem|lemma|example)\b", re.IGNORECASE)
# Vacuous conclusions an agent might drift into to make the proof trivial.
_VACUOUS = re.compile(r"^(True|0\s*=\s*0|0\s*≤\s*0|n\s*=\s*n|x\s*=\s*x)$", re.IGNORECASE)


def _statement_line(source: str) -> str:
    """The full declaration signature — keyword THROUGH conclusion — even when it wraps across
    lines. A Putnam conclusion routinely sits on the line *after* the binders:

        theorem foo (…hyps…) :
            13 ∣ Fintype.card {…}          -- the real conclusion is here

    We take from the `theorem`/`lemma`/`example` keyword up to the top-level `:=` that begins the
    proof (paren/bracket aware), or to the end of the signature block for a bare spec with no proof.

    The old pattern ended at `[^\\n]*` — the first physical newline — which truncated every
    multi-line statement to `theorem foo … :` with an EMPTY conclusion. `deterministic_drift`
    then read the entire real conclusion as 'dropped' and falsely flagged every wrapped statement
    as drift, which is what made the loop reject faithful Putnam proofs and re-formalize forever."""
    m = _STMT.search(source or "")
    if not m:
        return ""
    s = source[m.start():]
    depth = 0
    for i, ch in enumerate(s):
        if ch in "([{⟨":
            depth += 1
        elif ch in ")]}⟩":
            depth -= 1
        elif depth == 0 and s.startswith(":=", i):   # the proof assignment ends the signature
            return s[:i].strip()
    return s.split("\n\n", 1)[0].strip()             # bare spec: stop at the signature block's end


def _conclusion(statement: str) -> str:
    """The claim's conclusion: everything after the last top-level `:` (paren-depth 0),
    with any proof term (`:= …`) stripped. Binder colons like `(n : ℕ)` are skipped."""
    s = statement.split(":=", 1)[0]
    depth, last = 0, -1
    for i, ch in enumerate(s):
        if ch in "([{⟨":
            depth += 1
        elif ch in ")]}⟩":
            depth -= 1
        elif ch == ":" and depth == 0:
            last = i
    return (s[last + 1:] if last >= 0 else s).strip()


def _salient(conclusion: str) -> set:
    """The named predicates/operators that define WHAT is claimed — capitalized identifiers
    (Irrational, Nat.Prime, Even, Finset.range…) plus the key math operators. Deliberately
    ignores lowercase variables and binders so reordering/renaming is NOT flagged; only a
    dropped predicate or operator (genuine weakening) is."""
    caps = set(re.findall(r"\b[A-Z][A-Za-z0-9_.]*\b", conclusion))
    ops = set(re.findall(r"[∣∑∏√≡≤≥≠∈∀∃¬↔→]", conclusion))
    return caps | ops


# For the HYPOTHESIS diff: strip the leading `theorem <name>` (so a differing name isn't read as a
# hypothesis) and canonicalize order operators (≥→≤, >→<) so an equivalent reformulation
# (`a ≤ b` vs `b ≥ a`) is NOT flagged — only a genuinely dropped predicate/relation/membership is.
_DECL_NAME = re.compile(r"^\s*\b(?:theorem|lemma|example)\b\s+[A-Za-z_][\w.']*", re.IGNORECASE)
_ORDER_CANON = str.maketrans({"≥": "≤", ">": "<"})


def _hypotheses(statement: str) -> str:
    """The binder / hypothesis region: everything before the conclusion colon (paren-depth 0),
    with the leading `theorem <name>` stripped. Salient symbols here are the HYPOTHESES; dropping
    one (`0 < x`, `Nat.Coprime m n`) weakens the theorem as much as weakening the conclusion, yet
    is invisible to a conclusion-only diff."""
    s = statement.split(":=", 1)[0]
    depth, last = 0, -1
    for i, ch in enumerate(s):
        if ch in "([{⟨":
            depth += 1
        elif ch in ")]}⟩":
            depth -= 1
        elif ch == ":" and depth == 0:
            last = i
    return _DECL_NAME.sub("", s[:last] if last >= 0 else "", count=1)


def _salient_hyp(text: str) -> set:
    t = text.translate(_ORDER_CANON)
    caps = set(re.findall(r"\b[A-Z][A-Za-z0-9_.]*\b", t))
    ops = set(re.findall(r"[∣∑∏√≡≤<≠∈∀∃¬↔→]", t))   # ≥,> already canonicalized to ≤,<
    return caps | ops


def deterministic_drift(spec: str, source: str) -> Optional[str]:
    """Return a human-readable reason if the proved statement is a weakening of the spec,
    else None. Conservative by design — it fires only on high-confidence drift (a vacuous
    conclusion, or a salient predicate/operator from the spec missing from the proof), so it
    never rejects a faithful proof that merely reformats binders."""
    proved = _statement_line(source)
    if not proved:
        return "no theorem statement found in the compiled source"
    proved_concl = _conclusion(proved)
    if _VACUOUS.match(re.sub(r"\s+", " ", proved_concl).strip()):
        return f"proved conclusion is vacuous ({proved_concl!r})"
    missing = _salient(_conclusion(spec)) - _salient(proved_concl)
    if missing:
        return f"proved statement dropped spec symbol(s) {sorted(missing)} — statement weakened"
    # Hypothesis drift: a silently-dropped premise (e.g. `0 < x`, a `Coprime`/`Prime` assumption)
    # is a weakening the conclusion-only check can't see — the classic competition failure mode.
    dropped_hyp = _salient_hyp(_hypotheses(spec)) - _salient_hyp(_hypotheses(proved))
    if dropped_hyp:
        return (f"proved statement dropped hypothesis symbol(s) {sorted(dropped_hyp)} "
                "— a premise was weakened or removed")
    return None


def stub(claim: str, statement: str, source: str) -> VerifierResult:
    """Offline gate: kernel-accepted ∧ no open holes ∧ deterministic spec-diff matches. The
    LIVE agent additionally produces a Gemini back-translation; the same `deterministic_drift`
    guard hardens that path too (team.py), so a too-lenient LLM pass can't smuggle drift through."""
    has_hole = ("sorry" in source) or ("admit" in source)
    if has_hole:
        return VerifierResult(False, "", "proof still contains open holes (sorry/admit)")
    drift = deterministic_drift(statement, source)
    if drift:
        return VerifierResult(False, "", f"statement drift: {drift}", corrected_spec=statement)
    return VerifierResult(
        passed=True,
        back_translation=f"The proved statement formalizes: {claim}",
        reason="kernel-accepted, no open holes; deterministic spec-diff matched",
    )
