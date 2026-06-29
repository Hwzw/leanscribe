#!/usr/bin/env python3
"""Run the live agent loop over demo-bank claims — with a HARD per-claim wall-clock bound.

Two modes:

  * orchestrator (default):  `python phase2_bank_run.py <id> [<id> ...]`  (or `all`)
        Runs each claim in its OWN subprocess with an OS-level timeout. Any hang (a stalled
        Gemini request, a runaway tool loop, a wedged Lean REPL) is KILLED and recorded as
        "timeout"; the bank continues. This is the guarantee that a run can never silently
        hang for hours. Writes a JSON array to $LEANSCRIBE_BANK_OUT (or stdout) AND renders
        the writeup figure (eval_results/results.json + baseline_vs_leanscribe.png). Pass
        `all` for the full 11-claim bank. Each worker also runs an honest one-shot baseline
        (same agents, no repair loop), so the figure is a fair "prompt Gemini once" vs.
        "full agent loop" comparison.

  * worker:  `python phase2_bank_run.py --one <id> --out <path>`
        Warms one Lean REPL, runs exactly one claim, writes a 1-element JSON array to <path>.

    GEMINI_API_KEY=… LEANSCRIBE_BANK_OUT=out.json python3 scripts/phase2_bank_run.py \
        sqrt2_irrational infinitude_primes gauss_sum
"""
import json
import os
import re
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

os.environ["LEANSCRIBE_BACKEND"] = "real"
os.environ["LEANSCRIBE_BACKEND_STRICT"] = "true"
os.environ["LEANSCRIBE_AGENTS"] = "live"
os.environ.setdefault("LEANSCRIBE_AGENT_TOOLS", "function")
os.environ["LEANSCRIBE_LEAN_PROJECT"] = os.path.join(_ROOT, "lean")

# Hard kill any single claim after this many seconds (warm-up ~2min + proof budget).
PER_CLAIM_TIMEOUT = float(os.environ.get("LEANSCRIBE_PER_CLAIM_TIMEOUT_S", "360"))


def err(msg):
    print(msg, file=sys.stderr, flush=True)


def _timeout_row(d):
    return {"id": d.id, "claim": d.claim, "tier": d.tier,
            "expected_statement": d.expected_statement, "status": "timeout",
            "baseline_verified": False,
            "loop_verified": False, "kernel_recheck_verified": False, "iterations": 0,
            "has_hole": False, "back_translation": "", "source": "",
            "error": f"hard per-claim timeout after {PER_CLAIM_TIMEOUT:.0f}s"}


# ---------------------------------------------------------------------------- worker
def run_one(claim_id, out_path):
    from leanscribe.config import SETTINGS, has_gemini_key
    from leanscribe.eval.demo_bank import DEMO_BANK

    d = next((x for x in DEMO_BANK if x.id == claim_id), None)
    if d is None:
        err(f"worker: unknown id {claim_id!r}")
        return 2
    if not has_gemini_key():
        err("worker SKIP: no Gemini credential")
        return 3
    try:
        import lean_interact  # noqa: F401
    except ImportError as exc:
        err(f"worker SKIP: lean-interact not importable ({exc})")
        return 3

    import leanscribe.mcp_server.lean_backend as lb
    backend = lb.RealLeanBackend(SETTINGS)
    err(f"worker: warm REPL up; running [{d.id}] (model={SETTINGS.model_strong})")

    from leanscribe.agents.orchestrator import LeanScribe
    from leanscribe.agents.team import make_team
    from leanscribe.eval.run_eval import run_baseline

    # Share ONE warm backend + ONE live team across both arms. The honest baseline is the
    # SAME planner+formalizer compiled exactly once (no repair) — so the only difference from
    # the full run is the agent loop, and the measured lift is attributable to it alone.
    team = make_team(SETTINGS, backend)
    baseline_verified = run_baseline(d.claim, backend, team)
    err(f"worker: baseline one-shot verified={baseline_verified}")

    res = LeanScribe(backend=backend, team=team).run(d.claim)
    recheck = backend.compile(res.source).verified
    row = {"id": d.id, "claim": d.claim, "tier": d.tier,
           "expected_statement": d.expected_statement, "status": res.status,
           "baseline_verified": bool(baseline_verified),
           "loop_verified": bool(res.verified), "kernel_recheck_verified": bool(recheck),
           "iterations": res.iterations,
           "has_hole": bool(re.search(r"\b(sorry|admit)\b", res.source)),
           "back_translation": res.back_translation, "source": res.source}
    backend.close()
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump([row], fh)
    mark = "✓" if row["kernel_recheck_verified"] and not row["has_hole"] else "✗"
    err(f"worker: {mark} [{d.id}] status={row['status']} verified={row['kernel_recheck_verified']} "
        f"baseline={row['baseline_verified']} iters={row['iterations']}")
    return 0


