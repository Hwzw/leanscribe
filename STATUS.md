# LeanScribe — Status Report

*As of 2026-06-29 · Kaggle Track 4 (Freestyle) capstone · due Jul 6, 2026*

> Working status / handoff doc. For the design rationale see
> [lean_autoformalization_agent.md](lean_autoformalization_agent.md); for the product
> overview see [README.md](README.md).

## 1. Executive summary

LeanScribe is a Lean 4 autoformalization agent: natural-language claim in → kernel-checked
Lean proof out. The codebase is **~1,591 Python LOC across 21 files**, plus a pinned
Lean/Mathlib project. **Phase 1 ("Real oracle") is complete and verified** — the Lean kernel
is a live oracle behind the MCP `compile`/`run_tactic` tools, replacing the mock.
**Phase 2 ("Real agents + ADK") works end-to-end against live Gemini** — `LeanScribe.run()`
drives the four agents through an ADK `InMemoryRunner` at the former stub call-sites, the agents
reach the Lean toolchain through the same tool surface the MCP server exposes (in-process
`FunctionTool`s on the warm backend, or `MCPToolset`), and the real kernel verifies the output.
On **2026-06-29 all 4 Tier-A claims** (`sqrt2_irrational`, `infinitude_primes`, `gauss_sum`,
`six_div_n3_minus_n`) formalized to **genuinely non-vacuous, kernel-verified proofs — most on
the first compile**, with `gemini-3.5-flash`. (The model matters enormously: `gemini-2.5-pro`
hallucinated Mathlib lemma names and managed only 1/4; `gemini-3.5-flash` got 4/4. Default is
now `gemini-3.5-flash`.)

**Reliable signals:**

- Mock smoke test: **8/8 pass** (`scripts/smoke_test.py`, stdlib only)
- Real integration test: **13/13 pass** against the actual kernel (`scripts/real_smoke_test.py`):
  `omega → verified=True`, `sorry → verified=False` + real goal state, `run_tactic` closes
  via `ProofStep`, MCP tool returns correct `verified`.
- Agent-wiring offline test: **20/20 pass** (`scripts/agents_offline_test.py`): live parsers,
  team dispatch, in-process tool binding, every stub call-site, and graceful fallback.
- Live acceptance: **`scripts/phase2_acceptance.py` PASSES** on `sqrt2_irrational` (real Gemini
  + real kernel → non-vacuous verified proof); a `trace_formalize.py` run shows **4/4 Tier-A**
  verifying on first compile with `gemini-3.5-flash`.

**Robustness fixes landed alongside** (see §2): a silent multi-hour hang (unbounded Gemini
calls) is now triple-bounded; the warm `LeanServer` self-heals a dead REPL; cold-cache Mathlib
warm-up (~9min) no longer trips a too-tight timeout.

---

## 2. What's been done

### Phase 1 — Real oracle (most recent work)

- **Toolchain + Mathlib built.** `lake exe cache get && lake build` on pinned **v4.30.0**;
  the 3 sanity theorems in [lean/LeanScribe.lean](lean/LeanScribe.lean) compile
  (`✔ Built LeanScribe`, 8476 jobs). `lean/.lake` is now ~7.8 GB on disk.
- **`RealLeanBackend` brought fully online** in
  [leanscribe/mcp_server/lean_backend.py](leanscribe/mcp_server/lean_backend.py) (190→321 lines):
  - Warm Mathlib loaded **once** via `lean-interact` **`LeanServer`** (persistent REPL →
    cheap repeated compiles).
  - `compile()` **import-routing**: blanks leading Mathlib imports against the warm env
    (preserving line numbers so REPL sorry positions align), cold-elaborates in a fresh env
    if a non-Mathlib import appears; converts a compile `TimeoutError` into a structured
    error diagnostic.
  - `run_tactic()` **drives tactic-mode proofStates**: probes
    `omega → decide → simp → norm_num → exact? → apply?` via `ProofStep`, returning a concrete
    `tactic_suggestion` (parses `exact?`/`apply?` "Try this:" terms, strips the `[apply]`
    marker).
  - Warm-up **raises** (never silently downgrades to mock) on timeout/`LeanError`.
