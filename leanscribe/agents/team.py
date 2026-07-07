"""The agent *team* — the seam between the orchestrator and the four sub-agents.

`LeanScribe.run()` (orchestrator.py) is the legible §5 control loop: warm oracle ->
decompose by sorry -> best-of-N -> verifier gate. It does not care *how* a plan, a first
formalization, repair candidates, or a verdict are produced — only their typed shapes
(`Plan`, `str`, `List[str]`, `VerifierResult`). That indirection is this module:

  * `StubTeam` — the deterministic offline implementations (no Gemini). What CI/smoke run.
  * `LiveTeam` — drives the real ADK `LlmAgent`s through an `InMemoryRunner` against Gemini,
    parsing each agent's text back into the same typed shapes. This is the Phase-2 wiring
    that makes `run()` invoke Gemini at the former stub call-sites.

`make_team(settings, backend)` picks one. The live agents reach the Lean toolchain through
the *same* four operations the MCP server exposes (compile / search_premises / run_tactic),
bound either in-process to the orchestrator's one warm backend (`agent_tools="function"`,
single oracle, the default) or to a `leanscribe-mcp` subprocess via `MCPToolset`
(`agent_tools="mcp"`, the deployable surface).
"""
from __future__ import annotations

import json
import re
from typing import List, Optional, Protocol

from ..config import Settings
from ..mcp_server.diagnostics import Sorry
from ..mcp_server.premise_search import search_premises as _search_premises
from .. import skills
from . import formalizer as formalizer_mod
from . import planner as planner_mod
from . import repair as repair_mod
from . import verifier as verifier_mod
from .planner import Plan
from .verifier import VerifierResult


# --- the contract the orchestrator depends on --------------------------------------
class AgentTeam(Protocol):
    def plan(self, claim: str) -> Plan: ...
    def formalize(self, plan: Plan, premises: Optional[List] = None) -> str: ...
    def quick_candidates(self, target: Sorry, premises: Optional[List],
                         tactic_suggestion: Optional[str]) -> List[str]: ...
    def repair_candidates(self, target: Sorry, premises: Optional[List],
                          tactic_suggestion: Optional[str], source: str,
                          failed: Optional[List[str]] = None) -> List[str]: ...
    def subproof(self, target: Sorry, premises: Optional[List], source: str,
                 failed: Optional[List[str]] = None) -> str: ...
    def verify(self, claim: str, statement: str, source: str) -> VerifierResult: ...


class StubTeam:
    """Deterministic, offline, dependency-free. The reference behaviour CI exercises."""

    def plan(self, claim: str) -> Plan:
        return planner_mod.stub(claim)

    def formalize(self, plan: Plan, premises: Optional[List] = None) -> str:
        return formalizer_mod.stub(plan, premises)

    def quick_candidates(self, target: Sorry, premises: Optional[List],
                         tactic_suggestion: Optional[str]) -> List[str]:
        # Phase-1 candidates: free, deterministic, no model call. The orchestrator compiles
        # these BEFORE asking the (Live) team for LLM candidates, so goals that automation
        # closes never pay a Gemini round-trip.
        return repair_mod.candidate_tactics(target, premises, tactic_suggestion)

    def repair_candidates(self, target: Sorry, premises: Optional[List],
                          tactic_suggestion: Optional[str], source: str,
                          failed: Optional[List[str]] = None) -> List[str]:
        skip = set(failed or [])
        return [t for t in repair_mod.candidate_tactics(target, premises, tactic_suggestion)
                if t not in skip]

    def subproof(self, target: Sorry, premises: Optional[List], source: str,
                 failed: Optional[List[str]] = None) -> str:
        # Offline reference: no model, so no genuine multi-step sub-proof to synthesize.
        # Empty => the orchestrator's recursion is a no-op here (the mock closes atomically),
        # while the real LiveTeam supplies a true structured block. See LiveTeam.subproof.
        return ""

    def verify(self, claim: str, statement: str, source: str) -> VerifierResult:
        return verifier_mod.stub(claim, statement, source)


# --- text -> typed shape parsers (pure; unit-tested offline) ------------------------
_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_+-]*\s*\n?|\n?```\s*$")
_THEOREM = re.compile(r"\b(theorem|lemma|example)\b[^\n]*", re.IGNORECASE)


def strip_fences(text: str) -> str:
    """Remove a single surrounding ```lang ... ``` Markdown code fence if present."""
    t = text.strip()
    if t.startswith("```"):
        t = _FENCE.sub("", t)
        t = re.sub(r"\n?```\s*$", "", t)
    return t.strip()


