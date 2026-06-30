"""LeanScribe — live-trace UI.

Type a claim (or upload a file of claims) and watch the autoformalization loop work, step by
step: plan → premise search → formalize → compile (structured diagnostics) → best-of-N repair
→ the anti-drift verifier. Every row is one event from the orchestrator's `on_event` hook —
"exactly what's going on behind the scenes", nothing staged.

    streamlit run leanscribe/ui/app.py        # or: leanscribe-ui

Mock + stub mode needs no Lean, no API key, no installs — great for a fast demo. Switch the
backend to "real" (warm Lean REPL) and agents to "live" (Gemini, needs GEMINI_API_KEY) for
kernel-checked proofs.
"""
from __future__ import annotations

import os
import sys

# Importable whether or not the package is pip-installed (app.py -> ui -> leanscribe -> ROOT).
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import streamlit as st

from leanscribe.agents.orchestrator import LeanScribe
from leanscribe.config import BUDGET, Budget, Settings, has_gemini_key
from leanscribe.eval.demo_bank import DEMO_BANK
from leanscribe.eval.putnam_bank import PUTNAM_BANK, budget_for_tier
from leanscribe.mcp_server.lean_backend import get_backend

st.set_page_config(page_title="LeanScribe — live trace", page_icon="∎", layout="wide")


# --- warm backend, cached across reruns (real mode loads Mathlib once) --------------
@st.cache_resource(show_spinner=False)
def warm_backend(kind: str, lean_project: str, strict: bool):
    """One backend per (kind, project) for the session. `real` warms the Lean REPL once;
    `mock` is instant. Cached so clicking Run repeatedly never re-warms Mathlib."""
    settings = Settings(backend=kind, backend_strict=strict, lean_project=lean_project)
    return get_backend(settings)


# --- example bank ------------------------------------------------------------------
_EXAMPLES = {"— pick an example —": ("", "")}
for _d in DEMO_BANK:
    _EXAMPLES[f"[demo · {_d.tier}] {_d.id} — {_d.claim}"] = (_d.claim, _d.tier)
for _d in PUTNAM_BANK:
    _EXAMPLES[f"[putnam · {_d.tier}] {_d.id} — {_d.claim}"] = (_d.claim, _d.tier)


# --- sidebar: the knobs ------------------------------------------------------------
with st.sidebar:
    st.header("Settings")
    backend_kind = st.selectbox(
        "Lean oracle", ["mock", "real"],
        help="mock = instant fake oracle (no Lean). real = warm Lean REPL, kernel-checked.")
    key_present = has_gemini_key()
    agents_label = st.selectbox(
        "Agents", ["stub (offline)", "live (Gemini)"],
        index=1 if key_present else 0,
        help="stub = deterministic offline agents. live = Gemini via ADK (needs GEMINI_API_KEY).")
    agents_kind = "live" if agents_label.startswith("live") else "stub"
    st.caption(("🔑 Gemini credential detected." if key_present
                else "🔒 No Gemini key found — 'live' will fall back to stub per step."))
    search_kind = st.selectbox(
        "Premise search", ["mock", "loogle", "leansearch"],
        help="mock = curated offline lemmas. loogle/leansearch = live Mathlib retrieval (network).")

    st.divider()
    st.caption("Budget (the loop stops on the *oracle*; these only cap cost)")
    max_iters = st.slider("max iterations", 1, 20, BUDGET.max_iters)
    best_of_n = st.slider("best-of-N (repair candidates)", 1, 8, BUDGET.best_of_n)
    wall_clock = st.slider("wall-clock (s)", 30, 600, int(BUDGET.wall_clock_s), step=30)
    st.caption("Putnam-hard problems want more iterations / best-of-N. Pick a `[putnam · C]` "
               "example to auto-bump these.")

    st.divider()
    lean_project = st.text_input("Lean project dir", value=os.environ.get(
        "LEANSCRIBE_LEAN_PROJECT", "./lean"))
    if st.button("♻︎ Reset Lean REPL", help="Clear the cached warm backend (e.g. after a crash)."):
        warm_backend.clear()
        st.success("Backend cache cleared — next run re-warms.")