- **New real-mode integration test**
  [scripts/real_smoke_test.py](scripts/real_smoke_test.py) — forces real+strict, three-state
  exit (pass / env-gap skip / fail), reuses one warm REPL, also exercises the MCP tool wrapper.
- **Two empirical course-corrections** vs. the approved plan:
  - `AutoLeanServer → LeanServer` — session-caching made proof states unaddressable by
    `ProofStep` ("Unknown proof state"), which broke `run_tactic`; isolated via direct REPL
    experiments before changing it.
  - Kept the warm `TimeoutError` guard (raises, never downgrades to mock).

### Pre-existing core (built before Phase 1)

- **MCP trust boundary** ([server.py](leanscribe/mcp_server/server.py)) — 4 FastMCP tools:
  `compile`, `search_premises`, `run_tactic`, `check_statement`.
- **Structured diagnostics** ([diagnostics.py](leanscribe/mcp_server/diagnostics.py)) —
  `CompileResult.verified` = `ok ∧ no sorries ∧ no errors`; the data the repair loop conditions on.
- **Premise search** ([premise_search.py](leanscribe/mcp_server/premise_search.py)) — real
  Loogle/LeanSearch HTTP wrappers + curated mock fallback.
- **Sandbox** ([sandbox.py](leanscribe/mcp_server/sandbox.py)) — POSIX rlimits + SIGALRM
  wall-clock + documented container hardening.
- **Offline orchestrator loop** ([orchestrator.py](leanscribe/agents/orchestrator.py)) — the
  real §5 algorithm (decompose-by-sorry → best-of-N → verifier gate → graceful failure),
  tested in mock mode.
- **Agent Skills** ([skills/](leanscribe/skills/)) — 3 progressive-disclosure tactic cards
  (omega, divisibility/modular, coprimality/primes) selected by goal-state triggers.
- **Eval harness** ([run_eval.py](leanscribe/eval/run_eval.py)) + **11-claim tiered demo
  bank** ([demo_bank.py](leanscribe/eval/demo_bank.py)).

---

## 3. State of the codebase (component by component)

| Component | Status | Notes |
|---|---|---|
| `mcp_server/` (compile, diagnostics, premise_search, sandbox, server) | ✅ **Real, verified** | Phase 1 brought `RealLeanBackend` live; 13/13 real checks pass |
| Lean project (`lean/`, v4.30.0 + Mathlib) | ✅ **Built** | Sanity theorems compile; `.lake` ~7.8 GB |
| `orchestrator.LeanScribe.run()` (offline loop) | ✅ **Real, tested** | Load-bearing control flow; mock-backed |
| `skills/` + 3 tactic cards | ✅ **Real** | Trigger-matched progressive disclosure |
| `eval/` harness + demo bank | ✅ **Real (runs)** | ⚠️ numbers **illustrative** (mock: 0% vs 100%) until re-run on real backend |
| Three test suites | ✅ **Pass** | mock 8/8, real 13/13, agent-wiring offline 20/20 |
| **Agent team seam** (`agents/team.py`) | ✅ **Wired, offline-verified** | `StubTeam`/`LiveTeam` behind one `AgentTeam` protocol; `make_team` dispatches on `LEANSCRIBE_AGENTS`; live parse path proven against canned replies |
| **4 ADK agents** (`planner/formalizer/repair/verifier`) | ⚠️ **Wired to Gemini; live call unproven** | `LiveTeam` drives each via an `InMemoryRunner`; parsers + graceful fallback tested. **Pending one run with a `GEMINI_API_KEY`.** |
| → `repair.candidate_tactics` / `apply` | ✅ Real heuristics | LLM candidates union with heuristic; best-of-N selection still in orchestrator |
| → live Lean tools (`compile`/`search_premises`/`run_tactic`) | ✅ **Bound** | In-process `FunctionTool`s on the warm backend (`agent_tools=function`, one oracle) or `MCPToolset` subprocess (`=mcp`) |
| → `planner.stub` / `formalizer.stub` / `verifier.stub` | ✅ Retained as fallback | Used only when a live step fails to parse (keeps a run alive; planner-stub vacuity still fails acceptance by design) |
| `prompts.py` | ✅ Real prompts | Now driving the live agents verbatim |
| ADK graph (`build_root_agent`) | ✅ **Constructs** | Sequential+Loop over the `MCPToolset`; builds cleanly (4 sub-agents); not yet run via `adk web`/Runtime |

