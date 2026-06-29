"""The Lean toolchain exposed as an MCP server — the technical centerpiece.

This package is the **trust boundary**: untrusted, LLM-written Lean source comes in,
the kernel's verdict (structured diagnostics, sorries, goal states) comes out. Nothing
the model says is taken on faith; only what the Lean kernel accepts counts.
"""
