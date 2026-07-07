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

# --- accuracy levers ---------------------------------------------------------------
# 13) Goal-state on ERRORS: a tactic that leaves `unsolved goals` (an error, not a sorry) must
#     now surface the ACTUAL goal so repair can condition on it, instead of the whole claim.
from leanscribe.mcp_server.lean_backend import _from_lean_interact
_resp = {"messages": [{"severity": "error", "pos": {"line": 3, "column": 2},
                       "data": "unsolved goals\n⊢ 6 ∣ n ^ 3 - n"}], "sorries": [], "env": 0}
_cr = _from_lean_interact(_resp, 0)
check("error diagnostic now carries the parsed goal state",
      bool(_cr.errors) and "6 ∣" in (_cr.errors[0].goal_state or ""))
check("first_open_goals() yields a repair target from the unsolved-goals error",
      len(_cr.first_open_goals()) == 1 and "6 ∣" in _cr.first_open_goals()[0].goal_state)

# 14) Theorem-name de-collision: a proof that names its theorem like the lemma it cites gets a
#     safe name (so it can't shadow the lemma), while the cited reference is left intact.
from leanscribe.agents.team import _safe_theorem_name
_fixed = _safe_theorem_name(
    "import Mathlib\n\ntheorem irrational_sqrt_two : Irrational (Real.sqrt 2) := irrational_sqrt_two\n")
check("de-collision renames the shadowing theorem to a safe id",
      "theorem leanscribe_goal :" in _fixed and ":= irrational_sqrt_two" in _fixed)
check("de-collision leaves a multi-declaration file untouched (never breaks a helper ref)",
      _safe_theorem_name("theorem a : True := trivial\ntheorem b : True := a")
      == "theorem a : True := trivial\ntheorem b : True := a")

# 15) Hypothesis drift: a silently-dropped premise is caught; an equivalent reformulation is NOT
#     (canonicalized order ops), so a faithful proof is never falsely rejected.
check("drift guard flags a dropped hypothesis",
      deterministic_drift("theorem t (hx : 0 < x) : P x", "theorem t : P x") is not None)
check("drift guard does NOT flag an equivalent hypothesis reformulation (a≤b vs b≥a)",
      deterministic_drift("theorem t (h : a ≤ b) : P", "theorem t (h : b ≥ a) : P") is None)

# 15b) MULTI-LINE statement drift (regression): a Putnam theorem wraps its conclusion onto the
#      line AFTER the binders. The statement extractor must span that break — otherwise the
#      conclusion reads as EMPTY and a *faithful* proof is falsely flagged as dropping every
#      symbol, which is exactly what made the loop re-formalize forever instead of accepting it.
_ml_spec = ("theorem chevalley (n : ℕ) (f : MvPolynomial (Fin n) ℤ) (hdeg : f.totalDegree < n) :\n"
            "    13 ∣ Fintype.card {x : Fin n → ZMod 13 // eval x f = 0}")
_ml_faithful = _ml_spec + " := by\n  sorry\n"
check("drift guard handles a multi-line statement — no false drift on a faithful copy",
      deterministic_drift(_ml_spec, _ml_faithful) is None)
_ml_weak = ("theorem chevalley (n : ℕ) (f : MvPolynomial (Fin n) ℤ) :\n"   # dropped `hdeg`
            "    13 ∣ Fintype.card {x : Fin n → ZMod 13 // eval x f = 0} := by\n  sorry\n")
check("drift guard STILL catches a dropped hypothesis in a multi-line statement",
      deterministic_drift(_ml_spec, _ml_weak) is not None)

# 15d) Main-theorem selection: a source that emits HELPER LEMMAS before the goal must be diffed
#      against the MAIN theorem (matched by the spec's name), not the first helper. Seen live:
#      `six_div` drifted on ['∣'] for three iterations because the first `lemma … : n ≤ n^3`
#      lacks the spec's `∣`; only luck (the model inlining its helpers) let it converge.
_helper_spec = "theorem foo (n : ℕ) : 6 ∣ n^3 - n"
_helper_src = ("import Mathlib\n\n"
               "lemma le_cube (n : ℕ) : n ≤ n^3 := by sorry\n\n"
               "theorem foo (n : ℕ) : 6 ∣ n^3 - n := by sorry\n")
check("drift guard diffs the MAIN theorem, not a preceding helper lemma (no false drift)",
      deterministic_drift(_helper_spec, _helper_src) is None)