def extract_json(text: str) -> Optional[dict]:
    """Best-effort: parse the first balanced ``{...}`` object out of an LLM reply."""
    if not text:
        return None
    body = strip_fences(text)
    try:
        obj = json.loads(body)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    # Fall back to the first {...} span (models often wrap JSON in prose).
    start = body.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(body)):
            if body[i] == "{":
                depth += 1
            elif body[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(body[start:i + 1])
                        return obj if isinstance(obj, dict) else None
                    except Exception:
                        break
        start = body.find("{", start + 1)
    return None


def extract_lean(text: str) -> str:
    """Pull Lean source out of an LLM reply: prefer a ```lean fenced block, else strip
    a generic fence, else return the text verbatim."""
    if not text:
        return ""
    m = re.search(r"```(?:lean|lean4)?\s*\n(.*?)```", text, re.DOTALL)
    block = m.group(1) if m else strip_fences(text)
    return block.strip()


def _ensure_import(source: str) -> str:
    """The warm oracle expects sources to begin with their imports; guarantee Mathlib is
    available so a model that omits the import line still compiles against the warm env."""
    if re.search(r"^\s*import\s", source, re.MULTILINE):
        return source
    return "import Mathlib\n\n" + source.lstrip()


def _statement_of(source: str, fallback: str = "") -> str:
    m = _THEOREM.search(source or "")
    return m.group(0).strip() if m else fallback


_DECL_HEADER = re.compile(r"\b(theorem|lemma)\b(\s+)([A-Za-z_][\w.']*)")


def _safe_theorem_name(source: str, safe: str = "leanscribe_goal") -> str:
    """Rename the proved declaration to a fixed, namespace-safe id so a model that names its
    theorem identically to the Mathlib lemma it then cites — `theorem irrational_sqrt_two : … :=
    irrational_sqrt_two` — can't shadow that lemma into a compile failure. Only fires when the file
    has EXACTLY ONE top-level theorem/lemma (so a helper-lemma reference is never broken). Fidelity
    is unaffected: the verifier and orchestrator compare the CONCLUSION, never the name."""
    headers = list(_DECL_HEADER.finditer(source or ""))
    if len(headers) != 1 or headers[0].group(3) == safe:
        return source
    m = headers[0]
    return source[:m.start()] + f"{m.group(1)}{m.group(2)}{safe}" + source[m.end():]


def _premise_block(premises: Optional[List]) -> str:
    if not premises:
        return "(no premises retrieved)"
    lines = []
    for p in premises[:8]:
        name = getattr(p, "name", "") or ""
        sig = getattr(p, "signature", "") or ""
        doc = (getattr(p, "doc", "") or "").strip().replace("\n", " ")
        if name:
            line = f"- {name} : {sig}".rstrip(" :")
            if doc:                       # a one-line doc helps the model pick the right lemma
                line += f"  — {doc[:120]}"
            lines.append(line)
    return "\n".join(lines) or "(no premises retrieved)"


# --- in-process Lean tools (the MCP tool surface, bound to one warm backend) --------
def build_function_tools(backend, settings: Settings) -> list:
    """Expose compile / search_premises / run_tactic as ADK FunctionTools bound to the
    orchestrator's single warm backend. Same operations as the MCP server's tools, but
    in-process so the live agents share ONE oracle (no second Mathlib warm-up)."""
    from google.adk.tools import FunctionTool  # type: ignore

    def lean_compile(source: str) -> dict:
        """Elaborate Lean source against Mathlib. Returns {ok, verified, diagnostics, sorries}.
        `verified` is True only when the kernel accepts AND there are no open `sorry`."""
        res = backend.compile(source)
        out = res.to_dict()
        out["verified"] = res.verified
        return out

    def search_premises(query: str, limit: int = 6) -> list:
        """Retrieve ranked Mathlib lemmas for a query. Query with the GOAL STATE, not the
        error text. Returns a list of {name, signature, doc, score}."""
        return [p.to_dict() for p in _search_premises(query, limit=limit, settings=settings)]

    def run_tactic(source: str, line: int = 0, col: int = 0) -> dict:
        """Try automated closing tactics (omega/decide/simp/exact?/apply?) at the goal.
        Returns {success, tactic_suggestion, goals}."""
        return backend.run_tactic(source, {"line": line, "col": col})

    return [FunctionTool(lean_compile), FunctionTool(search_premises), FunctionTool(run_tactic)]


def build_mcp_toolset(settings: Settings):
    """Connect the live agents to the Lean toolchain over MCP (a `leanscribe-mcp`
    subprocess). The deployable surface; shared by `build_root_agent` for `adk web`."""
    import os

    from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams  # type: ignore
    from google.adk.tools.mcp_tool.mcp_toolset import (  # type: ignore
        MCPToolset, StdioServerParameters)

    # Pass the relevant LEANSCRIBE_* env through so the subprocess's backend matches ours.
    env = {k: v for k, v in os.environ.items()
           if k.startswith("LEANSCRIBE_") or k in ("PATH", "HOME", "ELAN_HOME")}
    return MCPToolset(connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(command="leanscribe-mcp", args=[], env=env),
        timeout=max(settings.compile_timeout_s, 300.0)))


