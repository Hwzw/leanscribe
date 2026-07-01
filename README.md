# LeanScribe

**An AI agent that structurally cannot lie to you.** Give it a mathematical claim in
plain English; it returns a **Lean 4 proof the kernel actually accepts**. Not a
plausible-looking proof — a *machine-checked* one. The headline is the thing an LLM cannot
fake: **if it typechecks, it's correct.** Formal mathematics is just the proving ground;
the principle — ground every model claim in an external verifier before the user sees it —
is the antidote to hallucination.

> Capstone for *Kaggle's 5-Day AI Agents: Intensive Vibe Coding Course with Google*.
> **Track 4 (Freestyle)**, framed as verifiable / trustworthy AI. Design rationale:
> [lean_autoformalization_agent.md](lean_autoformalization_agent.md).

---

## Why an agent (not a prompt)

Autoformalization is the textbook case where one LLM call fails and a loop succeeds,
because there is a **ground-truth oracle**: the Lean kernel gives a hard pass/fail per
attempt, with *structured* error output (goal states, `unsolved goals`, `type mismatch`).
The agent **acts, observes the compiler, and corrects** — conditioning repair on the
actual `⊢` goal state, not free text. Correctness is outsourced to the kernel; the LLM is
the glue and the search heuristic.

## Architecture

```
        User claim ──► Orchestrator (ADK graph: budget, routing, shared state)
                          │
        ┌─────────────────┼──────────────────┬───────────────────┐
        ▼                 ▼                  ▼                   ▼
     Planner          Formalizer          Repair  ◄─best-of-N─►  Verifier (gate)
   NL→statement     spec→Lean source    diagnostics→K patches   spec-diff +
   + have-skeleton  (first attempt)     (per-sorry, parallel;   back-translation
                                         oracle selects best)   (anti-drift)
        └────────────────── all call ──────────────────┘
                          ▼
        ┌──────── Lean MCP Server   (= TRUST BOUNDARY) ──────────────┐
        │  compile · search_premises · run_tactic · check_statement   │  also usable from
        │  [Agent Skills: tactic-pattern cards, progressive disclosure]│  Antigravity (MCP)
        └───────────────────────────┬─────────────────────────────────┘
                                     ▼  SANDBOX: no net · RO Mathlib · cpu/mem/wall caps
                  Warm Lean REPL session (LeanInteract → leanprover-community/repl)
                  imports + Mathlib loaded ONCE → fast repeated compiles
```

The **warm REPL** is the key performance choice: imports load once, so every compile is
cheap — which is what makes on-camera latency tolerable and **best-of-N** affordable. The
**verifier** is a separate gate against *statement drift* (the agent quietly weakening the
theorem): it diffs the proved statement against the spec **and** back-translates it to
English to compare with the original claim.

## Concepts demonstrated (5–6 of 6)

| Concept | Where |
| --- | --- |
| Multi-agent (ADK) | [`leanscribe/agents/`](leanscribe/agents/) — planner / formalizer / repair / verifier under an orchestrator |
| MCP Server | [`leanscribe/mcp_server/server.py`](leanscribe/mcp_server/server.py) — the Lean toolchain as four typed tools |
| Antigravity | built in it; the Lean MCP server registers natively; Browser Subagent tests the frontend (video) |
| Security | [`leanscribe/mcp_server/sandbox.py`](leanscribe/mcp_server/sandbox.py) — we execute LLM-written code, so we sandbox it |
| Agent Skills / Agents CLI | [`leanscribe/skills/`](leanscribe/skills/) tactic cards (progressive disclosure); `agents-cli` scaffolds/evals/deploys |
| Deployability | ADK → Agent Runtime + containerized Lean MCP (see [deploy/](deploy/)) |

## Quickstart (mock mode — no Lean, no API key, no installs)

The core oracle abstraction and the full repair loop run against a **deterministic mock
oracle**, so you can see the control flow immediately:

```bash
python3 scripts/smoke_test.py                      # dependency-free core checks
PYTHONPATH=. python3 -m leanscribe.agents.orchestrator "For all n, 6 divides n^3 - n."
PYTHONPATH=. python3 -m leanscribe.eval.run_eval    # baseline (one-shot) vs full LeanScribe
```

In mock mode the eval prints a 0% (one-shot) vs 100% (LeanScribe) contrast — *illustrative*
numbers that demonstrate the harness. Real numbers come from the real backend below.

## Real mode (kernel-checked proofs)

