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

import re
import time
from dataclasses import dataclass, field, replace
from typing import Callable, List, Optional, Tuple

from ..config import BUDGET, SETTINGS, Budget, Settings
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


_HYP_NAME = re.compile(r"\b[hH][\w']*\b")


def _normalize_block(block: str) -> str:
    """Rename-tolerant fingerprint of a sub-proof block. The model re-emits a rejected
    block under fresh hypothesis names (h_cancel / hdiv / h1 / hk …); collapsing
    hypothesis-style identifiers to one token and canonicalizing whitespace lets the
    duplicate check catch those without an exact string match."""
    return re.sub(r"\s+", " ", _HYP_NAME.sub("h", block)).strip()


# --- observability: a decoupled trace hook the UI consumes -------------------------
# `run(claim, on_event=cb)` calls cb once per step with a small JSON-friendly dict (a `stage`
# key + fields). It is a no-op by default, so the eval / CLI / tests are unchanged, while the
# Streamlit UI renders "exactly what's going on behind the scenes" from the same stream. A
# callback that raises is swallowed — rendering must never crash the proof loop.
Emitter = Callable[..., None]


def _make_emitter(on_event: Optional[Callable[[dict], None]]) -> Emitter:
    if on_event is None:
        return lambda *a, **k: None

    def emit(stage: str, **fields) -> None:
        try:
            on_event({"stage": stage, **fields})
        except Exception:
            pass

    return emit


def _premise_dicts(premises) -> List[dict]:
    out: List[dict] = []
    for p in (premises or [])[:8]:
        out.append({"name": getattr(p, "name", "") or "",
                    "signature": getattr(p, "signature", "") or "",
                    "score": round(float(getattr(p, "score", 0.0) or 0.0), 3)})
    return out


def _compile_event(res: CompileResult, source: str) -> dict:
    return {
        "verified": res.verified,
        "ok": res.ok,
        "elapsed_ms": res.elapsed_ms,
        "errors": [{"line": d.line, "message": d.message, "goal_state": d.goal_state}
                   for d in res.errors][:6],
        "sorries": [{"line": s.line, "goal_state": s.goal_state} for s in res.sorries][:6],
        "source": source,
    }


