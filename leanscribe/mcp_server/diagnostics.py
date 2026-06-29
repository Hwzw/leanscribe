"""Structured diagnostics — the data the whole repair loop conditions on.

The single biggest lever on success rate is conditioning repair on *structured goal
state* rather than raw stderr. These dataclasses are the typed surface of that idea,
and `parse_repl_response` maps the leanprover-community/repl JSON shape onto them.

stdlib-only on purpose (dataclasses, no pydantic) so the core runs anywhere.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class Diagnostic:
    severity: str            # "error" | "warning" | "info"
    line: int
    col: int
    message: str
    goal_state: Optional[str] = None   # pretty-printed `⊢ …` when Lean provides it


@dataclass
class Sorry:
    """An open hole in the proof. The REPL hands back a `proof_state_id` we can target
    independently — this is what makes sorry-driven decomposition possible."""
    line: int
    col: int
    goal_state: str
    proof_state_id: Optional[int] = None


@dataclass
class CompileResult:
    ok: bool                                       # kernel accepted (no error diagnostics)
    diagnostics: List[Diagnostic] = field(default_factory=list)
    sorries: List[Sorry] = field(default_factory=list)
    env_id: Optional[int] = None                   # warm-REPL env handle for incremental work
    elapsed_ms: int = 0

    @property
    def errors(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def verified(self) -> bool:
        """The *real* success condition: kernel-accepted AND no open holes.
        `ok` alone is not enough — a file full of `sorry` also 'compiles'."""
        return self.ok and not self.sorries and not self.errors

    def first_open_goals(self) -> List[Sorry]:
        """Repair targets when there are no explicit sorries: synthesize pseudo-targets
        from error diagnostics that carry a goal state (e.g. `unsolved goals`)."""
        out: List[Sorry] = []
        for d in self.errors:
            if d.goal_state:
                out.append(Sorry(line=d.line, col=d.col, goal_state=d.goal_state))
        return out

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _pos(obj: Optional[Dict[str, Any]]) -> tuple:
    if not obj:
        return (0, 0)
    return (int(obj.get("line", 0)), int(obj.get("column", obj.get("col", 0))))


def parse_repl_response(raw: Dict[str, Any], elapsed_ms: int = 0) -> CompileResult:
    """Map a leanprover-community/repl Command response onto CompileResult.

    Expected (abridged) shape:
        {
          "env": 0,
          "messages": [{"severity": "error", "pos": {"line": 1, "column": 0}, "data": "..."}],
          "sorries":  [{"pos": {"line": 2, "column": 5}, "goal": "⊢ ...", "proofState": 3}]
        }
    """
    diagnostics: List[Diagnostic] = []
    for m in raw.get("messages", []) or []:
        line, col = _pos(m.get("pos"))
        diagnostics.append(
            Diagnostic(
                severity=str(m.get("severity", "error")).lower(),
                line=line,
                col=col,
                message=str(m.get("data", "")).strip(),
                # repl puts the goal in the message body for `unsolved goals`; keep raw.
                goal_state=m.get("goal"),
            )
        )

    sorries: List[Sorry] = []
    for s in raw.get("sorries", []) or []:
        line, col = _pos(s.get("pos"))
        sorries.append(
            Sorry(
                line=line,
                col=col,
                goal_state=str(s.get("goal", "")).strip(),
                proof_state_id=s.get("proofState"),
            )
        )

    ok = not any(d.severity == "error" for d in diagnostics)
    return CompileResult(
        ok=ok,
        diagnostics=diagnostics,
        sorries=sorries,
        env_id=raw.get("env"),
        elapsed_ms=elapsed_ms,
    )