# ...and still catches a genuinely vacuous main theorem even when a decoy helper carries the op.
_helper_drift = ("import Mathlib\n\n"
                 "lemma le_cube (n : ℕ) : 6 ∣ n^3 - n := by sorry\n\n"   # decoy carries `∣`
                 "theorem foo (n : ℕ) : True := by trivial\n")
check("drift guard still catches a vacuous main theorem despite a decoy helper carrying the op",
      deterministic_drift(_helper_spec, _helper_drift) is not None)

# 15c) Tactic-list parsing: a repair agent that answers with a whole Lean FILE (imports + theorem)
#      must not have its scaffolding mined into candidate "tactics" (the `import Mathlib`-as-tactic
#      bug that the rubber-stamping mock then reported as a false close).
from leanscribe.agents.team import _parse_tactic_list
_file_reply = "import Mathlib\n\ntheorem leanscribe_goal : True := by\n  trivial\n"
_parsed = _parse_tactic_list(_file_reply)
check("tactic parse drops Lean scaffolding (no `import`/`theorem` as a tactic)",
      not any(t.startswith("import") or t.startswith("theorem") for t in _parsed))
check("tactic parse still keeps a genuine JSON tactic list intact",
      _parse_tactic_list('["omega", "exact Nat.foo", "simp [bar]"]') ==
      ["omega", "exact Nat.foo", "simp [bar]"])

# 16) aesop (strong hint-less closer) is available in both the probe set and the repair candidates.
from leanscribe.mcp_server.lean_backend import _PROBE_TACTICS
check("aesop is the last-resort probe tactic", "aesop" in _PROBE_TACTICS)
check("candidate_tactics offers aesop as a general fallback",
      "aesop" in repair_mod.candidate_tactics(Sorry(1, 0, "⊢ some opaque goal")))

# 17) Premise quality: docstrings are rendered into the prompt block, and repeat queries hit cache.
from leanscribe.agents.team import _premise_block
from leanscribe.mcp_server.premise_search import Premise
import leanscribe.mcp_server.premise_search as _ps
check("premise block renders the retrieved docstring",
      "coprimality is preserved" in _premise_block(
          [Premise("Nat.Coprime.pow", "…", "Coprimality is preserved under powers.", 0.9)]).lower())
_hits0 = _ps._STATS["hits"]
search_premises("⊢ Nat.Coprime (m ^ k) n")
search_premises("⊢ Nat.Coprime (m ^ k) n")
check("premise search cache serves a repeated query", _ps._STATS["hits"] > _hits0)

# 18) Loogle query: extract the Mathlib identifiers from a goal (loogle is a name/type search,
#     not NL) — the format that actually returns the closing lemma. (leansearch's API is 404.)
from leanscribe.mcp_server.premise_search import _loogle_query
check("loogle query extracts salient identifiers, AND-joined",
      _loogle_query("⊢ Irrational (Real.sqrt 2)") == "Irrational, Real.sqrt")

# 19) Coercion repair + card: a goal with a `↑` cast surfaces norm_cast/push_cast and fires the
#     coercions skill card (the one recurring knowledge gap the failure diagnosis found).
_cast = repair_mod.candidate_tactics(Sorry(1, 0, "⊢ 1 + ↑(k + 1) * x = 1 + (↑k + 1) * x"))
check("candidate_tactics offers norm_cast/push_cast for a coercion goal",
      "norm_cast" in _cast and "push_cast" in _cast)
check("coercions-and-casts skill card triggers on a `↑` goal",
      "coercions-and-casts" in skills.relevant_skills("⊢ 1 + ↑k * x ≤ (1 + x) ^ k"))

# 20) Recursive hole-filling: when no single atomic tactic closes a `have … := by sorry`, the
#     orchestrator generates a MULTI-STEP sub-proof and recurses into the sub-holes it opens.
from leanscribe.agents.team import StubTeam, _tactic_block
from leanscribe.agents.planner import Plan
from leanscribe.config import Budget

# 20a) `apply` splices a block: single line is a verbatim first-hole replace; a multi-line block
#      re-indents under the hole (own-line hole keeps first tactic inline; an inline `:= by sorry`
#      drops the whole block onto fresh, deeper lines). Mis-indentation is compiler-caught anyway.
check("apply single-line replaces the first hole verbatim",
      repair_mod.apply("  sorry\n", "omega") == "  omega\n")
check("apply multi-line own-line hole: continuations sit at the hole's indent",
      repair_mod.apply("theorem t : P := by\n  sorry\n", "have h : Q := by\n  trivial\nexact h")
      == "theorem t : P := by\n  have h : Q := by\n    trivial\n  exact h\n")
