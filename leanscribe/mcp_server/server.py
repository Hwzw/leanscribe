"""LeanScribe Lean MCP server — the Lean toolchain as a typed, model-agnostic tool surface.

Run it standalone (`leanscribe-mcp`) and any MCP client — the ADK agents here, or
Antigravity, which has native MCP support — can call these four tools. Exposing the
toolchain as MCP (rather than ad-hoc function calls) is the deliberate, defensible choice
that separates the untrusted LLM side from the trusted verification side.

Requires the `mcp` extra (`pip install -e '.[mcp]'`). The backend it wraps is chosen by
LEANSCRIBE_BACKEND and may be the dependency-free mock.
"""
from __future__ import annotations

import re
from typing import Dict, List

from mcp.server.fastmcp import FastMCP

from ..config import SETTINGS
from .lean_backend import get_backend
from .premise_search import search_premises as _search_premises

mcp = FastMCP("leanscribe-lean")

# One warm backend for the server's lifetime — imports load once, compiles stay cheap.
_backend = get_backend(SETTINGS)

_DECL = re.compile(r"\b(theorem|lemma|example|def)\s+([A-Za-z_][\w.']*)?\s*([^:=]*):(.*?):=", re.DOTALL)


@mcp.tool()
def compile(source: str) -> Dict[str, object]:
    """Elaborate Lean `source` against Mathlib and return STRUCTURED diagnostics.

    This is the oracle the whole agent loop turns on. Returns
    {ok, verified, diagnostics:[{severity,line,col,message,goal_state}], sorries:[...]}.
    `verified` is the real success signal: kernel-accepted AND no open `sorry`.
    """
    res = _backend.compile(source)
    out = res.to_dict()
    out["verified"] = res.verified
    return out


@mcp.tool()
def search_premises(query: str, kind: str = "lemma", limit: int = 6) -> List[Dict[str, object]]:
    """Retrieve ranked Mathlib lemmas/defs for `query`. Query with the GOAL STATE, not
    the raw error text — that is the single biggest retrieval-quality lever."""
    return [p.to_dict() for p in _search_premises(query, kind=kind, limit=limit)]


@mcp.tool()
def run_tactic(source: str, line: int = 0, col: int = 0) -> Dict[str, object]:
    """Best-effort automated tactic (exact?/apply?/omega/decide/hammer) at a goal.
    Returns a concrete `tactic_suggestion` the repair agent can splice in."""
    return _backend.run_tactic(source, {"line": line, "col": col})


@mcp.tool()
def check_statement(source: str) -> Dict[str, object]:
    """Cheap static gate for the verifier: are there declarations, any open holes, and
    what are the theorem signatures? (No kernel run — fast.)"""
    decls = _DECL.findall(source)
    signatures = [f"{name or '<anon>'} : {stmt.strip()}" for _kw, name, _args, stmt in decls]
    has_sorry = bool(re.search(r"\b(sorry|admit)\b", source))
    return {"wellformed": bool(decls), "has_sorry": has_sorry,
            "theorem_signatures": signatures}


def main() -> None:
    """Entrypoint for `leanscribe-mcp`.

    Default transport is **stdio** — the MCP default, where a client spawns the server as a
    subprocess (how the in-process ADK agents and Antigravity reach it). For a *deployed*,
    network-reachable trust boundary (the containerized server behind Agent Runtime, see
    deploy/), set `LEANSCRIBE_MCP_TRANSPORT=streamable-http` (or `sse`) and it binds
    `LEANSCRIBE_MCP_HOST`:`LEANSCRIBE_MCP_PORT` (default 0.0.0.0:8080)."""
    import os

    transport = os.environ.get("LEANSCRIBE_MCP_TRANSPORT", "stdio").strip().lower()
    if transport in ("http", "streamable_http", "streamable-http"):
        transport = "streamable-http"
    if transport in ("sse", "streamable-http"):
        # Bind a routable host/port for the network transports (stdio ignores these).
        try:
            mcp.settings.host = os.environ.get("LEANSCRIBE_MCP_HOST", "0.0.0.0")
            mcp.settings.port = int(os.environ.get("LEANSCRIBE_MCP_PORT", "8080"))
        except Exception:
            pass
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