def _resolve_tools(settings: Settings, backend) -> list:
    mode = settings.agent_tools
    if mode == "function" and backend is not None:
        return build_function_tools(backend, settings)
    if mode == "mcp":
        return [build_mcp_toolset(settings)]
    return []


# --- the live team -----------------------------------------------------------------
class LiveTeam:
    """Drives the four ADK `LlmAgent`s against Gemini. Each method runs one agent through a
    fresh `InMemoryRunner` session and parses its reply into the orchestrator's typed shape.

    A parse/transport failure on any single step *degrades to the offline stub for that step*
    so one hiccup never aborts a run — but the planner stub emits a trivial `True`, so a
    silent planner fallback still fails the acceptance's non-vacuity check (by design: we
    never want a fallback to manufacture a false success)."""

    def __init__(self, settings: Settings, backend=None) -> None:
        self.settings = settings
        self._tools = _resolve_tools(settings, backend)
        # Correctness over cost for the proof-bearing steps: the strong model throughout.
        self._planner = planner_mod.build(model=settings.model_strong, tools=[])
        self._formalizer = formalizer_mod.build(model=settings.model_strong, tools=self._tools)
        self._repair = repair_mod.build(model=settings.model_strong, tools=self._tools)
        self._verifier = verifier_mod.build(model=settings.model_strong, tools=[])

    # -- ADK Runner: one prompt -> the agent's final text --------------------------
    def _run_text(self, agent, prompt: str, timeout_s: Optional[float] = None) -> str:
        import asyncio

        from google.adk.runners import InMemoryRunner  # type: ignore
        from google.genai import types  # type: ignore

        runner = InMemoryRunner(agent=agent, app_name=self.settings.app_name)

        async def _go() -> str:
            session = await runner.session_service.create_session(
                app_name=self.settings.app_name, user_id="leanscribe")
            message = types.Content(role="user", parts=[types.Part(text=prompt)])
            out: List[str] = []
            try:
                async for event in runner.run_async(
                        user_id="leanscribe", session_id=session.id, new_message=message):
                    if event.is_final_response() and event.content and event.content.parts:
                        out += [p.text for p in event.content.parts if getattr(p, "text", None)]
            finally:
                close = getattr(runner, "close", None)
                if close is not None:
                    res = close()
                    if asyncio.iscoroutine(res):
                        await res
            return "".join(out).strip()

        # Hard deadline: a stalled model request (or a runaway tool-call loop) is cancelled
        # rather than hanging the whole run. Callers turn the TimeoutError into a stub fallback.
        # Repair/subproof pass the tighter `repair_call_timeout_s` — they fire many times per
        # run against the wall clock and always have a deterministic fallback.
        deadline = timeout_s or self.settings.agent_call_timeout_s

        async def _bounded() -> str:
            return await asyncio.wait_for(_go(), timeout=deadline)

        return _run_async(_bounded())

    # -- the four call-sites -------------------------------------------------------
    def plan(self, claim: str) -> Plan:
        prompt = (f"CLAIM (natural language):\n{claim}\n\n"
                  "Return ONLY the JSON object described in your instructions "
                  "(keys: statement, sketch, skeleton, hints).")
        try:
            raw = self._run_text(self._planner, prompt)
            obj = extract_json(raw)
            if not obj or not obj.get("statement"):
                raise ValueError(f"planner returned no usable JSON: {raw[:200]!r}")
            skeleton = _ensure_import(obj.get("skeleton") or obj.get("statement"))
            hints = obj.get("hints") or planner_mod._keyword_hints(claim)
            statement = str(obj["statement"]).strip()
            if not _THEOREM.search(statement):
                # The model put imports/prose in "statement": recover the actual theorem
                # signature from the skeleton so the spec-diff and premise query stay sane.
                statement = _statement_of(skeleton, statement)
            return Plan(statement=statement,
                        sketch=str(obj.get("sketch", "")).strip(),
                        skeleton=skeleton,
                        hints=list(hints) if isinstance(hints, list) else [str(hints)])
        except Exception as exc:
            _warn("planner", exc)
            return planner_mod.stub(claim)

    def formalize(self, plan: Plan, premises: Optional[List] = None) -> str:
        prompt = ("STATEMENT SPEC (use verbatim, do not weaken):\n"
                  f"{plan.statement}\n\nINFORMAL SKETCH:\n{plan.sketch}\n\n"
                  f"HAVE-SKELETON:\n{plan.skeleton}\n\nRETRIEVED MATHLIB PREMISES:\n"
                  f"{_premise_block(premises)}\n\n"
                  "Emit ONLY the full Lean 4 source (imports + the exact statement + a REAL "
                  "proof attempt — no bare `:= by sorry`; at most a localized "
                  "`have … := by sorry` for a sub-step that genuinely resists).")
        try:
            raw = self._run_text(self._formalizer, prompt)
            source = extract_lean(raw)
            if not _statement_of(source):
                raise ValueError(f"formalizer produced no theorem: {raw[:200]!r}")
            return _safe_theorem_name(_ensure_import(source))
        except Exception as exc:
            _warn("formalizer", exc)
            return formalizer_mod.stub(plan, premises)

    def quick_candidates(self, target: Sorry, premises: Optional[List],
                         tactic_suggestion: Optional[str]) -> List[str]:
        # Phase 1 is deterministic even on the live team: the orchestrator compiles these free
        # heuristics first and only pays a Gemini call when they leave the hole open.
        return repair_mod.candidate_tactics(target, premises, tactic_suggestion)

    def repair_candidates(self, target: Sorry, premises: Optional[List],
                          tactic_suggestion: Optional[str], source: str,
                          failed: Optional[List[str]] = None) -> List[str]:
        # The orchestrator's best-of-N is the selector; the LLM only proposes. We union the
        # model's suggestions (first) with the deterministic heuristic so a bad LLM reply
        # never *removes* a known-good tactic.
        skip = set(failed or [])
        heuristic = [t for t in repair_mod.candidate_tactics(target, premises, tactic_suggestion)
                     if t not in skip]
        # Progressive disclosure: inject ONLY the tactic-pattern skill cards whose triggers fire
        # for this goal state (omega / divisibility / coprimality …), so the repair agent gets
        # targeted, worked-example guidance without bloating every prompt.
        cards = skills.relevant_skills(target.goal_state or "", limit=2)
        skill_block = ("\n\nRELEVANT TACTIC SKILLS (matched to this goal):\n"
                       + "\n\n".join(cards.values())) if cards else ""
        # Failure memory: what best-of-N already compiled and rejected for THIS goal, so the
        # model searches new tactic families instead of re-proposing `omega` every iteration.
        failed_block = ("\n\nPREVIOUSLY TRIED ON THIS GOAL (each one compiled and FAILED — do "
                        "not repropose these or trivial variants):\n"
                        + "\n".join(f"- {t}" for t in (failed or [])[:12])) if failed else ""
        prompt = (f"CURRENT LEAN SOURCE:\n{source}\n\nOPEN GOAL STATE:\n"
                  f"{target.goal_state or '(none given)'}\n\nRETRIEVED PREMISES:\n"
                  f"{_premise_block(premises)}\n\nAUTOMATED SUGGESTION: "
                  f"{tactic_suggestion or '(none)'}{skill_block}{failed_block}\n\n"
                  "Propose EXACTLY 3 closing tactics for THIS ONE goal as a JSON list of "
                  "strings, most-likely first, each from a DIFFERENT tactic family. Hintless "
                  "closers (omega/decide/simp/aesop/norm_num, bare nlinarith/linarith) were "
                  "already tried automatically — supply HINTED variants and lemma applications, "
                  'e.g. ["nlinarith [sq_nonneg (a-b), mul_pos ha hb]", '
                  '"exact Nat.dvd_sub\' h1 h2", "simp [Finset.sum_range_succ]"]. '
                  "Your reply is machine-parsed: output ONLY the JSON list — no prose, no "
                  "fences, never a full file.")
        llm: List[str] = []
        try:
            raw = self._run_text(self._repair, prompt,
                                 timeout_s=self.settings.repair_call_timeout_s)
            lean = extract_lean(raw)
            if _THEOREM.search(lean) and ":=" in lean:
                # The model answered with a WHOLE patched file (despite the JSON-list ask).
                # Its individual lines are file scaffolding, not tactics — offer the file
                # itself as one best-of-N candidate and let the oracle score it.
                llm = [repair_mod.FULL_SOURCE + _ensure_import(lean)]
            else:
                llm = _parse_tactic_list(raw)
        except Exception as exc:
            _warn("repair", exc)
        out, seen = [], set()
        for t in llm + heuristic:
            t = t.strip()
            if t and t not in seen and t not in skip:
                seen.add(t)
                out.append(t)
        return out

    def subproof(self, target: Sorry, premises: Optional[List], source: str,
                 failed: Optional[List[str]] = None) -> str:
        """Recursive hole-filling: a MULTI-STEP tactic block for one stubborn goal.

        Best-of-N splices a single atomic tactic per hole; a `have … := by sorry` that needs
        several steps (`intro`/`obtain`/`have`/`calc` then a closer) can never close that way.
        Here the model writes a short structured block for exactly this goal — `sorry` is allowed
        for a still-harder sub-leaf, which the orchestrator then recurses into (bounded depth)."""
        cards = skills.relevant_skills(target.goal_state or "", limit=2)
        skill_block = ("\n\nRELEVANT TACTIC SKILLS (matched to this goal):\n"
                       + "\n\n".join(cards.values())) if cards else ""
        failed_block = ("\n\nPREVIOUSLY REJECTED SUB-PROOFS FOR THIS GOAL (each one compiled "
                        "and FAILED — renaming hypotheses does not help; take a genuinely "
                        "different approach):\n"
                        + "\n---\n".join((failed or [])[-3:])) if failed else ""
        prompt = (f"CURRENT LEAN SOURCE:\n{source}\n\nSTUBBORN GOAL "
                  f"(no single tactic closes it — write a multi-step proof):\n"
                  f"{target.goal_state or '(none given)'}\n\nRETRIEVED PREMISES:\n"
                  f"{_premise_block(premises)}{skill_block}{failed_block}\n\n"
                  "Write a SHORT multi-step Lean 4 tactic block (AT MOST 10 lines) that proves "
                  "THIS ONE goal. Use `intro`/`obtain`/`refine`/`have`/`calc` to break it down; "
                  "every `have` step must end with its own closer (`:= by positivity`), never a "
                  "bare statement. Output ONLY the tactic block that replaces `sorry` (no theorem "
                  "header, no imports, no ``` fences, no prose). You MAY leave `sorry` ONLY for a "
                  "sub-goal STRICTLY SIMPLER than the goal above — the loop recurses into it and "
                  "discards non-progress.")
        try:
            raw = self._run_text(self._repair, prompt,
                                 timeout_s=self.settings.repair_call_timeout_s)
            return _tactic_block(raw)
        except Exception as exc:
            _warn("subproof", exc)
            return ""

    def verify(self, claim: str, statement: str, source: str) -> VerifierResult:
        prompt = (f"ORIGINAL NL CLAIM:\n{claim}\n\nPLANNER SPEC:\n{statement}\n\n"
                  f"FINAL COMPILED SOURCE:\n{source}\n\n"
                  "Output ONLY the JSON verdict "
                  "(keys: passed, back_translation, reason, corrected_spec).")
        try:
            raw = self._run_text(self._verifier, prompt)
            obj = extract_json(raw)
            if obj is None or "passed" not in obj:
                raise ValueError(f"verifier returned no usable JSON: {raw[:200]!r}")
            verdict = VerifierResult(
                passed=bool(obj.get("passed")),
                back_translation=str(obj.get("back_translation", "")).strip(),
                reason=str(obj.get("reason", "")).strip(),
                corrected_spec=(obj.get("corrected_spec") or None))
            # Independent deterministic guard: a structural spec-diff (no LLM) overrides a
            # too-lenient model "pass", so statement drift can't slip through self-judgment.
            drift = verifier_mod.deterministic_drift(statement, source)
            if drift and verdict.passed:
                return VerifierResult(False, verdict.back_translation,
                                      f"deterministic spec-diff overrides LLM pass: {drift}",
                                      corrected_spec=statement)
            return verdict
        except Exception as exc:
            _warn("verifier", exc)
            return verifier_mod.stub(claim, statement, source)