```bash
# 1) Python 3.10+ (ADK 2.0 requires it). Install with the extras you want:
pip install -e '.[all]'                 # lean-interact + google-adk + mcp + matplotlib

# 2) Build the Lean project + fetch the prebuilt Mathlib cache (one-time, ~minutes):
cd lean && lake exe cache get && lake build && cd ..

# 3) Configure (NEVER commit .env):
cp .env.example .env                    # set GEMINI_API_KEY, LEANSCRIBE_BACKEND=real

# 4) Run the Lean MCP server (stdio) and/or the agent:
leanscribe-mcp                          # the MCP server, for ADK / Antigravity
leanscribe "Every natural number is at most its successor."
leanscribe-eval                         # writes eval_results/baseline_vs_leanscribe.png
```

The ADK graph for `adk web` / Agents CLI / Agent Runtime is built by
[`build_root_agent()`](leanscribe/agents/orchestrator.py) (expose it as `root_agent`).

## Live trace UI

Watch the loop work, step by step — **plan → premises → formalize → compile (with structured
diagnostics) → best-of-N repair → anti-drift verify** — in the browser:

```bash
pip install -e '.[ui]'                  # adds Streamlit
leanscribe-ui                           # or: streamlit run leanscribe/ui/app.py
```

Type a claim or upload a `.txt`/`.md` of claims (one per line); pick the **mock** oracle for
an instant no-Lean demo or **real** for kernel-checked proofs. The example menu includes the
tiered demo bank and a **Putnam-style** bank. Every row in the trace is one event from the
orchestrator's `on_event` hook — nothing staged. (Efficiency: the live loop defaults to
`LEANSCRIBE_AGENT_TOOLS=none` — the orchestrator owns every oracle call, one Gemini round-trip
per step — and memoizes compiles, so best-of-N / re-formalize revisits are free cache hits.)

## Project layout

```
leanscribe/
  mcp_server/   diagnostics.py · lean_backend.py (Mock+Real warm REPL) · sandbox.py
                premise_search.py (Loogle/LeanSearch) · server.py (FastMCP entry)
  agents/       orchestrator.py (the loop) · planner/formalizer/repair/verifier · prompts.py
  skills/       tactic-pattern Agent Skills (progressive disclosure)
  eval/         demo_bank.py (tiered) · run_eval.py (baseline vs full)
lean/           pinned toolchain + Mathlib dependency + sanity theorems
scripts/        smoke_test.py (dependency-free)
```

## Security

LeanScribe executes code an LLM wrote — the canonical agentic risk — so the MCP server is
an explicit **trust boundary** and Lean runs sandboxed: no network from the proof under
test, read-only Mathlib, ephemeral scratch, non-root, and CPU/memory/wall-clock caps (see
[`sandbox.py`](leanscribe/mcp_server/sandbox.py)). Premise search is a *separate*,
allow-listed call made by the host, never by the kernel process. No secrets in the repo;
`.env` is git-ignored.

## Scope (honest boundaries)

A formalization assistant for **elementary number theory and basic algebra** (divisibility,
congruences, gcd/coprimality, small inequalities) — *not* a general or research-level
prover. The demo bank ([`eval/demo_bank.py`](leanscribe/eval/demo_bank.py)) is tiered:
Tier A live-demo-safe, Tier B for the success-rate stat, Tier C honest near-misses.

**Putnam-style breadth** ([`eval/putnam_bank.py`](leanscribe/eval/putnam_bank.py), run with
`LEANSCRIBE_EVAL_BANK=putnam`): no system fully *proves* most Putnam problems, and LeanScribe
is no exception. What it does do — honestly — is **formalize the statement** faithfully (the
anti-drift verifier guards fidelity), **prove the tractable subset** (`nlinarith`/`positivity`/
library lemmas), and on the hard ones hand back a **faithful statement + a localized `sorry`**
rather than a confident wrong proof. The production target is the public **PutnamBench**
dataset — same `DemoClaim` shape, drop-in.

## Status

The mock-mode core (oracle contract, repair loop, best-of-N, decomposition, verifier,
skills, eval, **recursive hole-filling**) is implemented and smoke-tested (**48/48**). The real
warm-REPL backend and the ADK Gemini agents are **proven end-to-end** on the actual kernel: a full
real-backend run of the Putnam-style bank (`gemini-3.5-flash` + Loogle) landed **7/9 kernel-verified,
0 statement drift**, the two misses returning a faithful statement + a localized `sorry`. Those two
misses are exactly what **recursive hole-filling** now targets: when no single tactic closes a
`have … := by sorry`, the loop generates a multi-step sub-proof and recurses into the sub-holes it
opens. Deploy artifacts (containerized Lean MCP trust boundary, thin frontend, Agent Engine deploy)
live in [deploy/](deploy/). Bring it up yourself by installing the extras and building `./lean`
(sequence in [lean_autoformalization_agent.md §13](lean_autoformalization_agent.md)); working status
is tracked in [STATUS.md](STATUS.md).
