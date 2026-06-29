# LeanScribe — A Lean 4 Autoformalization Agent

*Capstone design & implementation plan · **Track 4 (Freestyle)**, framed as **verifiable / hallucination-proof AI***

> This is the master design doc. The Kaggle Writeup is a ≤2,500-word compression of it (see §12 for the rubric mapping).

---

## 1. The pitch in one paragraph

Large language models are fluent and confident and *routinely wrong*, and the user usually can't tell. **LeanScribe is an AI agent that structurally cannot lie to you**: it takes a mathematical claim in natural language and produces a **machine-checked Lean 4 proof** — not a plausible-looking proof, a proof the Lean kernel actually accepts. A planner decomposes the claim; a formalizer drafts Lean source; a Lean toolchain wrapped as an **MCP server** compiles it, retrieves Mathlib lemmas, and runs tactics; a repair agent reads the compiler's *real* structured error output and iterates until the goal closes or a budget is exhausted. The headline is the thing LLMs structurally cannot fake: **if it typechecks, it's correct.** Formal mathematics is simply the proving ground where "correct" is unambiguous — but the principle (ground every model claim in an external verifier before the user sees it) is the antidote to hallucination everywhere. That single property is the whole value proposition and the reason *agents* — not a one-shot prompt — are the right tool.

This walks the **entire course toolchain**, not the minimum three concepts: **multi-agent ADK** system, a **Lean MCP server**, **Agent Skills** (tactic patterns via progressive disclosure) packaged and evaluated with the **Agents CLI**, a real **security** boundary (we execute untrusted model-written code), **deployability** to Agent Runtime, all built and demoed in **Antigravity**. See the scorecard in §3.

---

## 2. Why agents, specifically

Autoformalization is the textbook case where a single LLM call fails and a loop succeeds. State these out loud in the video and writeup — they justify the architecture:

1. **There is a ground-truth oracle.** Unlike prose, Lean gives a hard pass/fail signal per attempt. The agent can *act, observe, and correct* against external truth rather than its own confidence. This is the canonical agent loop and the reason the output is trustworthy.
2. **The error messages are dense and structured.** Lean's `unsolved goals`, `type mismatch`, and `unknown identifier`, plus the pretty-printed goal state, are exactly the structured feedback a repair agent conditions on. The model isn't guessing it's wrong; the compiler says where.
3. **Search is non-trivial.** Mathlib is enormous; finding `Nat.Coprime.pow` or `ZMod.natCast_self` is a retrieval problem best delegated to a tool, not recalled from weights.
4. **Tactic discovery benefits from delegation.** `exact?`, `apply?`, `omega`, `decide`, `hammer` are external automated-reasoning steps. Wrapping them as tools lets the LLM *orchestrate* theorem proving instead of impersonating it.

Honest framing the DeepMind/Google judges will respect: the LLM is the **glue and the search heuristic**; correctness is **outsourced to the kernel**. Don't oversell the model; sell the architecture.

---

## 3. Concept scorecard — claim 5–6, all load-bearing

The six scored concepts are the literal arc of the course's codelabs (Antigravity → ADK 2.0 → MCP → Agent Skills / Agents CLI → Security+TDD → Agent Runtime). A winning capstone walks that whole pipeline. Every row below is natural here, not bolted on; ordered by ROI so the bottom rows are the first to cut under time pressure.

| Concept | Status | How LeanScribe earns it (load-bearing) |
| --- | --- | --- |
| **Multi-agent (ADK)** | core | Planner / formalizer / repair / verifier as an ADK 2.0 graph under an orchestrator that owns budget + state. |
| **MCP Server** | core | Lean toolchain (warm-REPL-backed) exposed as a typed MCP tool surface — **and registered inside Antigravity**, demoing both concepts at once. |
| **Antigravity** | core (video) | Built in it; show the **Browser Subagent** auto-testing the frontend, plus reviewable artifacts. |
| **Security** | **promoted to core** | We execute **LLM-generated code** — the canonical agent risk. Lean runs sandboxed (no network, read-only Mathlib, CPU/mem/wall caps, no fs escape); the MCP server is the trust boundary. Maps to the course's "secure agent lifecycle + TDD." |
| **Agent Skills / Agents CLI** | add | Repair tactics packaged as **modular skills (progressive disclosure)**, loaded on demand; `agents-cli` scaffolds, lints, **evaluates** (the baseline harness), and deploys. |
| **Deployability** | stretch | ADK agent → **Agent Runtime on GCP** + a vibe-coded frontend; Lean MCP server containerized for one-command repro. |

Box-ticking is penalized; *meaningful* use is rewarded. The non-negotiable core stays excellent first (50 of 100 pts is Technical Implementation); the adds are high-ROI **because the course taught them and they fit**, not because they pad a checklist.

