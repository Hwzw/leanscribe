# LeanScribe — Status Report

*As of 2026-07-01 · Kaggle Track 4 (Freestyle) capstone · due Jul 6, 2026*

> Working status / handoff doc. For the design rationale see
> [lean_autoformalization_agent.md](lean_autoformalization_agent.md); for the product
> overview see [README.md](README.md).

## 1. Executive summary

LeanScribe is a Lean 4 autoformalization agent: natural-language claim in → kernel-checked
Lean proof out. **Phases 1–2 are complete and proven live; Phase 3 has landed** on the
`phase-3` git branch (not yet merged to `main`).

- **Phase 1 — Real oracle (done).** The Lean kernel is a live oracle behind the MCP
  `compile`/`run_tactic` tools; Mathlib loads **once** into a warm `LeanServer` REPL, so
  repeated compiles are cheap (~tens of ms after a ~200s warm).
- **Phase 2 — Real agents + ADK (proven end-to-end against live Gemini).** `LeanScribe.run()`
  drives the four agents through an ADK `InMemoryRunner`; the real kernel verifies the output.
  Multiple live real-backend runs this session produced genuinely non-vacuous, kernel-verified
  proofs on `gemini-3.5-flash`. (The model matters: `gemini-2.5-pro` hallucinated Mathlib lemma
  names; `gemini-3.5-flash` is the default and reaches for real identifiers.)
- **Phase 3 — landed (branch `phase-3`).** Efficiency defaults, a Putnam-style breadth bank, a
  Streamlit live-trace UI, six accuracy levers, Loogle retrieval, and — most recently — the
  **loop-convergence fixes** that let the loop actually iterate on multi-line / multi-declaration
  proofs instead of thrashing.

**Latest real eval — full Putnam-style bank, real kernel + live `gemini-3.5-flash` + Loogle
(2026-07-01): 7/9 verified · 0 drift · 2 exhausted.** The two misses returned a **faithful
statement + a localized `sorry`** (the graceful path) — both lost to a formalizer *call timeout*,
not bad math. Honest framing: this bank is Putnam-**style** (short results that map to one library
lemma or a stock tactic), not hard novel Putnam — on these the model largely *cites* Mathlib rather
than constructing deep proofs. Zero statement drift across all 9 is the integrity headline.

**Reliable signals:**

- Mock smoke test: **38/38** ([scripts/smoke_test.py](scripts/smoke_test.py), stdlib only) — now
  covers the loop-convergence fixes (multi-line drift, tactic-parse, main-theorem selection).
- Agent-wiring offline test: **green** ([scripts/agents_offline_test.py](scripts/agents_offline_test.py))
  — live parsers, team dispatch, in-process tool binding, graceful fallback.
- Real backend: exercised **extensively live** this session (full Putnam bank + demo Tier-A, all on
  the actual kernel); [scripts/real_smoke_test.py](scripts/real_smoke_test.py) remains the targeted
  REPL integration suite.

---

## 2. What's been done

### Phase 3 — efficiency, breadth, UI, accuracy, convergence (most recent, branch `phase-3`)

- **Loop-convergence fixes (newest — commits `02ece52`, `0031aa5`).** Three harness bugs made the
  loop *thrash* — re-formalizing forever instead of accepting a faithful proof — on any multi-line or
  multi-declaration statement (i.e. every real Putnam-shaped proof):
  - *Multi-line statement drift:* the anti-drift extractor stopped at the first newline, so a theorem
    whose conclusion wraps to line 2 was read with an **empty conclusion** and every predicate
    reported "dropped." `_statement_line` now spans to the top-level `:=` (paren-aware).
  - *Tactic-parse scaffolding:* a full-file repair reply had `import Mathlib` mined as a "tactic"
    (and rubber-stamped by the mock); `_parse_tactic_list` now filters Lean scaffolding.
  - *Main-theorem selection:* when helper lemmas precede the goal, the drift check read the *first
    helper*, not the main theorem; `_main_statement` selects by the spec's declaration **name**
    (robust even against a drifted-but-same-named theorem).
  - **Confirmed live:** `six_div_n3_minus_n` went from **3 wasted iterations / 290s** to
    **iteration 0 / 62s**, with helper lemmas present — the exact structure that used to thrash.
- **Efficiency (`694f01a`).** `LEANSCRIBE_AGENT_TOOLS=none` is now the default (the orchestrator owns
  every oracle call — one Gemini round-trip per step, fastest + most legible); an LRU **compile cache**
  makes best-of-N / re-formalize revisits free hits.
- **Putnam-style breadth (`694f01a`).** 9-claim [putnam_bank.py](leanscribe/eval/putnam_bank.py)
  (tiers A/B/C, hand-verified statements), per-tier budgets, and Putnam-oriented prompts/tactics
  (`nlinarith`/`positivity`/`gcongr`/`field_simp`/induction).
- **Streamlit live-trace UI (`922d5d1`).** File/text claim input; step-by-step internals streamed
  from the orchestrator's `on_event` hook; mock (instant) or real (kernel-checked) backend.
- **Six accuracy levers (`782cd2b`).** Goal-state captured on *errors* (goal-conditioned repair),
  theorem-name de-collision, skill cards wired into the repair prompt, `aesop`, deterministic
  hypothesis-drift check, premise docstrings + query cache.
