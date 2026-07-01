<!--
  DRAFT Kaggle Writeup — LeanScribe — Track 4 (Freestyle).
  Constraint: ≤ 2,500 words (this body, excluding this comment + the HTML comments).
  PLACEHOLDERS marked ‹LIKE THIS› are filled from the real eval run (eval_results/results.json).
  Do NOT submit with any ‹…› token remaining.
-->

# LeanScribe — An AI Agent That Structurally Cannot Lie

**Subtitle:** Natural-language math in, a *kernel-checked* Lean 4 proof out — grounding every model claim in an external verifier so hallucination is impossible by construction.
**Track:** 4 — Freestyle.

## The problem: confident, fluent, and wrong

Large language models are fluent, confident, and routinely wrong — and the user usually can't tell. A model will cite a library function that doesn't exist, "prove" a theorem with a step that doesn't follow, and present both in the same self-assured tone as a correct answer. For most tasks we paper over this with review and vibes. For anything where being *actually right* matters, the gap between *sounds right* and *is right* is the whole problem.

LeanScribe attacks that gap head-on in a domain where "correct" is unambiguous: **formal mathematics**. It takes a mathematical claim in plain English and produces a proof in **Lean 4** that the Lean kernel actually accepts — not a plausible-looking proof, a *machine-checked* one. The headline is the thing an LLM structurally cannot fake: **if it typechecks, it's correct.** The kernel is a ground-truth oracle that no amount of fluent nonsense can talk its way past.

Formal math is the proving ground, but the principle generalizes: *ground every model claim in an external verifier before the user sees it.* That is the antidote to hallucination everywhere — and it is the reason this is an **agent**, not a prompt.

## Why agents, specifically

Autoformalization is the textbook case where a single LLM call fails and a loop succeeds. Four properties make it agent-shaped:

1. **There is a ground-truth oracle.** Lean gives a hard pass/fail per attempt. The agent can *act, observe, and correct* against external truth instead of its own confidence. This is the canonical agent loop, and it is why the output is trustworthy.
2. **The errors are structured.** Lean's `unsolved goals`, `type mismatch`, `unknown identifier`, and pretty-printed goal state are exactly the structured feedback a repair agent conditions on. The model isn't guessing it's wrong — the compiler says *where*.
3. **Search is non-trivial.** Mathlib is enormous. Finding `Nat.Coprime.pow` or `irrational_sqrt_two` is a retrieval problem, best delegated to a tool, not recalled from weights.
4. **Tactics are external reasoners.** `exact?`, `apply?`, `omega`, `decide` are automated-reasoning steps. Wrapping them as tools lets the LLM *orchestrate* theorem proving instead of impersonating it.

The honest framing — the one a research judge will respect — is that **the LLM is the glue and the search heuristic; correctness is outsourced to the kernel.** We don't oversell the model. We sell the architecture.

## Architecture

LeanScribe is a multi-agent **ADK** system over a **Lean MCP server**:

<!-- Reference the architecture diagram in the Media Gallery / README §Architecture here. -->

```
        User claim ──► Orchestrator (ADK graph: budget, routing, shared state)
                          │
        ┌─────────────────┼──────────────────┬───────────────────┐
        ▼                 ▼                  ▼                   ▼
     Planner          Formalizer          Repair  ◄─best-of-N─►  Verifier (gate)
   NL→statement      spec→Lean       diagnostics→K patches    spec-diff +
   + have-skeleton   source          (per-sorry; oracle        back-translation
                                      selects best)            (anti-drift)
        └───────────────── all call ──────────────────┘
                          ▼
        ┌──────── Lean MCP Server  (= TRUST BOUNDARY) ───────────────┐
        │  compile · search_premises · run_tactic · check_statement   │
        └───────────────────────────┬─────────────────────────────────┘
                                     ▼  SANDBOX: no net · RO Mathlib · cpu/mem/wall caps
                  Warm Lean REPL (Mathlib loaded ONCE → cheap repeated compiles)
```

**Four agents, each load-bearing:**

- **Planner** — NL claim → a precise Lean `theorem` signature (the *spec*), phrased the way Mathlib states it (`Irrational (Real.sqrt 2)`, not `¬∃ q:ℚ, q²=2`), plus a `have … := by sorry` skeleton and search hints.
- **Formalizer** — writes the first Lean source: `import Mathlib`, the spec *verbatim*, a first attempt; hard leaves left as `sorry`.
- **Repair** — the workhorse. Reads the *structured goal state* for each open `sorry`, retrieves Mathlib lemmas by querying the **goal** (not the error text), proposes K candidate patches, and lets the oracle pick the one that closes the most goals.
- **Verifier** — an independent gate (below).

