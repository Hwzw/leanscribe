"""Orchestrator — the root agent and the oracle loop.

Two faces, by design:
  * `LeanScribe.run()` is the reference implementation of the §5 algorithm (warm oracle ->
    decompose by sorry -> best-of-N repair -> verifier gate -> graceful failure). It runs
    OFFLINE on the mock backend + agent stubs, so the whole control flow is testable with
    zero external services. This is what the smoke test and CI exercise.
  * `build_root_agent()` wires the same four agents as an idiomatic ADK graph (Sequential +
    Loop) over the Lean MCP toolset, for `adk web`, the Agents CLI, and Agent Runtime
    deployment. The two meet at the shared prompts and MCP tools.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import List, Optional, Tuple

from ..config import BUDGET, SETTINGS, Budget
from ..mcp_server.diagnostics import CompileResult, Sorry
from ..mcp_server.lean_backend import LeanBackend, get_backend
from ..mcp_server.premise_search import search_premises
from . import formalizer as formalizer_mod
from . import planner as planner_mod
from . import repair as repair_mod
from . import verifier as verifier_mod
from .team import AgentTeam, make_team


@dataclass
class Result:
    claim: str
    status: str                       # "verified" | "drift" | "exhausted"
    source: str
    iterations: int
    back_translation: str = ""
    diagnostics: List[str] = field(default_factory=list)

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    def render(self) -> str:
        head = f"[{'✓ VERIFIED' if self.verified else '✗ ' + self.status.upper()}] "
        head += f"({self.iterations} iter)  {self.claim}"
        lines = [head, "-" * 72, self.source.rstrip()]
        if self.back_translation:
            lines += ["-" * 72, f"back-translation: {self.back_translation}"]
        if self.diagnostics:
            lines += ["-" * 72, "remaining diagnostics:"] + [f"  • {d}" for d in self.diagnostics]
        return "\n".join(lines)


def _score(res: CompileResult) -> Tuple[int, int]:
    """Lower is better: fewer errors, then fewer open holes. The best-of-N selector."""
    return (len(res.errors), len(res.sorries))


class LeanScribe:
    def __init__(self, backend: Optional[LeanBackend] = None, budget: Budget = BUDGET,
                 team: Optional[AgentTeam] = None) -> None:
        self.backend = backend or get_backend(SETTINGS)
        self.budget = budget
        # The team is the seam to the four sub-agents: StubTeam (offline) or LiveTeam (Gemini,
        # via an ADK Runner). It binds its in-process Lean tools to THIS warm backend.
        self.team = team or make_team(SETTINGS, self.backend)

    # --- the oracle loop -----------------------------------------------------------
    def run(self, claim: str) -> Result:
        plan = self.team.plan(claim)
        premises = search_premises(plan.statement or claim, settings=SETTINGS)
        source = self.team.formalize(plan, premises)
        start = time.monotonic()
        res = self.backend.compile(source)

        for step in range(self.budget.max_iters):
            if res.verified:
                verdict = self.team.verify(claim, plan.statement, source)
                if verdict.passed:
                    return Result(claim, "verified", source, step,
                                  back_translation=verdict.back_translation)
                # Statement drift: re-specify and re-formalize (do not accept the proof).
                if verdict.corrected_spec:
                    plan = replace(plan, statement=verdict.corrected_spec)
                    premises = search_premises(plan.statement or claim, settings=SETTINGS)
                source = self.team.formalize(plan, premises)
                res = self.backend.compile(source)
                continue

            # Decompose: attack each open goal/sorry; best-of-N per target.
            targets = res.sorries or res.first_open_goals() or [Sorry(0, 0, claim)]
            for target in targets:
                source, res = self._repair_one(claim, source, target, res)
                if res.verified:
                    break

            if time.monotonic() - start > self.budget.wall_clock_s:
                break

        # Graceful failure: hand back the best partial + why it stopped.
        return Result(claim, "exhausted" if not res.verified else "verified", source,
                      self.budget.max_iters,
                      diagnostics=[d.message for d in res.diagnostics])

    def _repair_one(self, claim: str, source: str, target: Sorry,
                    current: CompileResult) -> Tuple[str, CompileResult]:
        """One decomposed goal: retrieve premises by GOAL STATE, propose K tactics, let
        the oracle pick the patch that scores best."""
        query = target.goal_state or claim
        premises = search_premises(query, settings=SETTINGS)
        suggestion = self.backend.run_tactic(source, {"line": target.line, "col": target.col})
        candidates = self.team.repair_candidates(
            target, premises, suggestion.get("tactic_suggestion"), source)

        best_source, best_res = source, current
        for tactic in candidates[: self.budget.best_of_n]:
            cand = repair_mod.apply(source, tactic)
            cres = self.backend.compile(cand)          # the oracle scores every candidate
            if _score(cres) < _score(best_res):
                best_source, best_res = cand, cres
            if cres.verified:
                break
        return best_source, best_res


# --- ADK graph (for `adk web` / Agents CLI / Agent Runtime) -------------------------
def build_lean_toolset():
    """Connect to the Lean MCP server (`leanscribe-mcp`) over stdio as an ADK toolset."""
    from .team import build_mcp_toolset
    return build_mcp_toolset(SETTINGS)


def build_root_agent():
    """Idiomatic ADK composition: plan -> formalize -> (repair loop) -> verify, all sharing
    the Lean MCP tools. Exposed as `root_agent` for `adk web` discovery."""
    from google.adk.agents import LoopAgent, SequentialAgent  # type: ignore

    tools = [build_lean_toolset()]
    repair_loop = LoopAgent(
        name="repair_loop",
        sub_agents=[repair_mod.build(tools=tools)],
        max_iterations=BUDGET.max_iters,   # the COMPILER is the real stop condition; this only caps cost
    )
    return SequentialAgent(
        name="leanscribe",
        sub_agents=[
            planner_mod.build(tools=tools),
            formalizer_mod.build(tools=tools),
            repair_loop,
            verifier_mod.build(tools=tools),
        ],
    )


def cli() -> None:
    """Entrypoint for `leanscribe "<claim>"`. Runs the offline reference loop."""
    import sys
    claim = " ".join(sys.argv[1:]).strip() or "For all natural numbers n, 6 divides n^3 - n."
    print(LeanScribe().run(claim).render())


if __name__ == "__main__":
    cli()
