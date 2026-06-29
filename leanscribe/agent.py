"""ADK deployment entry point — exposes `root_agent` for `adk web` / `adk run` / Agent Runtime.

Deliberately a SEPARATE module from `leanscribe/__init__.py`: importing the `leanscribe`
package (mock mode, the smoke tests, the offline reference loop) must never require google-adk
or construct the ADK graph. Discovery tools import THIS module and read `root_agent`:

    adk run leanscribe.agent        # or point `adk web` at this module / its directory

`build_root_agent()` wires the idiomatic ADK composition — Sequential(plan -> formalize ->
repair-loop -> verify) over the Lean MCP toolset — the deployable face of the same four agents
the offline `LeanScribe.run()` loop drives. The MCP connection is lazy, so importing this module
constructs the graph without spawning the Lean server until a tool is actually called.
"""
from .agents.orchestrator import build_root_agent

root_agent = build_root_agent()