class LeanScribe:
    def __init__(self, backend: Optional[LeanBackend] = None, budget: Budget = BUDGET,
                 team: Optional[AgentTeam] = None, settings: Settings = SETTINGS) -> None:
        # One Settings object threads through the whole run (backend, team, premise search), so a
        # caller — the UI especially — can drive a fully self-contained run without mutating the
        # process-global SETTINGS or relying on import-time env.
        self.settings = settings
        self.backend = backend or get_backend(settings)
        self.budget = budget
        # The team is the seam to the four sub-agents: StubTeam (offline) or LiveTeam (Gemini,
        # via an ADK Runner). It binds its in-process Lean tools to THIS warm backend.
        self.team = team or make_team(settings, self.backend)
        self._deadline: Optional[float] = None   # set per-run; checked inside the repair loop

    def _out_of_time(self) -> bool:
        return self._deadline is not None and time.monotonic() > self._deadline

    # --- the oracle loop -----------------------------------------------------------
    def run(self, claim: str, on_event: Optional[Callable[[dict], None]] = None) -> Result:
        emit = _make_emitter(on_event)
        emit("start", claim=claim, backend=type(self.backend).__name__,
             agents=self.settings.agents, budget={"max_iters": self.budget.max_iters,
             "best_of_n": self.budget.best_of_n, "wall_clock_s": self.budget.wall_clock_s,
             "max_depth": self.budget.max_depth})

        plan = self.team.plan(claim)
        emit("plan", statement=plan.statement, sketch=plan.sketch, hints=list(plan.hints))
        premises = search_premises(plan.statement or claim, settings=self.settings)
        emit("premises", phase="initial", query=plan.statement or claim,
             premises=_premise_dicts(premises))
        source = self.team.formalize(plan, premises)
        emit("formalize", phase="initial", source=source)
        start = time.monotonic()
        self._deadline = start + self.budget.wall_clock_s
        res = self.backend.compile(source)
        emit("compile", phase="initial", **_compile_event(res, source))
        failures: dict = {}   # goal_state -> tactics compiled and rejected (run-lifetime memory)

        for step in range(self.budget.max_iters):
            emit("iteration", step=step)
            if res.verified:
                verdict = self.team.verify(claim, plan.statement, source)
                drift = (not verdict.passed) and bool(verdict.corrected_spec)
                emit("verify", passed=verdict.passed, back_translation=verdict.back_translation,
                     reason=verdict.reason, corrected_spec=verdict.corrected_spec, drift=drift)
                if verdict.passed:
                    emit("done", status="verified", verified=True, iterations=step,
                         source=source, back_translation=verdict.back_translation, diagnostics=[])
                    return Result(claim, "verified", source, step,
                                  back_translation=verdict.back_translation)
                # Statement drift: re-specify and re-formalize (do not accept the proof).
                if verdict.corrected_spec:
                    plan = replace(plan, statement=verdict.corrected_spec)
                    premises = search_premises(plan.statement or claim, settings=self.settings)
                    emit("premises", phase="re-spec", query=plan.statement or claim,
                         premises=_premise_dicts(premises))
                source = self.team.formalize(plan, premises)
                emit("formalize", phase="re-formalize", source=source)
                res = self.backend.compile(source)
                emit("compile", phase="re-formalize", **_compile_event(res, source))
                continue

            # Decompose: attack each open goal/sorry; best-of-N per target. `failures` is the
            # run's per-goal memory of compiled-and-rejected tactics: candidates in it are never
            # recompiled, and the live repair prompt shows it so the model changes approach
            # instead of re-proposing `omega` for 8 iterations.
            targets = res.sorries or res.first_open_goals() or [Sorry(0, 0, claim)]
            for target in targets:
                source, res = self._repair_one(claim, source, target, res, emit,
                                               failures=failures)
                if res.verified or self._out_of_time():
                    break

            if time.monotonic() - start > self.budget.wall_clock_s:
                emit("timeout", elapsed_s=round(time.monotonic() - start, 1),
                     wall_clock_s=self.budget.wall_clock_s)
                break

        # Exit gate. A proof that only became kernel-verified on the FINAL iteration never
        # re-entered the top of the loop, so it has not yet faced the verifier. It must still
        # pass the anti-drift gate before we call it a success — otherwise a drifted proof that
        # happens to close on the last step would bypass the one check that matters most.
        if res.verified:
            verdict = self.team.verify(claim, plan.statement, source)
            drift = (not verdict.passed) and bool(verdict.corrected_spec)
            emit("verify", passed=verdict.passed, back_translation=verdict.back_translation,
                 reason=verdict.reason, corrected_spec=verdict.corrected_spec, drift=drift)
            status = "verified" if verdict.passed else "drift"
            diagnostics = [] if verdict.passed else ([verdict.reason] if verdict.reason else [])
            emit("done", status=status, verified=verdict.passed,
                 iterations=self.budget.max_iters, source=source,
                 back_translation=verdict.back_translation, diagnostics=diagnostics)
            return Result(claim, status, source, self.budget.max_iters,
                          back_translation=verdict.back_translation, diagnostics=diagnostics)

        # Graceful failure: hand back the best partial + why it stopped.
        diagnostics = [d.message for d in res.diagnostics]
        emit("done", status="exhausted", verified=False, iterations=self.budget.max_iters,
             source=source, back_translation="", diagnostics=diagnostics)
        return Result(claim, "exhausted", source, self.budget.max_iters, diagnostics=diagnostics)

    def _repair_one(self, claim: str, source: str, target: Sorry,
                    current: CompileResult, emit: Optional[Emitter] = None,
                    depth: int = 0, failures: Optional[dict] = None) -> Tuple[str, CompileResult]:
        """One decomposed goal: retrieve premises by GOAL STATE, propose K tactics, let the
        oracle pick the patch that scores best. Two phases: the FREE deterministic candidates
        (which include the automated `run_tactic` suggestion) are compiled first, and the
        model is consulted only if they leave the hole open — goals automation closes never
        pay a Gemini round-trip. If no single tactic closes the goal and recursion budget
        remains, fall back to a MULTI-STEP sub-proof and recurse the same loop into the
        sub-holes it opens — recursive hole-filling."""
        emit = emit or (lambda *a, **k: None)
        failures = failures if failures is not None else {}
        query = target.goal_state or claim
        failed = failures.setdefault(query, [])
        premises = search_premises(query, settings=self.settings)
        suggestion = self.backend.run_tactic(source, {"line": target.line, "col": target.col})

        best_source, best_res = source, current
        chosen, tried, tried_now = None, [], set()

        def _label(t):  # trace-only: a full-source candidate is a file, not a tactic string
            return "«full patched source»" if t and t.startswith(repair_mod.FULL_SOURCE) else t

        def _attempt(candidates) -> bool:
            """Compile up to best_of_n NEW candidates (skipping this run's known failures for
            this goal — so successive iterations walk DOWN the list instead of re-trying the
            same three). Returns True on a kernel-verified close."""
            nonlocal best_source, best_res, chosen
            n = 0
            for tactic in candidates:
                if not tactic or tactic in tried_now or tactic in failed:
                    continue
                if n >= self.budget.best_of_n:
                    break
                n += 1
                tried_now.add(tactic)
                cand = repair_mod.apply(source, tactic, target)
                cres = self.backend.compile(cand)      # the oracle scores every candidate
                tried.append({"tactic": _label(tactic), "score": list(_score(cres)),
                              "verified": cres.verified})
                if _score(cres) < _score(best_res):
                    best_source, best_res, chosen = cand, cres, tactic
                if cres.verified:
                    chosen = tactic
                    return True
                # No improvement over the incoming state -> remember the failure for the rest
                # of the run (full-source candidates are cache-cheap to retry; skip those).
                if (_score(cres) >= _score(current)
                        and not tactic.startswith(repair_mod.FULL_SOURCE)):
                    failed.append(tactic)
            return False

        # Phase 1: free deterministic candidates — no model call.
        closed = _attempt(self.team.quick_candidates(
            target, premises, suggestion.get("tactic_suggestion")))
        # Phase 2: the model proposes only when automation left the hole open AND the wall
        # clock still has room (a 45-120s model call must not start past the deadline).
        if not (closed or len(best_res.sorries) < len(current.sorries)
                or self._out_of_time()):
            _attempt(self.team.repair_candidates(
                target, premises, suggestion.get("tactic_suggestion"), source,
                failed=list(failed)))
        emit("repair", target_goal=(target.goal_state or "")[:400],
             suggestion=suggestion.get("tactic_suggestion"), premises=_premise_dicts(premises),
             candidates=tried, chosen=_label(chosen), score_before=list(_score(current)),
             score_after=list(_score(best_res)), verified=best_res.verified, source=best_source,
             depth=depth)

        # Recursive hole-filling. No single atomic tactic closed THIS hole (the open-hole count
        # didn't drop) — the exact gap the Putnam run exposed, where a `have … := by sorry` that
        # needs a multi-step sub-proof stalled at statement + sorry. Ask for a structured block,
        # splice it in place of the hole, and recurse the loop into any sub-holes it opens.
        # Depth-bounded; splice into the ORIGINAL `source` (where the hole is intact), and only
        # keep the result if it strictly beats the atomic best — otherwise the clean localized
        # `sorry` is the better graceful-failure artifact.
        hole_closed = best_res.verified or len(best_res.sorries) < len(current.sorries)
        if (not hole_closed) and depth < self.budget.max_depth and not self._out_of_time():
            # Subproof failure memory: the 2026-07-06 kernel trace showed the model
            # regenerating one rejected block six times under fresh hypothesis names, so
            # rejected blocks are remembered per goal (shown in the prompt) and compared
            # rename-tolerantly before paying another compile + recursion.
            sub_failed = failures.setdefault("SUBPROOF::" + query, [])
            block = self.team.subproof(target, premises, source, failed=list(sub_failed))
            seen_blocks = {_normalize_block(b) for b in sub_failed}
            if block and block.strip() in ("sorry", "admit"):
                block = ""
            if block and _normalize_block(block) in seen_blocks:
                emit("subproof", depth=depth, target_goal=(target.goal_state or "")[:400],
                     block=block, skipped="duplicate of a previously rejected sub-proof",
                     verified=False, source=best_source)
                block = ""
            if block:
                spliced = repair_mod.apply(source, block, target)
                sres = self.backend.compile(spliced)
                emit("subproof", depth=depth, target_goal=(target.goal_state or "")[:400],
                     block=block, score_before=list(_score(best_res)),
                     score_after=list(_score(sres)), verified=sres.verified, source=spliced)
                # Fill the sub-holes the block opened, left-to-right, one level deeper. Bounded by
                # a guard and a strict-progress check so a stubborn sub-leaf can't spin.
                guard, prev = 0, _score(sres)
                while (sres.sorries and not sres.verified
                       and guard < self.budget.best_of_n * 4 and not self._out_of_time()):
                    spliced, sres = self._repair_one(
                        claim, spliced, sres.sorries[0], sres, emit, depth + 1, failures)
                    guard += 1
                    if _score(sres) >= prev:          # no forward progress -> stop recursing here
                        break
                    prev = _score(sres)
                if _score(sres) < _score(best_res):
                    best_source, best_res = spliced, sres
                else:
                    sub_failed.append(block)          # rejected: remember it for this goal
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
