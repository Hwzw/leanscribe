#!/usr/bin/env python3
"""Dependency-free smoke test for the LeanScribe core.

Runs the oracle abstraction + the full repair loop in MOCK mode — no Lean, Mathlib, ADK,
MCP, or network required. Proves the control flow is sound before any heavy install.

    python3 scripts/smoke_test.py
"""
import os
import sys

# Make `leanscribe` importable without installing the package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from leanscribe.agents import repair as repair_mod
from leanscribe.agents.orchestrator import LeanScribe
from leanscribe.mcp_server.diagnostics import Sorry, parse_repl_response
from leanscribe.mcp_server.lean_backend import MockLeanBackend
from leanscribe.mcp_server.premise_search import search_premises
from leanscribe import skills

PASS, FAIL = "\033[32m✓\033[0m", "\033[31m✗\033[0m"
_failures = 0


def check(name, cond):
    global _failures
    print(f"  {PASS if cond else FAIL} {name}")
    if not cond:
        _failures += 1


print("LeanScribe smoke test (mock mode, stdlib only)\n")

# 1) REPL JSON -> structured diagnostics
raw = {"env": 0,
       "messages": [{"severity": "error", "pos": {"line": 3, "column": 2}, "data": "unsolved goals"}],
       "sorries": [{"pos": {"line": 3, "column": 2}, "goal": "⊢ 6 ∣ n ^ 3 - n", "proofState": 1}]}
res = parse_repl_response(raw)
check("parse_repl_response maps messages + sorries", len(res.errors) == 1 and len(res.sorries) == 1)
check("verified is False when sorries present", res.verified is False)

# 2) Mock oracle: a proof with `sorry` compiles-but-unverified
backend = MockLeanBackend()
draft = "import Mathlib\n\ntheorem t (n : ℕ) : 6 ∣ n^3 - n := by\n  sorry\n"
c = backend.compile(draft)
check("mock: sorry -> ok but not verified", c.ok and not c.verified and len(c.sorries) == 1)

# 3) Repair removes the hole -> oracle verifies
patched = repair_mod.apply(draft, "decide")
c2 = backend.compile(patched)
check("mock: patched (no hole) -> verified", c2.verified)

# 3b) Empty source is a structured error, never a crash or a false 'verified' (an agent can
#     call compile() with junk; the backend treats it as untrusted input, not an exception).
c_empty = backend.compile("   \n  ")
check("mock: empty source -> error, not verified", (not c_empty.verified) and bool(c_empty.errors))

# 4) best-of-N candidate tactics are conditioned on the goal state
cands = repair_mod.candidate_tactics(Sorry(3, 2, "⊢ 6 ∣ n ^ 3 - n"))
check("candidate_tactics proposes arithmetic tactics for a dvd goal",
      "omega" in cands or "decide" in cands)

# 5) premise search (mock) returns relevant lemmas by goal keywords
prem = search_premises("⊢ Nat.Coprime (m ^ k) n")
check("premise search finds a coprimality lemma", any("Coprime" in p.name for p in prem))

# 6) Agent Skills: progressive disclosure picks the right card
sk = skills.relevant_skills("⊢ n ≤ n + 1 with omega")
check("relevant_skills surfaces the omega card", any("omega" in name for name in sk))

# 7) End-to-end: the full agent loop runs to completion in mock mode (control flow is sound).
#    The stub planner emits a deliberately VACUOUS `: True` placeholder, so the anti-drift
#    verifier MUST refuse to rubber-stamp it — the loop terminates without a false success.
result = LeanScribe().run("For all natural numbers n, 6 divides n^3 - n.")
check("end-to-end loop completes and returns a Result", bool(result) and bool(result.status))
check("verifier gate refuses the vacuous stub proof (anti-drift)", not result.verified)

# 8) The deterministic spec-diff guard the kernel cannot provide: reject a weakened statement,
#    accept a faithful one. (No LLM, no Lean — pure structural check.)
from leanscribe.agents.verifier import deterministic_drift
_spec = "theorem t : Irrational (Real.sqrt 2)"
check("drift guard flags a vacuous `: True` proof",
      deterministic_drift(_spec, "theorem t : True := trivial") is not None)
check("drift guard flags a dropped predicate",
      deterministic_drift(_spec, "theorem t : (2:ℕ) = 2 := rfl") is not None)
check("drift guard accepts a faithful statement",
      deterministic_drift(_spec, "theorem t : Irrational (Real.sqrt 2) := irrational_sqrt_two") is None)

# 9) Compile cache: identical source against the constant oracle is served, not recomputed.
cache_backend = MockLeanBackend()
_src = "import Mathlib\n\ntheorem c : 2 + 2 = 4 := by decide\n"
_r1 = cache_backend.compile(_src)
_r2 = cache_backend.compile(_src)
check("compile cache returns the same object on a repeat", _r1 is _r2)
check("compile cache records a hit", cache_backend._cache.hits >= 1)

# 10) The on_event trace hook streams the pipeline stages (decoupled; the UI consumes this).
_events = []
LeanScribe(backend=MockLeanBackend()).run("For every n, 2 divides n^2 + n.",
                                          on_event=_events.append)
_stages = [e.get("stage") for e in _events]
for _s in ("start", "plan", "premises", "formalize", "compile", "done"):
    check(f"trace emits '{_s}'", _s in _stages)
check("trace ends on a 'done' carrying a status",
      bool(_events) and _events[-1].get("stage") == "done" and bool(_events[-1].get("status")))

# 11) Putnam-grade repair: goal shape -> competition tactics (nonlinear arith / ring).
_ineq = repair_mod.candidate_tactics(Sorry(1, 0, "⊢ 2 * a * b ≤ a ^ 2 + b ^ 2"))
check("candidate_tactics offers nlinarith for an inequality goal", "nlinarith" in _ineq)
_eq = repair_mod.candidate_tactics(Sorry(1, 0, "⊢ (a + b) ^ 2 = a ^ 2 + 2 * a * b + b ^ 2"))
check("candidate_tactics offers ring for an equality goal", "ring" in _eq)

# 12) Anti-drift EXIT gate (regression): a proof that only becomes kernel-verified on the
#     FINAL iteration must STILL face the verifier. With max_iters=3 the loop ends exactly on a
#     repair step that closes the vacuous stub — it must report drift, not a false 'verified'.
from leanscribe.config import Budget
_r3 = LeanScribe(backend=MockLeanBackend(),
                 budget=Budget(max_iters=3, best_of_n=3, wall_clock_s=180)
                 ).run("For every n, 2 divides n^2 + n.")
check("exit gate: a last-iteration 'verified' still faces the anti-drift verifier",
      (not _r3.verified) and _r3.status == "drift")

print("\n" + ("-" * 50))
if _failures:
    print(f"{FAIL} {_failures} check(s) failed")
    sys.exit(1)
print(f"{PASS} all checks passed — core control flow is sound")
print("\nNext: `pip install -e '.[all]'`, build ./lean, set LEANSCRIBE_BACKEND=real.")