---

## 4. System architecture

```
        User claim ──► Orchestrator (ADK graph: budget, routing, shared state)
                          │
        ┌─────────────────┼──────────────────┬───────────────────┐
        ▼                 ▼                  ▼                   ▼
     Planner          Formalizer          Repair  ◄─best-of-N─►  Verifier (gate)
   NL→statement     spec→Lean source    diagnostics→K patches   spec-diff +
   spec + proof     (imports + first    (per-sorry, parallel;   back-translation
   skeleton with    attempt)            oracle selects best)    (anti-drift)
   have…:=sorry
        └────────────────── all call ──────────────────┘
                          ▼
        ┌──────── Lean MCP Server   (= TRUST BOUNDARY) ──────────────┐
        │  compile(src)        → structured {ok, diagnostics, sorries}│   registered as an
        │  search_premises(q)  → ranked Mathlib lemmas (Loogle/LeanS.)│   MCP server inside
        │  run_tactic(src,pos) → exact?/apply?/omega/decide/hammer    │   Antigravity too
        │  check_statement(src)→ {wellformed, has_sorry, signatures}  │
        │  [Agent Skills: tactic-pattern cards, progressive disclosure]│
        └───────────────────────────┬─────────────────────────────────┘
                                     ▼  SANDBOX: no net · RO Mathlib · cpu/mem/wall caps · no fs escape
                  Warm Lean REPL session (LeanInteract / leanprover-community/repl)
                  imports + Mathlib loaded ONCE → fast repeated compiles
```

### Agents (ADK)

| Agent | Job | Reads | Emits |
| --- | --- | --- | --- |
| **Orchestrator** | Root. Owns the run budget (max repair iters, wall-clock, token cap), routes between sub-agents, decides terminate vs. continue. | User claim, shared state | Final proof or graceful best-partial failure |
| **Planner** | NL claim → precise *statement spec* (`theorem … : …`) + an informal sketch **+ a structured skeleton of `have … := by sorry` subgoals** + likely Mathlib areas. | NL claim | Spec + sketch + skeleton + search hints |
| **Formalizer** | Writes candidate Lean source: imports, statement, first attempt guided by the skeleton. | Spec, sketch, premise hits | Lean source string |
| **Repair** | The workhorse. Parses diagnostics, localizes the failing goal/sorry, calls `search_premises` / `run_tactic`, generates **K candidate patches** and lets the oracle pick the one that closes the most goals. | Diagnostics, goal state, current source | Patched source |
| **Verifier (gate)** | Independent final check: recompile from clean env, confirm zero `sorry`/`admit`, confirm the *statement* still matches the claim (spec-diff **+ back-translation**). | Final source | Pass/fail + provenance |

The **Verifier as a separate gate** guards the real failure mode. The kernel prevents fake proofs; it does *not* prevent **statement drift** — the agent quietly weakening the theorem until it's trivially true. The verifier re-derives the spec from the original claim, diffs it against what was proved, **and translates the final Lean statement back to English** to compare against the user's claim. Naming and defending this is itself a scoring asset.

### The Lean MCP server (technical centerpiece)