# A reply line that is Lean FILE scaffolding, not a tactic. When the repair agent answers with a
# whole source file instead of a JSON list, the line-per-tactic last resort must NOT mine these
# into candidates — a stray `import Mathlib` header once became a "tactic" and, spliced in place of
# the sorry against the rubber-stamping mock backend, was reported as a (false) close.
_NON_TACTIC = re.compile(
    r"^\s*(import|open|namespace|section|end|variable|universe|set_option|"
    r"theorem|lemma|example|def|abbrev|instance|structure|class|inductive|#|/-|--|```)\b")

# English PROSE masquerading as a tactic. When the model wraps its reply in commentary
# ("An elegant way to close this goal is …", "Here is the corrected source:"), the
# line-per-tactic last resort must not splice those sentences into the proof. Conservative:
# a sentence-ish start, a trailing ':'/'.', or explanation phrasing — real tactics
# (`nlinarith [sq_nonneg (a-b)]`, `rw [Finset.sum_range_succ]`) match none of these.
_PROSE_LINE = re.compile(
    r"(?i)(?:[.:]\s*$"
    r"|^(?:here|an|a|the|this|one|note|we|you|it|to|elegant|finally)\s"
    r"|\b(?:way to|is to|should|could|need to|as follows|in order to)\b)")