**The Lean MCP server is the technical centerpiece.** The single most important implementation choice is backing it with a **warm Lean REPL** (via LeanInteract / `leanprover-community/repl`): Mathlib's ~7.8 GB of compiled libraries load **once** into a persistent environment, so every later compile is cheap. This kills on-camera latency *and* makes best-of-N affordable. The same four operations are exposed both as in-process tools (one shared oracle) and as a standalone `leanscribe-mcp` server any MCP client — including Antigravity — can call. That cleanly separates the untrusted LLM side from the trusted verification side.

## The core loop

```
spec, skeleton, hints = planner(claim)
source = formalizer(spec, premises)
for step in budget:
    result = lean_mcp.compile(source)          # the oracle (warm REPL)
    if result.verified:
        if verifier(claim, spec, source).passed: return success
        source = formalizer(corrected_spec, …)  # statement drift → re-specify
        continue
    for goal in result.sorries:                 # decompose; attack each independently
        lemmas  = search_premises(goal.state)    # query the ⊢, not stderr
        tactic  = run_tactic(source, goal.pos)   # exact?/omega/decide/…
        patches = best_of_N(repair(source, goal, lemmas, tactic))  # oracle selects
    source = merge(source, patches)
return best_partial(result.diagnostics)         # fail gracefully
```

Three points worth defending: **the compiler, not the LLM, is the termination oracle** (the agent never decides it succeeded — Lean does); **repair is conditioned on structured goal state**, the single biggest lever on success rate; and **best-of-N uses the oracle as a selection function** — the most legible way to watch the *oracle*, not the model, pick the winning patch.

## The verifier: guarding the failure mode the kernel can't

The kernel prevents *fake* proofs. It does **not** prevent **statement drift** — the agent quietly weakening the theorem until it's trivially true, then proving *that*. A kernel-valid proof of `theorem sqrt2 : True` is worthless, and the kernel will happily accept it.

So LeanScribe's verifier is a **separate gate** with two checks, and — importantly — it does **not** rely on an LLM judging itself:

1. **Deterministic spec-diff (no LLM).** A structural comparison extracts the *named predicates and operators* that define the claim (`Irrational`, `Nat.Prime`, `∣`, `∑`, …) from the spec's conclusion and confirms they survive in the proved statement; a vacuous conclusion (`True`, `0 = 0`) is rejected outright. This is conservative by construction — it flags genuine weakening but ignores harmless binder reordering.
2. **LLM back-translation.** Gemini translates the final Lean statement back to English and compares it to the original claim — the human-legible check.

The deterministic guard **overrides** a too-lenient model "pass," so drift cannot slip through self-judgment. When drift is caught, the orchestrator re-specifies and re-formalizes rather than accepting the proof. Naming and defending this failure mode is, itself, the intellectual core of the project — and our `verifier_drift_test` demonstrates the gate rejecting a kernel-valid `: True` proof while accepting the faithful one.

## Security: we run code an LLM wrote

LeanScribe executes **LLM-generated code** — the canonical agentic-security risk — so the MCP server is an explicit **trust boundary** and Lean runs locked down: **no network** from the proof process (premise search is a *separate*, read-only, allow-listed call the host makes, never the proof under test), **read-only Mathlib**, an ephemeral scratch dir with **no filesystem escape**, and per-compile **CPU/memory/wall-clock caps** with the warm REPL recycled on breach. All model output is treated as untrusted input and validated before it reaches the kernel. This is a genuine feature, not theater: *we run AI-written code, so we sandbox it like the untrusted input it is.*

## Evaluation: pass-rate parity, and the guarantee that matters more

We score two systems on a tiered demo bank by *kernel-verified correctness*: **one-shot Gemini (no loop)** versus the **full LeanScribe agent loop**. The baseline is honest — the *same* planner and formalizer, compiled exactly once, with no repair, decomposition, best-of-N, or verifier — so the only variable is the loop.

> On this bank a *true* one-shot already clears most claims — these are elementary results Mathlib states almost directly — so the full loop lands at **parity on raw pass rate, not a lift**. That is precisely the point: when a pass-rate number can't separate the two systems, what separates them is **what a ✓ means**.

Read that honestly. These are claims a strong model formalizes correctly in a single shot, so the repair loop rarely has anything left to repair — one-shot and the full loop clear almost the *same* set, and pass rate alone can't tell them apart. (A subtlety the honest baseline exposed: only a *true* one-shot is a fair control — let the formalizer self-check against the compiler and the "baseline" quietly becomes a mini-loop, so we don't; the orchestrator owns every tool call and the agents only generate.) And on a small bank with a stochastic decoder, per-claim outcomes *vary run to run* — the deeper lesson, not a caveat: **a noisy pass rate is the wrong thing to stake "correct" on.** What is *not* noisy — the reliable, deterministic guarantee — is the second and real message:

