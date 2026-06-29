#!/usr/bin/env python3
"""Phase-2 acceptance — real Gemini + real kernel on ONE Tier-A claim.

The Phase-1 acceptance proved the kernel is a live oracle. This proves the *agent layer*:
`LeanScribe.run()` drives the four ADK `LlmAgent`s against Gemini (via an InMemoryRunner) at
the former stub call-sites, the agents reach the Lean toolchain through the in-process tool
surface bound to one warm backend, and the loop lands a **genuinely non-vacuous, kernel-
verified** proof of a famous Tier-A claim.

    GEMINI_API_KEY=...  python3 scripts/phase2_acceptance.py [claim_id]

Default claim: sqrt2_irrational (`Irrational (Real.sqrt 2)` — closes via the real Mathlib
lemma `irrational_sqrt_two`). Other Tier-A ids: infinitude_primes, six_div_n3_minus_n,
gauss_sum.  `--list` prints the Tier-A bank.

Three outcomes, by design:
  * PASS (exit 0) — a non-vacuous proof verified by the real kernel.
  * SKIP (exit 0) — a genuine environment gap: no Gemini credential, lean-interact missing,
                    or the ./lean project / REPL can't be built. Not a failure.
  * FAIL (exit 1) — the warm-up timed out, the run did not verify, or the verified statement
                    was vacuous / drifted off the claim.
"""
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

# Force REAL oracle + STRICT + LIVE agents, BEFORE importing config, so neither a silent mock
# backend nor an offline stub team can make this pass falsely. In-process function tools keep
# it to ONE warm Mathlib REPL (the agents share the orchestrator's backend).
os.environ["LEANSCRIBE_BACKEND"] = "real"
os.environ["LEANSCRIBE_BACKEND_STRICT"] = "true"
os.environ["LEANSCRIBE_AGENTS"] = "live"
os.environ.setdefault("LEANSCRIBE_AGENT_TOOLS", "function")
os.environ["LEANSCRIBE_LEAN_PROJECT"] = os.path.join(_ROOT, "lean")

PASS, FAIL, SKIP = "\033[32m✓\033[0m", "\033[31m✗\033[0m", "\033[33m∼\033[0m"
_failures = 0

# Distinctive tokens the verified source MUST contain for the proof to be non-vacuous —
# i.e. it really proves the famous claim, not a weakened `: True`.
_NONVACUOUS = {
    "sqrt2_irrational": ["Irrational"],
    "infinitude_primes": ["Prime"],
    "six_div_n3_minus_n": ["∣"],
    "gauss_sum": ["range"],
}


def check(name, cond):
    global _failures
    print(f"  {PASS if cond else FAIL} {name}")
    if not cond:
        _failures += 1


def skip(msg):
    print(f"\n  {SKIP} SKIPPED: {msg}")
    sys.exit(0)


from leanscribe.config import SETTINGS, has_gemini_key
from leanscribe.eval.demo_bank import by_tier

if "--list" in sys.argv:
    for d in by_tier("A"):
        print(f"  {d.id:22s} {d.claim}")
    sys.exit(0)

claim_id = next((a for a in sys.argv[1:] if not a.startswith("-")), "sqrt2_irrational")
entry = next((d for d in by_tier("A") if d.id == claim_id), None)
if entry is None:
    print(f"unknown Tier-A claim id {claim_id!r}; try --list", file=sys.stderr)
    sys.exit(2)

print("LeanScribe PHASE-2 acceptance — real Gemini + real kernel\n")
print(f"  claim [{entry.id}]: {entry.claim}")
print(f"  target spec       : {entry.expected_statement}\n")

# 1) Credential present? (absence => env gap, SKIP — we cannot call Gemini without one.)
if not has_gemini_key():
    skip("no Gemini credential. Set GEMINI_API_KEY (or GOOGLE_API_KEY, or Vertex env) and "
         "re-run. The wiring is verified offline by scripts/agents_offline_test.py.")

# 2) lean-interact present?
try:
    import lean_interact  # noqa: F401
except ImportError as exc:
    skip(f"lean-interact not importable ({exc}); install '.[lean]' and build ./lean.")

# 3) Warm the real backend ONCE; the live agents bind their Lean tools to it.
import leanscribe.mcp_server.lean_backend as lb

try:
    backend = lb.RealLeanBackend(SETTINGS)
except RuntimeError as exc:
    if "timed out" in str(exc).lower():
        print(f"  {FAIL} Mathlib warm-up timed out: {exc}")
        sys.exit(1)
    skip(f"real backend unavailable: {exc}")
except Exception as exc:
    skip(f"real backend could not start: {exc!r}")

print(f"  {PASS} warm Lean REPL up; Gemini credential present — running the live loop "
      f"(model={SETTINGS.model_strong}) …\n")

# 4) Run the FULL agent loop: live Gemini agents + real kernel.
from leanscribe.agents.orchestrator import LeanScribe

scribe = LeanScribe(backend=backend)               # make_team(live) binds tools to `backend`
result = scribe.run(entry.claim)

print("  " + "·" * 60)
print("  final source:")
for ln in result.source.rstrip().splitlines():
    print(f"    {ln}")
print(f"  back-translation: {result.back_translation or '(none)'}")
print(f"  status: {result.status}  iterations: {result.iterations}")
print("  " + "·" * 60 + "\n")

# 5) Acceptance assertions.
check("loop reports verified", result.verified is True)
check("kernel re-check: source verifies on the real backend",
      backend.compile(result.source).verified is True)
check("no open holes (sorry/admit) in the proof",
      not re.search(r"\b(sorry|admit)\b", result.source))
check("statement is non-vacuous (not weakened to `: True`)",
      not re.search(r":\s*True\b", result.source))
for tok in _NONVACUOUS.get(entry.id, []):
    check(f"proves the real claim (source contains {tok!r})", tok in result.source)
check("verifier produced a back-translation", bool(result.back_translation.strip()))

backend.close()

print("-" * 60)
if _failures:
    print(f"{FAIL} {_failures} check(s) failed — not a clean acceptance.")
    sys.exit(1)
print(f"{PASS} PHASE-2 ACCEPTANCE: real Gemini formalized it and the real kernel verified a "
      f"non-vacuous proof of '{entry.id}'.")