- **Retrieval (`9a9a223`).** Switched premise search to **Loogle** (the leansearch API 404s on every
  path); added a coercions/casts skill card.

### Phase 1 — Real oracle

- `RealLeanBackend` online in [lean_backend.py](leanscribe/mcp_server/lean_backend.py): warm Mathlib
  `LeanServer` (persistent REPL, addressable proof states for `run_tactic`), import-routing that
  preserves line numbers, `run_tactic` probing `omega→decide→norm_num→ring→linarith→simp→exact?→
  apply?→aesop` via `ProofStep`, self-healing on a dead REPL, and a warm-up that **raises** rather
  than silently downgrading to mock. Lean project built; `.lake` ~7.8 GB.

### Pre-existing core

- MCP trust boundary ([server.py](leanscribe/mcp_server/server.py), 4 FastMCP tools); structured
  diagnostics (`CompileResult.verified` = ok ∧ no sorries ∧ no errors); sandbox (rlimits + SIGALRM +
  container hardening); the offline §5 orchestrator loop; Agent Skills (progressive-disclosure tactic
  cards, now 4 incl. coercions); eval harness + tiered demo bank.

---

## 3. State of the codebase (component by component)

| Component | Status | Notes |
|---|---|---|
| `mcp_server/` (compile, diagnostics, premise_search, sandbox, server) | ✅ **Real, verified** | Warm-REPL backend live; Loogle retrieval |
| Lean project (`lean/` + Mathlib) | ✅ **Built** | Sanity theorems compile; `.lake` ~7.8 GB; build logs show Lean 4.31.0 |
| `orchestrator.LeanScribe.run()` (the loop) | ✅ **Real, tested + proven live** | Load-bearing control flow; runs mock and real |
| **4 ADK agents** (planner/formalizer/repair/verifier) | ✅ **Proven live** | Drive Gemini via `InMemoryRunner`; verified end-to-end on the real kernel this session |
| Anti-drift verifier | ✅ **Real, hardened** | Deterministic spec-diff + LLM back-translation; now handles multi-line / multi-declaration statements (0 drift across the 9-claim Putnam run) |
| `skills/` + 4 tactic cards | ✅ **Real** | Trigger-matched; wired into the repair prompt |
| `eval/` harness + demo & Putnam banks | ✅ **Real numbers** | Real-kernel Putnam run: 7/9 verified, 0 drift |
| Streamlit live-trace UI (`ui/`) | ✅ **Real** | `on_event` stream; mock or real backend |
| Test suites | ✅ **Pass** | mock smoke 38/38; offline agent-wiring green; real REPL suite |
| ADK graph (`build_root_agent`) | ✅ **Constructs** | Sequential+Loop over `MCPToolset`; not yet run via `adk web`/Runtime |

**Environment quirks:** the venv is **uv-managed** (no `pip`; use `uv pip install`). The repo **is
now under git** on branch `phase-3`. 16 GB RAM → run **one** warm REPL at a time (two Mathlib envs
would thrash). Keys live in a git-ignored `.env`; `.gitignore` excludes `.lake`/`.venv`/`.env`.

---

## 4. What's left

1. **Recursive hole-filling** — the one substantive loop gap the Putnam run exposed: best-of-N
   splices a *single* atomic tactic per `sorry`, so a `have … := by sorry` that needs a multi-step
   sub-proof can't close (this is what left `sum_cubes` and `irrational_√2+√3` at statement + sorry).
   Recurse the plan→formalize→repair loop on each unfilled sub-goal.
2. **Formalizer-timeout tuning** — both exhausted claims died on the 120s `agent_call_timeout_s` on a
   large prompt, not on math; raise/adapt the cap for big inputs (e.g. injected structured proofs).
3. **Merge `phase-3` → `main`** — several Phase-3 commits are stacked, unmerged.
4. **Deploy/package** — ADK graph on Agent Runtime, containerize the Lean MCP server, thin frontend
   (Antigravity Browser Subagent footage).
5. **Submission artifacts** — ≤2,500-word writeup ([WRITEUP.md](WRITEUP.md)), 5-min video, cover
   image, public repo.

---

## 5. Top risks / flags

- **Putnam bank is Putnam-*style*, not hard-novel** — the docs must keep this honest; these verify
  because they map to a library lemma, not because the system proves hard mathematics.
- **Formalizer call timeout on large prompts** — the current 120s cap is the bottleneck on the two
  Putnam misses; it also gates the "give it a full structured proof" path.
- **Recursive hole-filling gap** — until it's built, any proof requiring a genuine multi-step sub-lemma
  will land at statement + `sorry` rather than closing.
- **First REPL warm is ~200s** and holds ~7.8 GB resident — pre-warm before any on-camera demo, and
  keep one warm process alive (a persistent-runner pattern) rather than re-warming per problem.

---

## 6. Next up

**Highest-value engineering:** recursive hole-filling (structure-first — decompose each `have`-hole
into its own plan→formalize→repair sub-run), which directly targets the hard-problem misses.

**Then:** raise the formalizer timeout for large prompts, regenerate the demo-bank baseline-vs-full
chart on the real backend for the writeup, merge `phase-3` → `main`, and packaging/deploy
(`adk web` / Agent Runtime + containerized MCP).
