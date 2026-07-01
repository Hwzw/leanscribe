#!/usr/bin/env python3
"""Deploy LeanScribe's ADK graph (`root_agent`) to Vertex AI Agent Engine (Agent Runtime).

This is the "ADK graph on Agent Runtime" step. It uploads the Sequential(plan -> formalize ->
repair-loop -> verify) graph from `leanscribe.agent` as a managed Agent Engine app, so the same
four agents the offline `LeanScribe.run()` loop drives can serve behind a Google-managed runtime.

Cloud credentials and a staging bucket are YOURS — deliberately not bundled. Prereqs:

    pip install -e '.[agents,deploy]'
    gcloud auth application-default login
    export GOOGLE_CLOUD_PROJECT=<project>
    export GOOGLE_CLOUD_LOCATION=us-central1
    export GOOGLE_GENAI_USE_VERTEXAI=true
    export LEANSCRIBE_STAGING_BUCKET=gs://<your-staging-bucket>
    python deploy/agent_engine_deploy.py

The Lean MCP tool surface the graph calls (`LEANSCRIBE_AGENT_TOOLS=mcp`) must be reachable from
the deployed agent — run the containerized server (deploy/Dockerfile.mcp) on Cloud Run and point
the graph's MCPToolset at it. See deploy/README.md. This script is intentionally idempotent-ish:
it CREATES a new engine each run and prints its resource name; delete old ones from the console
or `agent_engines.delete(resource_name)`.
"""
from __future__ import annotations

import os
import sys


def _require(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if not val:
        sys.exit(f"error: environment variable {name} is required — see this file's docstring.")
    return val


def main() -> None:
    project = _require("GOOGLE_CLOUD_PROJECT")
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
    bucket = _require("LEANSCRIBE_STAGING_BUCKET")

    try:
        import vertexai
        from vertexai import agent_engines
        from vertexai.preview import reasoning_engines
    except Exception as exc:  # pragma: no cover - deploy-time only
        sys.exit("error: install the deploy extra first: pip install -e '.[agents,deploy]'\n"
                 f"       ({exc})")

    # Importing this constructs the ADK graph (the MCP connection stays lazy until a tool runs).
    from leanscribe.agent import root_agent

    vertexai.init(project=project, location=location, staging_bucket=bucket)

    app = reasoning_engines.AdkApp(agent=root_agent, enable_tracing=True)
    print(f"deploying LeanScribe root_agent to Agent Engine "
          f"(project={project}, location={location}) …")

    remote = agent_engines.create(
        app,
        display_name="leanscribe",
        description="NL math claim -> kernel-checked Lean 4 proof (LeanScribe).",
        # The managed runtime installs these; the Lean toolchain lives in the separate MCP
        # container (deploy/Dockerfile.mcp), reached over MCP — it is NOT bundled here.
        requirements=[
            "google-adk>=2.3.0",
            "mcp>=1.28.0",
            "httpx>=0.27",
            "python-dotenv>=1.0",
        ],
        extra_packages=["leanscribe"],
    )
    print("deployed. resource name:")
    print(f"  {remote.resource_name}")
    print("\nquick test:")
    print("  from vertexai import agent_engines")
    print(f"  a = agent_engines.get('{remote.resource_name}')")
    print("  for e in a.stream_query(user_id='u', message='Every natural number is at most its "
          "successor.'): print(e)")


if __name__ == "__main__":
    main()
