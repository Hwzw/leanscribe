#!/usr/bin/env python3
"""Offline test for the Phase-2 agent wiring — NO Gemini, NO Lean required.

Validates everything in the live path *except* the actual model call, by stubbing
`LiveTeam._run_text` with canned Gemini replies and asserting each former stub call-site
parses the reply into the orchestrator's typed shape. Also unit-tests the pure parsers and
confirms the StubTeam path (what CI runs) is unchanged.

    python3 scripts/agents_offline_test.py        # exit 0 = pass, 1 = fail
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

# Stay fully offline: mock backend, no live agents unless a test opts in explicitly.
os.environ.setdefault("LEANSCRIBE_BACKEND", "mock")

PASS, FAIL = "\033[32m✓\033[0m", "\033[31m✗\033[0m"
_failures = 0


def check(name, cond):
    global _failures
    print(f"  {PASS if cond else FAIL} {name}")
    if not cond:
        _failures += 1


from leanscribe.config import Settings
from leanscribe.agents import team as team_mod
from leanscribe.agents.planner import Plan
from leanscribe.agents.verifier import VerifierResult
from leanscribe.mcp_server.diagnostics import Sorry
from leanscribe.mcp_server.lean_backend import MockLeanBackend

print("LeanScribe Phase-2 agent wiring — OFFLINE test\n")

# --- 1) pure parsers ---------------------------------------------------------------
print(" parsers:")
check("strip_fences removes ```lean fence",
      team_mod.strip_fences("```lean\ntheorem t : True := by trivial\n```")
      == "theorem t : True := by trivial")
check("extract_json parses a fenced object",
      (team_mod.extract_json('```json\n{"statement": "theorem t : True", "hints": []}\n```') or {})
      .get("statement") == "theorem t : True")
check("extract_json digs JSON out of prose",
      (team_mod.extract_json('Here you go:\n{"passed": true, "reason": "ok"}\nThanks!') or {})
      .get("passed") is True)
check("extract_lean prefers a ```lean block",
      team_mod.extract_lean("blah\n```lean\nimport Mathlib\ntheorem t : True := by trivial\n```\nbye")
      == "import Mathlib\ntheorem t : True := by trivial")
check("_ensure_import injects a missing import",
      team_mod._ensure_import("theorem t : True := by trivial").startswith("import Mathlib"))
check("_ensure_import leaves an existing import alone",
      team_mod._ensure_import("import Mathlib\ntheorem t : True").count("import Mathlib") == 1)
check("_parse_tactic_list parses a JSON array",
      team_mod._parse_tactic_list('["omega", "exact Nat.foo", "simp"]')
      == ["omega", "exact Nat.foo", "simp"])

# --- 2) make_team dispatch ---------------------------------------------------------
print("\n team dispatch:")
stub_team = team_mod.make_team(Settings(agents="stub"), MockLeanBackend())
check("agents=stub -> StubTeam", isinstance(stub_team, team_mod.StubTeam))
live_team = team_mod.make_team(Settings(agents="live", agent_tools="function"), MockLeanBackend())
check("agents=live -> LiveTeam", isinstance(live_team, team_mod.LiveTeam))

# --- 3) live agents construct + bind in-process Lean tools (no key, no model call) -
print("\n live construction (no Gemini call):")
check("LiveTeam built 3 in-process Lean FunctionTools", len(live_team._tools) == 3)
tool_names = sorted(getattr(t, "name", "?") for t in live_team._tools)
check("tools are compile/search/run_tactic",
      tool_names == ["lean_compile", "run_tactic", "search_premises"])
check("planner/formalizer/repair/verifier LlmAgents constructed",
      all(getattr(live_team, a) is not None
          for a in ("_planner", "_formalizer", "_repair", "_verifier")))

# --- 4) full live PARSE path with a canned Gemini reply (stub the Runner) ----------
print("\n live parse path (canned model replies):")
_canned = {"_value": ""}
live_team._run_text = lambda agent, prompt, **kw: _canned["_value"]  # type: ignore

_canned["_value"] = ('```json\n{"statement": "theorem sqrt2_irr : Irrational (Real.sqrt 2)",'
                     ' "sketch": "cite irrational_sqrt_two", '
                     '"skeleton": "theorem sqrt2_irr : Irrational (Real.sqrt 2) := by sorry",'
                     ' "hints": ["Irrational"]}\n```')
plan = live_team.plan("The square root of 2 is irrational.")
check("plan() -> Plan with the model's real statement",
      isinstance(plan, Plan) and "Irrational" in plan.statement and "True" not in plan.statement)
check("plan() skeleton carries the import", plan.skeleton.startswith("import Mathlib"))

_canned["_value"] = "```lean\nimport Mathlib\ntheorem sqrt2_irr : Irrational (Real.sqrt 2) := by\n  exact irrational_sqrt_two\n```"
src = live_team.formalize(plan, premises=None)
check("formalize() -> Lean source with the exact lemma",
      "irrational_sqrt_two" in src and src.startswith("import Mathlib"))

_canned["_value"] = '["exact irrational_sqrt_two", "exact?"]'
cands = live_team.repair_candidates(Sorry(1, 0, "⊢ Irrational (Real.sqrt 2)"),
                                    premises=None, tactic_suggestion="exact?", source=src)
check("repair_candidates() -> LLM tactics first, heuristic unioned in",
      cands[0] == "exact irrational_sqrt_two" and "exact?" in cands)

_canned["_value"] = ('{"passed": true, "back_translation": "sqrt(2) is irrational",'
                     ' "reason": "matches", "corrected_spec": null}')
verdict = live_team.verify("The square root of 2 is irrational.", plan.statement, src)
check("verify() -> VerifierResult(passed, back_translation)",
      isinstance(verdict, VerifierResult) and verdict.passed and "irrational" in verdict.back_translation)

# --- 5) graceful degradation: a garbage reply falls back to the offline stub -------
print("\n graceful degradation:")
_canned["_value"] = "I'm not sure how to formalize that, sorry!"
fb_plan = live_team.plan("nonsense")
check("plan() on garbage -> falls back to stub Plan (does not raise)",
      isinstance(fb_plan, Plan))

# --- 6) StubTeam path unchanged (the orchestrator still runs offline) --------------
print("\n stub orchestrator path:")
from leanscribe.agents.orchestrator import LeanScribe
res = LeanScribe(backend=MockLeanBackend(), team=stub_team).run("For every n, 2 divides n^2 + n.")
check("LeanScribe(stub) completes and returns a Result", res is not None and hasattr(res, "status"))

# --- 7) Agent Skills wired into the repair prompt (progressive disclosure) ----------
print("\n skills wiring:")
_cap = {}
live_team._run_text = lambda agent, prompt, **kw: (_cap.__setitem__("p", prompt), '["omega"]')[1]
live_team.repair_candidates(Sorry(1, 0, "⊢ n ≤ n + 1"), premises=None,
                            tactic_suggestion="omega",
                            source="theorem t (n : ℕ) : n ≤ n + 1 := by sorry")
check("repair prompt injects the goal-matched skill card",
      "RELEVANT TACTIC SKILLS" in _cap.get("p", "") and "omega" in _cap.get("p", ""))

print("\n" + ("-" * 50))
if _failures:
    print(f"{FAIL} {_failures} check(s) failed")
    sys.exit(1)
print(f"{PASS} all offline checks passed — live wiring parses correctly; Gemini call is the only gap")