def _clean_tactics(items) -> List[str]:
    out = []
    for x in items:
        s = str(x).strip().strip("`").strip()
        if not s or _NON_TACTIC.match(s):
            continue
        if s.lower() in ("lean", "lean4") or _PROSE_LINE.search(s):
            continue
        out.append(s)
    return out


def _parse_tactic_list(text: str) -> List[str]:
    body = strip_fences(text)
    try:
        arr = json.loads(body)
        if isinstance(arr, list):
            return _clean_tactics(arr)
    except Exception:
        pass
    m = re.search(r"\[.*\]", body, re.DOTALL)
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                return _clean_tactics(arr)
        except Exception:
            pass
    # Last resort: line-per-tactic — but never mine a full Lean file's scaffolding
    # (import/open/theorem/…) into a bogus "tactic".
    return _clean_tactics(ln.strip(" -*\t") for ln in body.splitlines())[:6]


def _tactic_block(text: str) -> str:
    """Parse a multi-step sub-proof block out of the repair model's reply for `subproof`.

    Unlike `_parse_tactic_list` (a JSON list of atomic tactics) this keeps a *contiguous block*
    of tactic lines — indentation is re-applied at splice time by `repair.apply`. Strips fences,
    a stray leading `by`, and any file scaffolding (import/open/theorem/…) the model prepends,
    but KEEPS `sorry` leaves so the orchestrator can recurse into them."""
    block = extract_lean(text)
    if _THEOREM.search(block) and ":=" in block:
        # A whole file, not a tactic block: mining its body lines out of their declarations
        # yields an incoherent splice. Treat as no usable sub-proof (the atomic best stands).
        return ""
    lines: List[str] = []
    for ln in block.splitlines():
        s = ln.strip()
        if not lines and (s == "by" or s == ""):   # drop a leading `by`/blank preamble
            continue
        if _NON_TACTIC.match(ln):                   # never carry import/theorem/fence scaffolding
            continue
        lines.append(ln.rstrip())
    out = "\n".join(lines).strip()
    return re.sub(r"^by\b\s*", "", out)             # `by tac…` -> `tac…` (we splice into an existing `by`)


def _run_async(coro):
    """Await `coro` to completion, tolerant of an already-running event loop.

    The CLI / eval call from a plain thread (no loop) -> `asyncio.run`. The Streamlit UI (and
    Jupyter) may already be running an event loop in the script thread, where `asyncio.run`
    raises 'cannot be called from a running event loop'; there we run the coroutine to
    completion on a private loop in a short-lived worker thread, so the live agents work
    unchanged under the UI. Exceptions propagate to the calling thread."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)            # the normal path: no loop here
    import threading
    box: dict = {}

    def _worker() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:        # re-raise in the caller, don't swallow
            box["error"] = exc

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box.get("value", "")


def _warn(stage: str, exc: Exception) -> None:
    import sys
    print(f"[leanscribe] live {stage} agent failed ({exc!r}); using offline stub for this step.",
          file=sys.stderr)


def make_team(settings: Settings, backend=None) -> AgentTeam:
    """Pick the team. `LEANSCRIBE_AGENTS=live` drives Gemini; anything else stays offline."""
    if settings.agents == "live":
        return LiveTeam(settings, backend)
    return StubTeam()
