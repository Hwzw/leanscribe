#!/usr/bin/env python3
"""REAL-mode integration test — the kernel is the oracle (NOT the mock).

This is the counterpart to scripts/smoke_test.py (which runs the control flow against the
deterministic mock). Here we stand up the actual warm Lean REPL + Mathlib and assert the
Phase-1 acceptance criteria against the real kernel:

  * a real `:= by omega` proof          -> verified True  (kernel accepted, no holes)
  * a `sorry`                            -> verified False + a REAL goal state
  * run_tactic drives a tactic-mode proofState and closes an omega goal
  * the MCP `compile` tool surface reports verified True/False on the real backend

Run it from the repo root (heavy: builds/warms Mathlib on first use):

    LEANSCRIBE_BACKEND=real python3 scripts/real_smoke_test.py

Three outcomes, by design:
  * PASS (exit 0)  — every check holds.
  * SKIP (exit 0)  — a genuine environment gap (lean-interact not installed, or the REPL /
                     ./lean project can't be built). Not a failure; install '.[lean]' and
                     run `cd lean && lake exe cache get && lake build`.
  * FAIL (exit 1)  — a check failed, OR the Mathlib warm-up timed out (which we deliberately
                     do NOT treat as a skip — that would hide a misconfigured-but-present
                     backend silently degrading to the mock).
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

# Force the REAL oracle, STRICT, BEFORE importing config/server so a silent mock fallback
# can never make this test pass falsely. Pin the Lean project to an absolute path so the
# test is independent of the current working directory.
os.environ["LEANSCRIBE_BACKEND"] = "real"
os.environ["LEANSCRIBE_BACKEND_STRICT"] = "true"
os.environ["LEANSCRIBE_LEAN_PROJECT"] = os.path.join(_ROOT, "lean")

PASS, FAIL, SKIP = "\033[32m✓\033[0m", "\033[31m✗\033[0m", "\033[33m∼\033[0m"
_failures = 0


def check(name, cond):
    global _failures
    print(f"  {PASS if cond else FAIL} {name}")
    if not cond:
        _failures += 1


def skip(msg):
    print(f"\n  {SKIP} SKIPPED: {msg}")
    print("    Environment gap, not a failure. Install '.[lean]' and build the cache:")
    print("    cd lean && lake exe cache get && lake build")
    sys.exit(0)


print("LeanScribe REAL-mode integration test (warm Lean REPL + Mathlib)\n")

# 1) lean-interact present?  (absence => skip, not fail)
try:
    import lean_interact  # noqa: F401
except ImportError as exc:
    skip(f"lean-interact not importable ({exc})")

from leanscribe.config import SETTINGS
import leanscribe.mcp_server.lean_backend as lb

# 2) Bring up the real backend ONCE (warming Mathlib is expensive; reuse it everywhere).
try:
    backend = lb.RealLeanBackend(SETTINGS)
except RuntimeError as exc:
    # A warm TIMEOUT is a hard failure of a configured-real run; anything else here is most
    # likely "Mathlib/REPL not built yet" -> an environment gap we skip on.
    if "timed out" in str(exc).lower():
        print(f"  {FAIL} Mathlib warm-up timed out: {exc}")
        sys.exit(1)
    skip(f"real backend unavailable: {exc}")
except Exception as exc:  # REPL/project build failure, etc.
    skip(f"real backend could not start: {exc!r}")

print(f"  {PASS} warm Lean REPL up (Mathlib loaded once)\n")

# 3) A real `:= by omega` proof verifies.
r1 = backend.compile("theorem ls_rt_omega : 2 + 2 = 4 := by omega")
check("omega proof -> ok (kernel accepted)", r1.ok)
check("omega proof -> verified True", r1.verified is True)
check("omega proof -> no open sorries", not r1.sorries)
check("omega proof -> no error diagnostics", not r1.errors)

# 4) A `sorry` compiles-but-is-unverified, with a REAL goal state (not a mock string).
r2 = backend.compile("theorem ls_rt_sorry (n : ℕ) : 6 ∣ n^3 - n := by sorry")
check("sorry -> ok True (sorry is a warning, not an error)", r2.ok is True)
check("sorry -> verified False", r2.verified is False)
check("sorry -> exactly one open sorry", len(r2.sorries) == 1)
goal = r2.sorries[0].goal_state if r2.sorries else ""
check("sorry -> real goal_state (non-empty, not a mock string)",
      bool(goal) and "mock" not in goal.lower())
print(f"      goal_state: {goal!r}")

# 4b) Accuracy lever: a tactic that leaves the goal OPEN (an ERROR, not a sorry) now surfaces the
#     goal state, so repair conditions on the ACTUAL goal instead of falling back to the claim.
r_open = backend.compile("theorem ls_rt_open (n : ℕ) : n + 0 = n := by skip")
open_targets = r_open.first_open_goals()
check("unsolved-goals error surfaces a goal_state repair target (not just sorries)",
      bool(open_targets) and bool(open_targets[0].goal_state) and "⊢" in open_targets[0].goal_state)
if open_targets:
    print(f"      unsolved-goal target: {open_targets[0].goal_state[:80]!r}")

# 5) run_tactic drives a tactic-mode proofState and closes an omega goal.
rt = backend.run_tactic("theorem ls_rt_tac (n : ℕ) : n ≤ n + 1 := by sorry",
                        {"line": 1, "col": 0})
check("run_tactic -> success", rt.get("success") is True)
check("run_tactic -> closes the goal with omega", rt.get("tactic_suggestion") == "omega")

# 6) The MCP `compile` tool surface returns verified True/False on the real backend.
#    Patch get_backend so importing the server reuses our single warm REPL (no 2nd warm-up).
_orig_get_backend = lb.get_backend
lb.get_backend = lambda settings=SETTINGS: backend
try:
    import leanscribe.mcp_server.server as srv
finally:
    lb.get_backend = _orig_get_backend

_compile_tool = getattr(srv.compile, "fn", srv.compile)  # unwrap FastMCP tool if wrapped
out_ok = _compile_tool("theorem ls_tool_ok : 2 + 2 = 4 := by omega")
check("MCP compile tool -> verified True for omega", out_ok.get("verified") is True)
out_bad = _compile_tool("theorem ls_tool_bad (n : ℕ) : 6 ∣ n^3 - n := by sorry")
check("MCP compile tool -> verified False for sorry", out_bad.get("verified") is False)

backend.close()

print("\n" + ("-" * 50))
if _failures:
    print(f"{FAIL} {_failures} check(s) failed")
    sys.exit(1)
print(f"{PASS} all checks passed — the REAL Lean kernel is the oracle")
