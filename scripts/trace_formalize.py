#!/usr/bin/env python3
"""Diagnostic: trace plan -> premises -> formalized source -> FIRST compile for each claim.

No repair loop — just shows whether the formalizer one-shots (the fast path) and, if not,
exactly what the kernel says. One warm REPL for all claims.

    GEMINI_API_KEY=… python3 scripts/trace_formalize.py infinitude_primes gauss_sum
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ["LEANSCRIBE_BACKEND"] = "real"
os.environ["LEANSCRIBE_BACKEND_STRICT"] = "true"
os.environ["LEANSCRIBE_AGENTS"] = "live"
os.environ.setdefault("LEANSCRIBE_AGENT_TOOLS", "function")
os.environ["LEANSCRIBE_LEAN_PROJECT"] = os.path.join(_ROOT, "lean")


def out(msg=""):
    print(msg, file=sys.stderr, flush=True)


from leanscribe.config import SETTINGS
from leanscribe.eval.demo_bank import DEMO_BANK, by_tier
from leanscribe.mcp_server.premise_search import search_premises

ids = [a for a in sys.argv[1:] if not a.startswith("-")]
by_id = {d.id: d for d in DEMO_BANK}
claims = [by_id[i] for i in ids if i in by_id] if ids else by_tier("A")

import leanscribe.mcp_server.lean_backend as lb
backend = lb.RealLeanBackend(SETTINGS)
out(f"warm REPL up; model={SETTINGS.model_strong}\n")

from leanscribe.agents.team import make_team
team = make_team(SETTINGS, backend)

for d in claims:
    out("=" * 70)
    out(f"[{d.id}] {d.claim}")
    out(f"spec: {d.expected_statement}")
    plan = team.plan(d.claim)
    out(f"\n  PLAN.statement: {plan.statement}")
    out(f"  PLAN.hints    : {plan.hints}")
    premises = search_premises(plan.statement or d.claim, settings=SETTINGS)
    out(f"  PREMISES      : {[p.name for p in premises]}")
    source = team.formalize(plan, premises)
    out("\n  FORMALIZED SOURCE:")
    for ln in source.strip().splitlines():
        out(f"    | {ln}")
    res = backend.compile(source)
    out(f"\n  COMPILE: verified={res.verified}  ok={res.ok}  "
        f"sorries={len(res.sorries)}  errors={len(res.errors)}")
    for e in res.errors[:4]:
        out(f"    ERROR L{e.line}: {e.message[:160]}")
    for s in res.sorries[:3]:
        out(f"    SORRY goal: {s.goal_state[:160]}")
    out("")

backend.close()
out("trace done")