# ---------------------------------------------------------------- orchestrator (default)
def orchestrate(ids):
    from leanscribe.eval.demo_bank import DEMO_BANK, by_tier
    by_id = {d.id: d for d in DEMO_BANK}
    if ids == ["all"]:                       # `phase2_bank_run.py all` -> the full 11-claim bank
        claims = list(DEMO_BANK)
    else:
        claims = [by_id[i] for i in ids if i in by_id] if ids else by_tier("A")

    scratch = os.path.join(
        os.environ.get("TMPDIR", "/tmp"), "leanscribe_bank")
    os.makedirs(scratch, exist_ok=True)
    err(f"bank: {len(claims)} claim(s), per-claim hard timeout={PER_CLAIM_TIMEOUT:.0f}s\n")

    results = []
    for d in claims:
        err(f"→ [{d.id}] {d.claim}")
        out_path = os.path.join(scratch, f"claim_{d.id}.json")
        if os.path.exists(out_path):
            os.remove(out_path)
        cmd = [sys.executable, os.path.abspath(__file__), "--one", d.id, "--out", out_path]
        try:
            # Worker stdout (lean-interact's `lake` banner) -> discard; stderr -> our stderr.
            subprocess.run(cmd, timeout=PER_CLAIM_TIMEOUT, env=os.environ,
                           stdout=subprocess.DEVNULL, stderr=sys.stderr, cwd=_ROOT)
        except subprocess.TimeoutExpired:
            err(f"  ✗ [{d.id}] HARD TIMEOUT after {PER_CLAIM_TIMEOUT:.0f}s — killed, continuing")
            results.append(_timeout_row(d))
            continue
        if os.path.exists(out_path):
            try:
                results.extend(json.load(open(out_path)))
            except Exception as exc:
                err(f"  ✗ [{d.id}] worker produced no valid result ({exc!r})")
                results.append({**_timeout_row(d), "status": "error",
                                "error": f"worker output unreadable: {exc!r}"})
        else:
            err(f"  ✗ [{d.id}] worker exited without writing a result")
            results.append({**_timeout_row(d), "status": "error",
                            "error": "worker wrote no output"})

    n_ok = sum(1 for r in results if r["kernel_recheck_verified"] and not r["has_hole"])
    n_base = sum(1 for r in results if r.get("baseline_verified"))
    err(f"\n{n_base}/{len(results)} one-shot baseline · {n_ok}/{len(results)} LeanScribe "
        f"(kernel-verified, hole-free)")

    # Render the writeup figure: baseline (one-shot Gemini) vs LeanScribe (full loop).
    try:
        from leanscribe.eval.run_eval import Row, write_outputs
        write_outputs([Row.from_bank_dict(r) for r in results],
                      out_dir=os.path.join(_ROOT, "eval_results"))
        err("wrote eval_results/results.json + baseline_vs_leanscribe.png")
    except Exception as exc:
        err(f"(eval chart skipped: {exc!r})")

    payload = json.dumps(results, indent=2)
    out = os.environ.get("LEANSCRIBE_BANK_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(payload)
        err(f"wrote results -> {out}")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--one" in args:
        cid = args[args.index("--one") + 1]
        opath = args[args.index("--out") + 1]
        sys.exit(run_one(cid, opath))
    sys.exit(orchestrate([a for a in args if not a.startswith("-")]))
