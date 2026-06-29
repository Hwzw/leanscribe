"""Central settings, loaded from environment / .env.

Kept stdlib-only (dotenv is loaded best-effort) so importing this never drags in heavy
deps. The orchestrator reads `Budget` to bound a run; the MCP server reads the backend
and search settings.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _load_dotenv() -> None:
    """Best-effort .env load. No hard dependency on python-dotenv."""
    try:
        from dotenv import load_dotenv  # type: ignore
        load_dotenv()
    except Exception:
        # Fall back to a tiny parser so `.env` still works on a bare interpreter.
        path = os.path.join(os.getcwd(), ".env")
        if not os.path.exists(path):
            return
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip())


_load_dotenv()


def _flag(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Budget:
    """A hard ceiling on a single autoformalization run. The orchestrator owns it;
    the loop terminates on the *oracle*, not on model confidence — this only bounds cost."""
    max_iters: int = int(os.environ.get("LEANSCRIBE_MAX_ITERS", "8"))
    best_of_n: int = int(os.environ.get("LEANSCRIBE_BEST_OF_N", "3"))
    wall_clock_s: float = float(os.environ.get("LEANSCRIBE_WALL_CLOCK_S", "180"))


@dataclass(frozen=True)
class Settings:
    # gemini-3.5-flash one-shots Tier-A autoformalization where 2.5-pro hallucinated Mathlib
    # lemma names (verified empirically 2026-06-29: 4/4 Tier-A vs 1/4 on 2.5-pro). Not
    # hallucinating lemma names is the whole game here, so default to the strongest current model.
    model_strong: str = os.environ.get("LEANSCRIBE_MODEL_STRONG", "gemini-3.5-flash")
    model_fast: str = os.environ.get("LEANSCRIBE_MODEL_FAST", "gemini-3.5-flash")

    # Agent layer: "stub" runs the deterministic offline reference loop (no Gemini, used by
    # CI/smoke); "live" drives the four ADK LlmAgents against Gemini at the orchestrator's
    # stub call-sites. `agent_tools` chooses how the live agents reach the Lean toolchain:
    #   "function" — in-process FunctionTools bound to the orchestrator's single warm backend
    #                (one oracle, fast; the default for the live loop / acceptance), or
    #   "mcp"      — a `leanscribe-mcp` subprocess via MCPToolset (the deployable surface), or
    #   "none"     — no tools (premises are injected into the prompt instead).
    agents: str = os.environ.get("LEANSCRIBE_AGENTS", "stub")          # "stub" | "live"
    agent_tools: str = os.environ.get("LEANSCRIBE_AGENT_TOOLS", "function")  # function|mcp|none
    app_name: str = os.environ.get("LEANSCRIBE_APP_NAME", "leanscribe")

    backend: str = os.environ.get("LEANSCRIBE_BACKEND", "mock")  # "mock" | "real"
    backend_strict: bool = _flag("LEANSCRIBE_BACKEND_STRICT", False)
    lean_project: str = os.environ.get("LEANSCRIBE_LEAN_PROJECT", "./lean")

    search: str = os.environ.get("LEANSCRIBE_SEARCH", "mock")  # "mock" | "loogle" | "leansearch"
    loogle_url: str = os.environ.get("LOOGLE_URL", "https://loogle.lean-lang.org/json")
    leansearch_url: str = os.environ.get("LEANSEARCH_URL", "https://leansearch.net/api/search")

    compile_timeout_s: float = float(os.environ.get("LEANSCRIBE_COMPILE_TIMEOUT_S", "30"))
    compile_mem_mb: int = int(os.environ.get("LEANSCRIBE_COMPILE_MEM_MB", "4096"))

    # The ONE-TIME Mathlib warm-up. Loading ~7.8GB of oleans is fast when they're in the OS
    # page cache (~2min) but can take 8-9min COLD (after a reboot or cache eviction), so this
    # floor is generous and separate from the per-compile timeout. Raise it on slow disks.
    warm_timeout_s: float = float(os.environ.get("LEANSCRIBE_WARM_TIMEOUT_S", "600"))

    # Hard ceiling on a single live-agent (Gemini) call. The google-genai client has no
    # default client-side deadline, so without this a stalled request blocks forever and,
    # because the orchestrator only checks wall-clock BETWEEN iterations, hangs the whole run.
    agent_call_timeout_s: float = float(os.environ.get("LEANSCRIBE_AGENT_CALL_TIMEOUT_S", "120"))


def has_gemini_key() -> bool:
    """True iff a credential the google-genai client can use is present.

    The live agent layer needs one of these to call Gemini. We never read or log the value
    — only whether it exists — so the acceptance script can SKIP (env gap) rather than fail
    when no key is configured."""
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return True
    # Vertex path: project + location (or an explicit use-vertex flag) instead of an API key.
    if _flag("GOOGLE_GENAI_USE_VERTEXAI", False) and os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return True
    return False


SETTINGS = Settings()
BUDGET = Budget()
