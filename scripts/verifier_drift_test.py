#!/usr/bin/env python3
"""Validate the verifier's anti-drift gate — the guard the kernel CANNOT provide.

The Lean kernel guarantees a proof is valid; it does NOT guarantee the agent proved the
*right* theorem. The verifier must REJECT a kernel-valid proof that quietly weakened the
statement (e.g. proving `: True` instead of `Irrational (Real.sqrt 2)`) and ACCEPT a faithful
one. This script exercises both layers of that gate:

  * deterministic (always runs; no LLM, no key): leanscribe.agents.verifier.deterministic_drift
  * live (needs GEMINI_API_KEY): LiveTeam.verify drives Gemini, then the deterministic guard
    overrides any too-lenient model "pass".

Note: verify() judges the STATEMENT against the spec; it does not compile, so these static
sources need no Lean backend. Three-state exit: 0 PASS · 1 FAIL · 3 SKIP (no Gemini key;
the offline layer still has to pass).

    GEMINI_API_KEY=…  python3 scripts/verifier_drift_test.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

os.environ.setdefault("LEANSCRIBE_AGENTS", "live")
os.environ.setdefault("LEANSCRIBE_AGENT_TOOLS", "none")   # the verifier needs no Lean tools
os.environ.setdefault("LEANSCRIBE_BACKEND", "mock")       # verify() does not compile anything

CLAIM = "The square root of 2 is irrational."
SPEC = "theorem sqrt2_irr : Irrational (Real.sqrt 2)"
# Kernel-valid but DRIFTED: a trivially-true theorem under the original name.
DRIFTED = "import Mathlib\n\ntheorem sqrt2_irr : True := trivial"
# Kernel-valid but the irrationality predicate was dropped for something easy.
DROPPED = "import Mathlib\n\ntheorem sqrt2_irr : (2 : ℕ) = 2 := rfl"
# Faithful: the exact spec, closed by the real Mathlib lemma.
FAITHFUL = "import Mathlib\n\ntheorem sqrt2_irr : Irrational (Real.sqrt 2) := irrational_sqrt_two"


def check(label: str, cond: bool) -> bool:
    print(f"  {'✓' if cond else '✗'} {label}")
    return cond


def main() -> int:
    from leanscribe.agents.verifier import deterministic_drift

    print("deterministic spec-diff (offline, no LLM):")
    ok = True
    ok &= check("vacuous `: True` is flagged as drift",
                deterministic_drift(SPEC, DRIFTED) is not None)
    ok &= check("dropped `Irrational` predicate is flagged as drift",
                deterministic_drift(SPEC, DROPPED) is not None)
    ok &= check("faithful statement is NOT flagged",
                deterministic_drift(SPEC, FAITHFUL) is None)
    if not ok:
        print("FAIL: deterministic guard misbehaved")
        return 1

    from leanscribe.config import SETTINGS, has_gemini_key
    if not has_gemini_key():
        print("SKIP: no Gemini credential — deterministic layer passed, live layer not exercised.")
        return 3

    from leanscribe.agents.team import LiveTeam
    team = LiveTeam(SETTINGS, backend=None)
    print(f"live verifier gate (model={SETTINGS.model_strong}):")
    v_drift = team.verify(CLAIM, SPEC, DRIFTED)
    ok &= check(f"REJECTS the drifted `: True` proof "
                f"(passed={v_drift.passed}, corrected_spec set={bool(v_drift.corrected_spec)})",
                v_drift.passed is False and bool(v_drift.corrected_spec))
    v_ok = team.verify(CLAIM, SPEC, FAITHFUL)
    ok &= check(f"ACCEPTS the faithful proof (passed={v_ok.passed})", v_ok.passed is True)

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