A small, well-typed tool surface over the Lean toolchain. The single most important implementation choice: **back it with a warm Lean REPL session, not cold `lake env lean` invocations.** [`leanprover-community/repl`](https://github.com/leanprover-community/repl) speaks JSON on stdin/stdout and returns `env`, `messages`, `sorries`, `proofState`, `goals`, `proofStatus`; [LeanInteract](https://github.com/augustepoiroux/LeanInteract) is the Python bridge. Imports + Mathlib load **once** into a persistent env, so every later compile is cheap. This directly kills the #1 risk (on-camera latency) **and** makes best-of-N affordable.

- **`compile(source) → {ok, diagnostics:[{severity,line,col,message,goal_state?}], sorries:[{pos,proof_state}]}`** — the oracle. Structured, not raw stderr.
- **`search_premises(query, kind) → [{name, signature, doc, score}]`** — wraps **Loogle / LeanSearch** (public APIs) or LeanDojo's premise selector. *Query with the actual goal state, not the error text.* "Clever integration of existing toolsets" is in the 50-pt rubric — don't hand-roll an index.
- **`run_tactic(source, goal_pos) → {success, tactic_suggestion}`** — `exact?` / `apply?` / `omega` / `decide` / `norm_num` / `simp`, with `hammer` best-effort. Returns a concrete tactic to splice in.
- **`check_statement(source) → {wellformed, has_sorry, theorem_signatures}`** — cheap static gate for the verifier.

Designing this as MCP (not ad-hoc calls) makes the Lean toolchain a **reusable, model-agnostic capability** any MCP client can call, and cleanly separates the untrusted LLM side from the trusted verification side. Say that out loud.

---

## 5. The core loop (pseudocode)

```python
def autoformalize(claim: str, budget: Budget) -> Result:
    spec, sketch, skeleton, hints = planner.run(claim)     # NL → statement + have-skeleton
    source = formalizer.run(spec, sketch, skeleton, hints) # first Lean attempt

    for step in range(budget.max_iters):
        result = lean_mcp.compile(source)                  # the oracle (warm REPL)
        if result.ok and not result.sorries:
            v = verifier.run(claim, spec, source)          # guard against statement drift
            if v.passed:
                return Result.success(source, provenance=v)
            source = formalizer.run(v.corrected_spec, sketch, skeleton, hints)
            continue

        # Decompose: attack each open sorry/goal independently, in parallel.
        targets = result.sorries or result.first_open_goals()
        patches = []
        for t in targets:
            lemmas = lean_mcp.search_premises(query_from_goal_state(t))   # query the ⊢, not stderr
            tactic = lean_mcp.run_tactic(source, t.pos)
            # best-of-N: K candidate patches, oracle picks the one that closes most goals
            cands  = [repair.run(source, t, lemmas, tactic) for _ in range(budget.K)]
            patches.append(select_best(cands, lean_mcp.compile))
        source = merge(source, patches)

        budget.charge(step)
        if budget.exhausted():
            break

    return Result.partial(source, best_diagnostics=result.diagnostics)   # fail gracefully
```

Three points worth defending:

- **The compiler, not the LLM, is the loop's termination oracle.** The agent never decides it succeeded; Lean does.
- **Repair is conditioned on structured goal state**, not free-text logs — the single biggest lever on success rate.
- **Best-of-N uses the oracle as a selection function.** This is the most legible "agents beat one-shot" demonstration you can film.

---

## 6. Security & sandboxing (promoted, not optional)

LeanScribe runs code an LLM wrote. That is the canonical agentic-security risk, so the MCP server is an explicit **trust boundary** and Lean executes locked down:

- **No network** from the Lean process (premise search is a *separate*, read-only, allow-listed call made by the MCP host — never by the proof under test).
- **Read-only Mathlib**, ephemeral scratch dir, **no filesystem escape**.
- **Resource caps**: per-compile CPU, memory, and wall-clock limits; the warm REPL is recycled on breach.
- **All model output treated as untrusted input**, validated/limited before it reaches the kernel.

This is a *genuine* feature (not security theater), it reinforces the untrusted-LLM / trusted-kernel split, and it's a great 15-second video beat: *"we run AI-written code, so we sandbox it like the untrusted input it is."*

---

## 7. Evaluation — the artifact that makes a niche project undeniable

For a panel that's mostly non-mathematicians, the winning move is a **baseline number**. Run **one-shot Gemini (no loop) vs. full LeanScribe** on the demo bank and a held-out set, scored by *kernel-verified correctness*:

- A bar chart reading **"one-shot: ~14% · LeanScribe: ~68%"** makes the whole thesis quantitative and undeniable.
- **Ablations** (no-repair / no-search / no-decomposition / no-best-of-N) show each component earns its keep.
- **Held-out set:** a curated subset of **miniF2F** (olympiad number theory & algebra — exactly the target domain) so the metric carries credibility with the research judge.
- This harness *is* the **Agents CLI** evaluation concept, and it powers the writeup's centerpiece chart.

Tiered demo bank: **Tier A** rock-solid (live demo: √2 irrational, infinitude of primes, 6 ∣ n³−n, Σk = n(n+1)/2 — famous and legible to non-experts), **Tier B** for the success-rate stat, **Tier C** honest near-misses that show the graceful-failure path.

---

## 8. Scope for a ~10-day build

Be ruthless: a finished narrow agent beats an ambitious broken one. Target domain: **elementary number theory and basic algebra** (divisibility, congruences, gcd/coprimality, small inequalities). The sweet spot because statements are short (planner rarely drifts), Mathlib coverage is excellent (`Nat`, `Int`, `ZMod`, `Nat.Coprime`), and `omega`/`decide`/`exact?` close a meaningful fraction of leaf goals so the loop visibly *works* on camera. It also plays to existing CRT/number-theory fluency for curating the demo bank.

**Explicitly out of scope** (judges respect honest boundaries): research-level theorems, anything needing Mathlib-absent definitions, and long multi-lemma developments. Frame it as a *formalization assistant for elementary results*, not a general prover.

---

## 9. Stack

- **Agent framework:** Google **ADK 2.0** (orchestrator root + four sub-agents). Model: **Gemini** (strongest available; cheap model for leaf steps, strong model for repair) via env var — never hard-code keys.
- **Tool layer:** Python **MCP server** (`mcp` / FastMCP) over a **warm Lean REPL** ([LeanInteract](https://github.com/augustepoiroux/LeanInteract) → [leanprover-community/repl](https://github.com/leanprover-community/repl)).
- **Prover:** Lean 4 + Mathlib, **pinned toolchain**, pre-built cache via `lake exe cache get` so latency is tolerable on camera.
- **Search:** **Loogle / LeanSearch** public APIs (or LeanDojo ReProver) for `search_premises`; `omega`/`decide`/`exact?`/`hammer` for tactics.
- **Lifecycle:** **Agents CLI** to scaffold / lint / **evaluate** / deploy; **Agent Runtime (GCP)** for deployment; thin vibe-coded frontend.
- **Build env:** **Antigravity** (Lean MCP registered there; Browser Subagent tests the frontend), captured for the video.
- **Prior art to cite:** [APOLLO](https://arxiv.org/html/2505.05758v5) (decompose + fix-sorries loop), miniF2F (benchmark), LeanDojo (interaction + premise retrieval).

---

## 10. Track & framing

**Track 4 (Freestyle)** — where technical virtuosity is explicitly rewarded and LeanScribe will be the most impressive thing most judges see. Lead with **trustworthy / grounded AI** (the antidote to hallucination), *not* education — education drops you into the most crowded comparison in a track you aren't entering, and most judges won't feel the math. Make correctness *visceral* in the first 30 seconds: show the kernel **rejecting** a wrong proof, then **accepting** the repaired one. Lead with the oracle, not the math.

---

## 11. Risks and honest mitigations

- **Timeline.** Course ended Jun 19; today Jun 25; due **Jul 6 23:59 PT** → ~10 build days, not 14. Mitigation: front-load a thin end-to-end success by Day 3 (§13); cut from the bottom of §3.
- **Mathlib build/latency on camera.** Warm REPL session + pre-warmed cache + a recorded fallback clip; never compile cold live.
- **Statement drift / "cheating" proofs.** Verifier gate (spec-diff + back-translation); naming the failure mode scores points.
- **Hammer flakiness.** Treat `run_tactic`/`hammer` as best-effort; degrade to `omega`/`decide`/premise-search + manual tactic.
- **Niche-ness undervalued.** The baseline bar chart (§7) and the visceral first 30s make correctness legible to non-mathematicians.
- **No keys in the repo.** Gemini credentials via env vars only; `.env` git-ignored; README documents variables without values.

---

## 12. Mapping to the rubric

| Rubric item | How LeanScribe earns it |
| --- | --- |
| ≥3 key concepts | **5–6 demonstrated** (§3): ADK ✔ · MCP ✔ · Antigravity ✔ · Security ✔ · Agent Skills/Agents CLI ✔ · Deployability ◐ |
| Core Concept & Value (10) | "An AI that can't lie" — kernel-grounded, hallucination-proof; sharp, agent-native, track-relevant |
| Video (10) | Problem → why-agents → architecture diagram → live success + honest near-miss → **baseline chart** → the build in Antigravity |
| Writeup (10) | This doc compressed to ≤2,500 words, statement-drift + baseline number as the intellectual centerpieces |
| Technical Implementation (50) | Real MCP server over a warm REPL, real ADK orchestration, structured-diagnostic best-of-N repair, decomposition, verifier gate, sandbox; well-commented |
| Documentation (20) | `README.md` with the §4 diagram, pinned-toolchain setup, mock-mode quickstart, demo-bank + eval instructions |

---

## 13. Compressed ~10-day sequence (front-load a working slice)

1. **D1–2:** Lean MCP server on the **warm REPL** (LeanInteract), `compile` returning structured goals/sorries. Sandbox skeleton. *(Develop against mock mode so the agents don't block on the Mathlib build.)*
2. **D3:** Planner + formalizer in ADK; **one full success end-to-end** on the easiest claim. ← slice done early.
3. **D4–5:** Repair loop on structured diagnostics + `search_premises`; push demo-bank rate.
4. **D6:** Best-of-N + sorry-decomposition (first to cut if behind).
5. **D7:** Verifier gate (spec-diff + back-translation); freeze the demo bank.
6. **D8:** **Eval harness + baseline chart** (do not skip — the winning artifact); Agents-CLI eval.
7. **D9:** Frontend (Antigravity Browser Subagent makes this nearly free *and* doubles as Antigravity footage) + containerize; deploy if time.
8. **D10:** README + diagram, record the video, write the ≤2,500-word writeup. **Submit Jul 5** (a day early — drafts at the deadline don't count).

**Cut order if behind:** decomposition → best-of-N → live deployment (fall back to Dockerized repo + recorded demo). **Never cut:** warm-REPL MCP, repair loop, verifier, the baseline metric.
