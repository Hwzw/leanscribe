"""LeanScribe — a Lean 4 autoformalization agent.

Natural-language claim in, *kernel-checked* Lean 4 proof out. The value prop is the
one thing an LLM cannot fake: if it typechecks, it's correct. See the package layout:

    mcp_server/   the Lean toolchain as an MCP server (the trust boundary + oracle)
    agents/       the ADK multi-agent graph (planner / formalizer / repair / verifier)
    skills/       tactic-pattern Agent Skills (progressive disclosure)
    eval/         baseline-vs-LeanScribe success-rate harness (the winning artifact)

Design note: everything under `mcp_server` (except the FastMCP entrypoint and the real
REPL backend) and the repair-loop logic is intentionally dependency-light so the system
can be developed and smoke-tested in "mock" mode with no Lean, Mathlib, ADK, or MCP
install. Swap LEANSCRIBE_BACKEND=real once the Mathlib cache is built.
"""

__version__ = "0.1.0"