check("apply multi-line inline hole: block dropped onto fresh deeper lines",
      repair_mod.apply("  have h : Q := by sorry\n", "constructor\ntrivial")
      == "  have h : Q := by \n    constructor\n    trivial\n")

# 20b) `_tactic_block` keeps a contiguous block (not a JSON list), strips fences / a leading `by` /
#      file scaffolding, but KEEPS a `sorry` leaf so the loop can recurse into it.
check("_tactic_block strips a ```lean fence and a leading `by`",
      _tactic_block("```lean\nby\n  intro n\n  simp\n```") == "intro n\n  simp")
check("_tactic_block drops scaffolding but keeps a sorry leaf for recursion",
      _tactic_block("import Mathlib\nhave h : P := by sorry\nexact h")
      == "have h : P := by sorry\nexact h")

check("Budget default max_depth enables recursion (>= 1)", Budget().max_depth >= 1)


class _RecTeam(StubTeam):
    """Forces the recursion path deterministically: atomic candidates always FAIL against the
    mock (`__MOCK_ERROR__`), so best-of-N can never close the hole; `subproof` then supplies the
    multi-step block that can. Depth-2 variant returns a still-holed block on its first call and a
    concrete closer on the second, so the sub-proof's own sub-hole is filled one level deeper."""
    def __init__(self, statement, skeleton, blocks):
        self._statement, self._skeleton = statement, skeleton
        self._blocks = blocks           # list: one block per subproof call (last repeats)
        self.subproof_calls = 0

    def plan(self, claim):
        return Plan(statement=self._statement, sketch="", skeleton=self._skeleton, hints=[])

    # Both candidate phases must fail (phase 1 heuristics are compiled before the team is
    # asked), or the mock backend would rubber-stamp an atomic close and skip recursion.
    def quick_candidates(self, target, premises, tactic_suggestion):
        return ["__MOCK_ERROR__"]       # every atomic patch is a mock compile error

    def repair_candidates(self, target, premises, tactic_suggestion, source, failed=None):
        return ["__MOCK_ERROR__"]

    def subproof(self, target, premises, source, failed=None):
        i = min(self.subproof_calls, len(self._blocks) - 1)
        self.subproof_calls += 1
        return self._blocks[i]


_stmt = "theorem demo (n : Nat) : Even (n + n)"
_src = ("import Mathlib\n\ntheorem demo (n : Nat) : Even (n + n) := by\n"
        "  have h : Even (n + n) := by sorry\n  exact h\n")

# closes: atomic can't, one multi-step sub-proof does.
_t1 = _RecTeam(_stmt, _src, ["refine ⟨n, ?_⟩\nomega"])
_r1 = LeanScribe(backend=MockLeanBackend(), team=_t1,
                 budget=Budget(max_iters=4, best_of_n=2, wall_clock_s=60, max_depth=2)).run("Even n+n")
check("recursion closes a goal that no single atomic tactic can",
      _r1.verified and _t1.subproof_calls >= 1)
check("recursion splices the sub-proof block into the final proof (no sorry left)",
      "refine ⟨n, ?_⟩" in _r1.source and "sorry" not in _r1.source)

# max_depth=0 disables recursion -> the stubborn hole is handed back as a graceful sorry.
_t0 = _RecTeam(_stmt, _src, ["refine ⟨n, ?_⟩\nomega"])
_r0 = LeanScribe(backend=MockLeanBackend(), team=_t0,
                 budget=Budget(max_iters=3, best_of_n=2, wall_clock_s=60, max_depth=0)).run("Even n+n")
check("max_depth=0 disables recursion (subproof never called; sorry preserved)",
      (not _r0.verified) and _t0.subproof_calls == 0 and "sorry" in _r0.source)

# two levels: the sub-proof's OWN sub-hole is filled one level deeper.
_t2 = _RecTeam(_stmt, _src,
               ["have h2 : Even (n + n) := by sorry\nexact h2", "refine ⟨n, ?_⟩\nomega"])
_r2 = LeanScribe(backend=MockLeanBackend(), team=_t2,
                 budget=Budget(max_iters=5, best_of_n=2, wall_clock_s=60, max_depth=2)).run("Even n+n")
check("recursion goes two levels deep (a sub-proof's sub-hole is recursively filled)",
      _r2.verified and _t2.subproof_calls == 2)

print("\n" + ("-" * 50))
if _failures:
    print(f"{FAIL} {_failures} check(s) failed")
    sys.exit(1)
print(f"{PASS} all checks passed — core control flow is sound")
print("\nNext: `pip install -e '.[all]'`, build ./lean, set LEANSCRIBE_BACKEND=real.")