# --- header ------------------------------------------------------------------------
st.title("∎ LeanScribe")
st.markdown(
    "Natural-language math claim → **kernel-checked Lean 4 proof**. Watch the agent loop work: "
    "**plan → premises → formalize → compile → best-of-N repair → anti-drift verify.**")


# --- input: example, text, or file -------------------------------------------------
chosen = st.selectbox("Load an example", list(_EXAMPLES.keys()))
c_load, _ = st.columns([1, 5])
with c_load:
    if st.button("⬇ Load into box", disabled=(_EXAMPLES[chosen][0] == "")):
        st.session_state["claim_text"] = _EXAMPLES[chosen][0]
        # Auto-scale the budget for a hard (Putnam C) example.
        _tier = _EXAMPLES[chosen][1]
        if _tier:
            _b = budget_for_tier(_tier)
            st.session_state["_suggest"] = (_b.max_iters, _b.best_of_n, int(_b.wall_clock_s))

if "_suggest" in st.session_state:
    mi, bn, wc = st.session_state.pop("_suggest")
    st.info(f"Suggested budget for this tier: max_iters={mi}, best-of-N={bn}, wall-clock={wc}s "
            "(set the sliders to match for the hard ones).")

claim_text = st.text_area("Claim (natural language)", key="claim_text", height=90,
                          placeholder="e.g. The square root of 2 is irrational.")
uploaded = st.file_uploader("…or upload a .txt / .md (one claim per line, '#' lines ignored)",
                            type=["txt", "md"])
batch = st.checkbox("Run every claim in the uploaded file", value=True)

run = st.button("▶ Run", type="primary")


# --- trace rendering ---------------------------------------------------------------
def _table(rows):
    if rows:
        st.table(rows)


def render_event(ev: dict, box) -> None:
    """Render one orchestrator event into the live trace container."""
    stage = ev.get("stage")
    with box:
        if stage == "start":
            b = ev.get("budget", {})
            st.caption(f"▶ backend={ev.get('backend')} · agents={ev.get('agents')} · "
                       f"max_iters={b.get('max_iters')} · best-of-N={b.get('best_of_n')} · "
                       f"wall-clock={b.get('wall_clock_s')}s")
        elif stage == "plan":
            with st.expander(f"① Plan — `{(ev.get('statement') or '')[:90]}`", expanded=True):
                st.code(ev.get("statement", ""), language="lean")
                if ev.get("sketch"):
                    st.markdown(f"**Sketch.** {ev['sketch']}")
                if ev.get("hints"):
                    st.markdown("**Hints.** " + ", ".join(f"`{h}`" for h in ev["hints"]))
        elif stage == "premises":
            prem = ev.get("premises", [])
            with st.expander(f"② Premise search ({ev.get('phase', '')}) — {len(prem)} hit(s)"):
                st.caption(f"query: {(ev.get('query') or '')[:140]}")
                _table(prem)
        elif stage == "formalize":
            label = "③ Re-formalize" if ev.get("phase") == "re-formalize" else "③ Formalize"
            with st.expander(label, expanded=True):
                st.code(ev.get("source", ""), language="lean")
        elif stage == "compile":
            ms, ok, ver = ev.get("elapsed_ms", 0), ev.get("ok"), ev.get("verified")
            errs, sors = ev.get("errors", []), ev.get("sorries", [])
            if ver:
                label = f"④ Compile — ✓ kernel-verified · {ms} ms"
            else:
                label = (f"④ Compile — {'kernel ok' if ok else '✗ error'} · "
                         f"{len(errs)} error(s), {len(sors)} sorry(s) · {ms} ms")
            with st.expander(label, expanded=not ver):
                for e in errs:
                    st.markdown(f"**error · L{e.get('line')}** — {(e.get('message') or '')[:300]}")
                    if e.get("goal_state"):
                        st.code(e["goal_state"], language="lean")
                for s in sors:
                    st.markdown(f"**open `sorry` · L{s.get('line')}**")
                    st.code(s.get("goal_state", "") or "⊢ …", language="lean")
        elif stage == "repair":
            chosen_t, ver = ev.get("chosen"), ev.get("verified")
            tag = "✓ goal closed" if ver else (f"best → `{chosen_t}`" if chosen_t else "no improvement")
            with st.expander(f"⑤ Repair · best-of-N — {tag}"):
                if ev.get("target_goal"):
                    st.markdown("**target goal**")
                    st.code(ev["target_goal"], language="lean")
                if ev.get("suggestion"):
                    st.caption(f"oracle tactic suggestion: `{ev['suggestion']}`")
                _table([{"tactic": c.get("tactic"),
                         "errors": (c.get("score") or [None, None])[0],
                         "sorries": (c.get("score") or [None, None])[1],
                         "verified": c.get("verified")} for c in ev.get("candidates", [])])
                st.code(ev.get("source", ""), language="lean")
        elif stage == "verify":
            ok = ev.get("passed")
            label = ("⑥ Verify — ✓ faithful (no statement drift)" if ok
                     else "⑥ Verify — ✗ statement drift caught → re-formalizing")
            with st.expander(label, expanded=not ok):
                if ev.get("back_translation"):
                    st.markdown(f"**Back-translation.** {ev['back_translation']}")
                if ev.get("reason"):
                    st.caption(ev["reason"])
                if ev.get("drift") and ev.get("corrected_spec"):
                    st.markdown("**Corrected spec (the loop re-formalizes to this):**")
                    st.code(ev["corrected_spec"], language="lean")
        elif stage == "timeout":
            st.warning(f"⏱ wall-clock budget reached ({ev.get('elapsed_s')}s ≥ "
                       f"{ev.get('wall_clock_s')}s) — stopping with the best partial.")


