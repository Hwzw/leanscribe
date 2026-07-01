# Deploy / package LeanScribe

Three deployable surfaces, matching the architecture's trust split:

| Artifact | What it is | Build / run |
|---|---|---|
| [`Dockerfile.mcp`](Dockerfile.mcp) | The **Lean MCP server** — the trust boundary. Carries Lean v4.30.0 + Mathlib; serves the four tools over `streamable-http`. | `docker build -f deploy/Dockerfile.mcp -t leanscribe-lean-mcp .` |
| [`Dockerfile.ui`](Dockerfile.ui) | The **thin frontend** — the Streamlit live-trace UI. No Lean; mock by default. | `docker build -f deploy/Dockerfile.ui -t leanscribe-ui .` |
| [`agent_engine_deploy.py`](agent_engine_deploy.py) | The **ADK graph** (`root_agent`) on **Vertex AI Agent Engine** (Agent Runtime). | `python deploy/agent_engine_deploy.py` |

All docker commands run from the **repo root** (the build context); a root [`.dockerignore`](../.dockerignore)
keeps the ~8 GB `.lake` build tree and the venv out of the context (Mathlib is rebuilt in-image).

## 1. Local, containerized (no cloud)

```bash
docker compose -f deploy/docker-compose.yml up --build
```

- UI → http://localhost:8501 (instant **mock** oracle: no key, no Lean).
- Lean MCP → `streamable-http` on :8080 (the first Mathlib warm-up is slow; ~8 GB resident).

To prove **for real** from the UI, give it a key and flip it to the live agents against the MCP
service — uncomment `LEANSCRIBE_AGENTS=live`, `LEANSCRIBE_AGENT_TOOLS=mcp`, and pass
`GEMINI_API_KEY` from your shell in [`docker-compose.yml`](docker-compose.yml). Keys are passed at
runtime, **never baked into an image** (`.env` and `*.key` are in `.dockerignore`).

## 2. The MCP server standalone (Antigravity / any MCP client)

```bash
docker run --rm -p 8080:8080 --memory=6g leanscribe-lean-mcp        # network (streamable-http)
```

For a local **stdio** client that spawns the server as a subprocess (the default transport — how
the in-process ADK agents and Antigravity use it), run the entry point directly instead:

```bash
leanscribe-mcp                 # stdio (LEANSCRIBE_MCP_TRANSPORT defaults to stdio)
```

Transport is env-selected in [`server.py`](../leanscribe/mcp_server/server.py):
`LEANSCRIBE_MCP_TRANSPORT` = `stdio` (default) | `streamable-http` | `sse`, bound to
`LEANSCRIBE_MCP_HOST`:`LEANSCRIBE_MCP_PORT` (default `0.0.0.0:8080`).

## 3. The ADK graph on Agent Runtime (Vertex AI Agent Engine)

```bash
pip install -e '.[agents,deploy]'
gcloud auth application-default login
export GOOGLE_CLOUD_PROJECT=<project> GOOGLE_CLOUD_LOCATION=us-central1 \
       GOOGLE_GENAI_USE_VERTEXAI=true LEANSCRIBE_STAGING_BUCKET=gs://<bucket>
python deploy/agent_engine_deploy.py          # prints the deployed resource name
```

This uploads `leanscribe.agent.root_agent` (the `Sequential(plan → formalize → repair-loop →
verify)` graph) as a managed Agent Engine app. The graph reaches Lean over **MCP**, so deploy the
`leanscribe-lean-mcp` container (step 2) to **Cloud Run** and point the graph's `MCPToolset` at that
URL — the heavy Lean toolchain stays in its own hardened container, exactly the untrusted/trusted
split the MCP boundary exists to enforce.

## Security notes

- The MCP container runs **non-root** and executes every model-written proof behind the in-process
  [`sandbox.py`](../leanscribe/mcp_server/sandbox.py) (rlimits, SIGALRM wall-clock, no network from
  the proof under test). Containerizing it adds a second isolation layer around the same boundary.
- No secrets in any image: `.env`/`*.key` are `.dockerignore`d; `GEMINI_API_KEY` and GCP creds are
  supplied at runtime only.