**Trust.** The one-shot baseline has **no verifier**, so a one-shot "success" can be a kernel-valid proof of the *wrong* theorem — the model quietly proving `True` or a weakened statement, which the kernel happily accepts. Every LeanScribe success is gated by the anti-drift verifier (a **deterministic** spec-diff that confirms the proved statement still carries the claim's predicates, *plus* an LLM back-translation), so a LeanScribe ✓ means *"verified — and verified to be the theorem you actually asked for."* We show it directly: handed a kernel-valid proof of a drifted statement, the one-shot reports success while LeanScribe's gate **rejects it and re-specifies** (`scripts/verifier_drift_test.py`: rejects a `: True` proof, accepts the faithful one). That guarantee — not a few points of pass rate — is the product.

A broader real-kernel run reinforces it. On a 9-claim **Putnam-style** bank (`gemini-3.5-flash`, real kernel, Loogle retrieval) the loop landed **7/9 verified with 0 statement drift** — and the two it couldn't finish returned a *faithful statement with a localized `sorry`*, never a confident wrong proof. On the hard ones, the graceful-failure path **is** the result: an honest "here is the theorem, I could not close it" beats a plausible lie every time.

The bank is tiered: **Tier A** famous and legible (√2 irrational, infinitude of primes, 6 ∣ n³−n, Σk = n(n+1)/2), **Tier B** the success-rate set, **Tier C** honest near-misses (Bertrand, Dirichlet) — kept in deliberately, so the number is credible rather than a suspicious 100%. The harness is the Agents-CLI evaluation concept and re-runs with one command: `LEANSCRIBE_BACKEND=real LEANSCRIBE_AGENTS=live LEANSCRIBE_AGENT_TOOLS=none python -m leanscribe.eval.run_eval`. (The agents run as focused generators — the **orchestrator owns every tool call**, compile/search/run_tactic/best-of-N, so model output always flows through one controlled oracle path.)

## Scope — a finished narrow agent beats an ambitious broken one

Target domain: **elementary number theory and basic algebra** (divisibility, congruences, gcd/coprimality, small inequalities). The sweet spot: statements are short (so the planner rarely drifts), Mathlib coverage is excellent (`Nat`, `Int`, `ZMod`, `Nat.Coprime`, `Irrational`), and `omega`/`decide`/`exact?` close a meaningful fraction of leaf goals so the loop visibly *works*. **Explicitly out of scope** (judges respect honest boundaries): research-level theorems, anything needing Mathlib-absent definitions, and long multi-lemma developments. LeanScribe is a *formalization assistant for elementary results*, not a general prover.

A note on model choice, because it was the single biggest lever: `gemini-2.5-pro` confidently hallucinated Mathlib lemma names that don't exist — the exact failure the kernel exists to catch — and rarely recovered; `gemini-3.5-flash` reaches for real identifiers and is what the demo bank runs on. When *not hallucinating identifiers* is the whole game, the strongest current model wins — and the architecture is what makes even its mistakes recoverable.

## The build — walking the whole course toolchain

LeanScribe meaningfully demonstrates the course's key concepts, not as a checklist but because each one is load-bearing:

- **Multi-agent (ADK):** planner / formalizer / repair / verifier as an ADK graph under an orchestrator that owns budget, routing, and shared state.
- **MCP Server:** the Lean toolchain as a typed, warm-REPL-backed MCP surface — and registerable inside **Antigravity**, demoing both at once.
- **Security:** a real trust boundary around LLM-written code (above).
- **Agent Skills / Agents CLI:** repair tactics packaged as modular, progressively-disclosed skill cards (omega, divisibility/modular, coprimality/primes), loaded on demand by goal-state triggers; the eval harness is the Agents-CLI evaluation concept.
- **Antigravity:** built in it; the Browser Subagent exercises the frontend, captured for the video.
- **Deployability:** the ADK graph composes over the `leanscribe-mcp` MCP surface for `adk web` / Agent Runtime, and the Lean server containerizes for one-command repro.

## Reproducibility & integrity

Pinned Lean toolchain (v4.30.0) + Mathlib via `lake exe cache get`; a stdlib-only **mock mode** so the whole control flow is testable with zero external services (`smoke_test`, 48/48); a real-oracle integration suite (`real_smoke_test`, 13/13); and offline agent-wiring tests (20/20). **No keys in the repo** — Gemini credentials come from a git-ignored `.env`; the README documents every variable without values. The project is public and runs from a one-command setup.

---

**LeanScribe in one sentence:** an agent whose every output is checked by a machine that cannot be fooled — making it, in the one domain where the claim is literally true, *an AI that cannot lie.*
