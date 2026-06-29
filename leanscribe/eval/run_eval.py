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

from ..agents import formalizer as formalizer_mod
from ..agents import planner as planner_mod
from ..agents.orchestrator import LeanScribe
from ..config import SETTINGS
from ..mcp_server.lean_backend import get_backend
from .demo_bank import DEMO_BANK, DemoClaim

_OUT_DIR = "eval_results"


@dataclass
class Row:
    id: str
    tier: str
    baseline_verified: bool      # one-shot Gemini, NO repair loop
    leanscribe_verified: bool    # full agent loop


def run_baseline(claim: str) -> bool:
    """One-shot: plan -> formalize -> compile ONCE. No repair, no decomposition.
    This is the apples-to-apples 'just prompt an LLM' control."""
    backend = get_backend(SETTINGS)
    plan = planner_mod.stub(claim)
    source = formalizer_mod.stub(plan)
    return backend.compile(source).verified


def run() -> List[Row]:
    rows: List[Row] = []
    scribe = LeanScribe()
    for d in DEMO_BANK:  # type: DemoClaim
        baseline = run_baseline(d.claim)
        full = scribe.run(d.claim).verified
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


def main() -> None:
    print(f"LeanScribe eval — backend={SETTINGS.backend}")
    rows = run()
    summary = summarize(rows)
    os.makedirs(_OUT_DIR, exist_ok=True)
    with open(os.path.join(_OUT_DIR, "results.json"), "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "rows": [asdict(r) for r in rows]}, fh, indent=2)
    maybe_chart(summary, os.path.join(_OUT_DIR, "baseline_vs_leanscribe.png"))
    print("-" * 60)
    print(f"  one-shot Gemini : {summary['baseline_rate']}%  "
          f"({summary['baseline_verified']}/{summary['n']})")
    print(f"  LeanScribe      : {summary['leanscribe_rate']}%  "
          f"({summary['leanscribe_verified']}/{summary['n']})")
    if SETTINGS.backend == "mock":
        print("  NOTE: mock numbers are illustrative — run with LEANSCRIBE_BACKEND=real.")


if __name__ == "__main__":
    main()