def render_final(result, backend) -> None:
    if result.verified:
        st.success(f"✓ VERIFIED — kernel-checked in {result.iterations} iteration(s)")
        if result.back_translation:
            st.markdown(f"**Back-translation.** {result.back_translation}")
    else:
        st.warning(f"✗ {result.status.upper()} — graceful partial. The statement is kept "
                   "faithful (the verifier guards drift); the proof was not fully closed.")
        if result.diagnostics:
            with st.expander("remaining diagnostics"):
                for d in result.diagnostics[:8]:
                    st.markdown(f"- {d[:300]}")
    st.markdown("**Final Lean source**")
    st.code(result.source, language="lean")
    cache = getattr(backend, "_cache", None)
    if cache is not None and (cache.hits or cache.misses):
        st.caption(f"⚡ compile cache: {cache.hits} hit(s) / {cache.misses} miss(es) "
                   "— repeated best-of-N / re-formalize compiles served free.")


# --- run ---------------------------------------------------------------------------
def claims_to_run() -> list:
    if uploaded is not None:
        text = uploaded.getvalue().decode("utf-8", "replace")
        lines = [ln.strip() for ln in text.splitlines()]
        found = [ln for ln in lines if ln and not ln.startswith("#")]
        if found:
            return found if batch else found[:1]
    return [claim_text.strip()] if (claim_text or "").strip() else []


if run:
    claims = claims_to_run()
    if not claims:
        st.error("Enter a claim or upload a file first.")
    else:
        run_settings = Settings(
            backend=backend_kind, backend_strict=False, lean_project=lean_project,
            agents=agents_kind, agent_tools="none", search=search_kind)
        budget = Budget(max_iters=int(max_iters), best_of_n=int(best_of_n),
                        wall_clock_s=float(wall_clock))
        spinner = ("Warming the Lean REPL (first run loads Mathlib, ~1–2 min)…"
                   if backend_kind == "real" else "Preparing…")
        with st.spinner(spinner):
            backend = warm_backend(backend_kind, lean_project, False)
        st.caption(f"oracle: `{type(backend).__name__}`  ·  agents: `{agents_kind}`  ·  "
                   f"premise search: `{search_kind}`")

        for i, claim in enumerate(claims, 1):
            st.markdown("---")
            st.markdown(f"### ▸ Claim {i}/{len(claims)}: {claim}")
            trace = st.container()
            try:
                scribe = LeanScribe(backend=backend, budget=budget, settings=run_settings)
                result = scribe.run(claim, on_event=lambda ev, b=trace: render_event(ev, b))
            except Exception as exc:  # never let one claim kill the page
                st.error(f"Run failed: {type(exc).__name__}: {exc}")
                st.info("If the Lean REPL died, click ♻︎ Reset Lean REPL in the sidebar.")
                continue
            render_final(result, backend)
