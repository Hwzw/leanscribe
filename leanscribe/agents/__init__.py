"""The ADK multi-agent graph.

    Orchestrator (root)  owns budget + state, runs the oracle loop
      ├─ Planner         NL claim -> statement spec + have-skeleton + search hints
      ├─ Formalizer      spec -> first Lean source
      ├─ Repair          structured diagnostics -> best-of-N patches (decomposed by sorry)
      └─ Verifier        spec-diff + back-translation gate against statement drift

Each agent module exposes `build(...)` (the real ADK LlmAgent) and `stub(...)` (a
deterministic offline behaviour) so the loop runs with or without google-adk + Gemini.
"""
