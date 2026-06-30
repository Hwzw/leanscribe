"""Baseline (one-shot, no loop) vs. full LeanScribe — the success-rate harness.

    python -m leanscribe.eval.run_eval         # or: leanscribe-eval

Writes eval_results/results.json and (if matplotlib is installed) a bar chart. With
LEANSCRIBE_BACKEND=mock the numbers are ILLUSTRATIVE (the mock accepts any hole-free
source); run with the real backend for the figure that goes in the writeup.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from typing import Dict, List

from ..agents.orchestrator import LeanScribe
from ..agents.team import make_team
from ..config import SETTINGS
from ..mcp_server.lean_backend import get_backend
from ..mcp_server.premise_search import search_premises
from .demo_bank import DEMO_BANK, DemoClaim
from .putnam_bank import PUTNAM_BANK

_OUT_DIR = "eval_results"


def select_bank(name: str = "demo") -> List[DemoClaim]:
    """Pick the claim bank by name (LEANSCRIBE_EVAL_BANK): demo | putnam | all."""
    name = (name or "demo").lower()
    if name == "putnam":
        return list(PUTNAM_BANK)
    if name in ("all", "both"):
        return list(DEMO_BANK) + list(PUTNAM_BANK)
    return list(DEMO_BANK)


@dataclass
class Row:
    id: str
    tier: str
    baseline_verified: bool      # one-shot Gemini, NO repair loop
    leanscribe_verified: bool    # full agent loop

    @classmethod
    def from_bank_dict(cls, d: dict) -> "Row":
        """Adapt a scripts/phase2_bank_run.py result row to the eval Row shape.
        LeanScribe counts only as verified if the kernel re-check passes AND no hole remains."""
        full = bool(d.get("kernel_recheck_verified")) and not bool(d.get("has_hole"))
        return cls(id=d["id"], tier=d.get("tier", "?"),
                   baseline_verified=bool(d.get("baseline_verified")),
                   leanscribe_verified=full)


def run_baseline(claim: str, backend, team) -> bool:
    """One-shot control: the SAME planner + formalizer the full loop uses, but compiled
    exactly ONCE — no repair, no decomposition, no best-of-N, no verifier gate. The agent
    loop is therefore the only independent variable between the two bars.

    With LEANSCRIBE_AGENTS=live this is a genuine 'just prompt Gemini once' baseline (the
    honest comparison for the writeup chart); with the stub team it is the deterministic
    offline control. It even hands the baseline the retrieved premises, so the baseline is
    a strong control and the measured lift is attributable purely to the loop."""
    plan = team.plan(claim)
    premises = search_premises(plan.statement or claim, settings=SETTINGS)
    source = team.formalize(plan, premises)
    return backend.compile(source).verified


def run(bank: List[DemoClaim] = DEMO_BANK) -> List[Row]:
    rows: List[Row] = []
    # One warm backend + one team, shared by both arms: Mathlib warms once, and baseline and
    # full run on identical agents so only the repair loop differs.
    backend = get_backend(SETTINGS)
    team = make_team(SETTINGS, backend)
    scribe = LeanScribe(backend=backend, team=team)
    for d in bank:  # type: DemoClaim
        try:
            baseline = run_baseline(d.claim, backend, team)
            full = scribe.run(d.claim).verified
        except Exception as exc:
            # A pathological claim can kill the warm REPL beyond restart (or otherwise raise).
            # Never lose the rest of the bank: record this claim as a failure, rebuild the warm
            # backend + team, and continue. (The isolated runner in scripts/phase2_bank_run.py
            # gets this for free via subprocess isolation; the in-process path needs it explicit.)
            print(f"  {d.id:24s} [{d.tier}]  ERROR {type(exc).__name__}: {str(exc)[:70]} — re-warming")
            rows.append(Row(d.id, d.tier, False, False))
            try:
                backend.close()
            except Exception:
                pass
            try:
                backend = get_backend(SETTINGS)
                team = make_team(SETTINGS, backend)
                scribe = LeanScribe(backend=backend, team=team)
            except Exception as exc2:
                print(f"  re-warm failed ({type(exc2).__name__}); remaining claims will fail")
            continue
        rows.append(Row(d.id, d.tier, baseline, full))
        print(f"  {d.id:24s} [{d.tier}]  baseline={'✓' if baseline else '·'}  "
              f"leanscribe={'✓' if full else '·'}")
    return rows


def summarize(rows: List[Row]) -> Dict[str, object]:
    n = len(rows) or 1
    base = sum(r.baseline_verified for r in rows)
    full = sum(r.leanscribe_verified for r in rows)
    return {
        "n": len(rows),
        "baseline_verified": base,
        "leanscribe_verified": full,
        "baseline_rate": round(100 * base / n, 1),
        "leanscribe_rate": round(100 * full / n, 1),
        "backend": SETTINGS.backend,
    }


def maybe_chart(summary: Dict[str, object], path: str) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        print("  (matplotlib not installed — skipping chart; install '.[eval]')")
        return
    fig, ax = plt.subplots(figsize=(4, 4))
    ax.bar(["one-shot\nGemini", "LeanScribe"],
           [summary["baseline_rate"], summary["leanscribe_rate"]],
           color=["#bbbbbb", "#2266dd"])
    ax.set_ylabel("kernel-verified correct (%)")
    ax.set_ylim(0, 100)
    ax.set_title(f"Autoformalization success (n={summary['n']}, backend={summary['backend']})")
    for i, v in enumerate([summary["baseline_rate"], summary["leanscribe_rate"]]):
        ax.text(i, v + 2, f"{v}%", ha="center")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    print(f"  wrote {path}")


def write_outputs(rows: List[Row], out_dir: str = _OUT_DIR) -> Dict[str, object]:
    """Summarize rows, write results.json, and render the bar chart. Shared by `main()` and
    by scripts/phase2_bank_run.py (which produces rows via `Row.from_bank_dict`)."""
    summary = summarize(rows)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "rows": [asdict(r) for r in rows]}, fh, indent=2)
    maybe_chart(summary, os.path.join(out_dir, "baseline_vs_leanscribe.png"))
    print("-" * 60)
    print(f"  one-shot Gemini : {summary['baseline_rate']}%  "
          f"({summary['baseline_verified']}/{summary['n']})")
    print(f"  LeanScribe      : {summary['leanscribe_rate']}%  "
          f"({summary['leanscribe_verified']}/{summary['n']})")
    return summary


def main() -> None:
    bank_name = os.environ.get("LEANSCRIBE_EVAL_BANK", "demo")
    bank = select_bank(bank_name)
    print(f"LeanScribe eval — backend={SETTINGS.backend}, agents={SETTINGS.agents}, "
          f"bank={bank_name} (n={len(bank)})")
    summary = write_outputs(run(bank))
    if SETTINGS.backend == "mock" or SETTINGS.agents != "live":
        print("  NOTE: numbers are illustrative — for the real figure run with "
              "LEANSCRIBE_BACKEND=real LEANSCRIBE_AGENTS=live.")


if __name__ == "__main__":
    main()