**Environment quirks worth knowing:** the venv is **uv-managed** (no `pip`; deps already
present: `lean-interact` 0.11.4, `mcp`, `google-adk`, `matplotlib`). The repo is **not under
git**. `lake`/`lean-interact` print Lean 4.31.0 during bootstrap, but the actual project
build correctly uses the pinned 4.30.0.

---

## 4. What's left

Mapped to the design doc's
[§13 sequence](lean_autoformalization_agent.md) — roughly **D3–D10** remain (Phase 1 covered
the D1–2 oracle work):

1. **Run the live acceptance (the last mile of Phase 2).** The ADK wiring is done and
   offline-verified; what remains is one real run: set `GEMINI_API_KEY` and run
   `scripts/phase2_acceptance.py` to land **one full NL→proof success end-to-end** on the
   real oracle. The agents have not yet called Gemini *only* because no key is configured here.
2. **Real repair loop on structured diagnostics** + real `search_premises`
   (Loogle/LeanSearch) wired into the live loop; push demo-bank success rate.
3. **Real verifier gate** — actual spec-diff + back-translation (current stub only checks for
   holes), the anti-statement-drift guard.
4. **Regenerate eval with `LEANSCRIBE_BACKEND=real`** → the real baseline-vs-LeanScribe bar
   chart (the writeup centerpiece; current numbers are mock illustrations).
5. **Deploy/package** — ADK graph on Agent Runtime, containerize the Lean MCP server, thin
   frontend (Antigravity Browser Subagent footage).
6. **Submission artifacts** — ≤2,500-word writeup, 5-min video, cover image, public repo.
   **Put the repo under git** (not yet initialized).

**Cut order if time-constrained** (per design doc): decomposition → best-of-N → live
deployment. **Never cut:** warm-REPL MCP (✅ done), repair loop, verifier, the baseline metric.

---

## 5. Top risks / flags

- **Agent layer is the critical path** — the most load-bearing capstone concept (multi-agent
  ADK) is the least proven; it needs a live Gemini run to de-risk.
- **Eval numbers are not yet real** — must regenerate on the real backend before the writeup.
- **No version control** — `git init` + a `.gitignore` for `.lake`/`.venv`/`.env` is overdue
  (and the rubric checks for no committed keys).
- **Disk headroom** — the Mathlib build filled the disk once; ~26 GB free now, but `.lake` is
  ~7.8 GB and re-fetches are expensive.
- **First REPL warm is slow** (~1–2 min) — fine for tests, but pre-warm before any on-camera demo.

---

## 6. Next up

**Immediate (closes Phase 2):** provide a `GEMINI_API_KEY` and run the live acceptance:

```bash
GEMINI_API_KEY=…  python3 scripts/phase2_acceptance.py            # default: sqrt2_irrational
# other Tier-A ids: infinitude_primes · six_div_n3_minus_n · gauss_sum   (--list to see them)
```

It SKIPs cleanly without a key (env gap, exit 0), FAILs on a vacuous/unverified result, and
PASSes only on a non-vacuous kernel-verified proof. Everything up to the model call is already
green via `scripts/agents_offline_test.py` (20/20).

**Then (Phase 3):** real `search_premises` (Loogle/LeanSearch) in the live loop, a real
verifier spec-diff/back-translation gate, regenerate the eval on the real backend for the
baseline-vs-LeanScribe chart, `git init`, and packaging/deploy (`adk web` / Agent Runtime).
