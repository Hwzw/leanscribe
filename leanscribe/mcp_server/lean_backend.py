"""The Lean oracle, behind one interface with two implementations.

    LeanBackend          abstract: compile() and run_tactic()
    MockLeanBackend      deterministic in-process FAKE oracle — no Lean/Mathlib needed.
                         Lets the entire agent stack be built and tested first.
    RealLeanBackend      a WARM Lean REPL session (imports loaded ONCE) via LeanInteract.
                         This is the single most important perf choice: cold
                         `lake env lean` per attempt would make on-camera latency and
                         best-of-N unaffordable.

`get_backend()` picks one from settings and degrades gracefully.
"""
from __future__ import annotations

import re
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from typing import Dict, List, Optional

from ..config import SETTINGS, Settings
from .diagnostics import CompileResult, Diagnostic, Sorry

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/-.*?-/", re.DOTALL)


def _strip_comments(src: str) -> str:
    return _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub("", src))


class _CompileCache:
    """A bounded LRU over compile() results, keyed by the exact source string.

    Soundness: the warm Mathlib env is constant for the REPL process's lifetime (and identical
    after any re-warm), so a source's CompileResult is a *pure function* of the source. The
    best-of-N selector and the re-formalize loop routinely re-present a source they have already
    compiled (and run_tactic recompiles the source it was handed) — memoizing turns each of
    those into a free hit instead of a fresh elaboration. Results are read-only to every caller,
    so sharing one object across hits is safe.
    """

    def __init__(self, maxsize: int = 512, enabled: bool = True) -> None:
        self.maxsize = max(0, int(maxsize))
        self.enabled = bool(enabled) and self.maxsize > 0
        self._d: "OrderedDict[str, CompileResult]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, source: str) -> Optional[CompileResult]:
        if not self.enabled:
            return None
        hit = self._d.get(source)
        if hit is None:
            self.misses += 1
            return None
        self._d.move_to_end(source)
        self.hits += 1
        return hit

    def put(self, source: str, result: CompileResult) -> None:
        if not self.enabled:
            return
        self._d[source] = result
        self._d.move_to_end(source)
        while len(self._d) > self.maxsize:
            self._d.popitem(last=False)


class LeanBackend(ABC):
    """The trust boundary. Implementations must never let model output bypass the kernel."""

    @abstractmethod
    def compile(self, source: str) -> CompileResult:
        """Elaborate `source` and return structured diagnostics + open sorries."""

    @abstractmethod
    def run_tactic(self, source: str, goal_pos: Dict[str, int]) -> Dict[str, object]:
        """Best-effort automated tactic at `goal_pos` (exact?/apply?/omega/decide/hammer)."""

    def close(self) -> None:  # pragma: no cover - lifecycle hook
        pass


class MockLeanBackend(LeanBackend):
    """A deterministic, dependency-free stand-in for Lean.

    It is NOT a prover — it models just enough of the oracle's *contract* to develop the
    agents against: a proof with `sorry`/`admit` compiles-but-is-unverified; an explicit
    `__MOCK_ERROR__` marker yields a type error with a goal state; an empty `by` block
    yields `unsolved goals`; anything else is accepted. Swap in RealLeanBackend for truth.
    """

    _ARITH = re.compile(r"[≤<≥>]|∣|dvd|Nat\.|Int\.|ZMod|gcd|Coprime", re.IGNORECASE)

    def __init__(self, settings: Settings = SETTINGS) -> None:
        # Same memoization contract as the real backend (deterministic source -> result), so the
        # cache path is exercised offline and the mock-mode UI behaves like the real one.
        self._cache = _CompileCache(settings.compile_cache_size, settings.compile_cache)

    def compile(self, source: str) -> CompileResult:
        key = source or ""
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        result = self._compile_uncached(source)
        self._cache.put(key, result)
        return result

    def _compile_uncached(self, source: str) -> CompileResult:
        t0 = time.perf_counter()
        if not (source or "").strip():
            # Empty source must not silently "verify" — mirror the real backend's guard.
            return CompileResult(False, [Diagnostic("error", 0, 0,
                                 "empty source: no Lean code to compile")], env_id=0)
        body = _strip_comments(source)
        diags: List[Diagnostic] = []
        sorries: List[Sorry] = []

        for i, line in enumerate(body.splitlines(), start=1):
            if "__MOCK_ERROR__" in line:
                diags.append(Diagnostic("error", i, 0,
                                        "type mismatch (mock): __MOCK_ERROR__",
                                        goal_state="⊢ <mock goal>"))
            for kw in ("sorry", "admit"):
                col = line.find(kw)
                if col >= 0:
                    sorries.append(Sorry(i, col, goal_state="⊢ <mock open goal>",
                                         proof_state_id=len(sorries)))

        # `:= by` with nothing after it on the same logical block -> unsolved goals.
        if re.search(r":=\s*by\s*$", body.strip()) and not sorries:
            diags.append(Diagnostic("error", body.count("\n") + 1, 0,
                                    "unsolved goals (mock)", goal_state="⊢ <mock unsolved>"))

        ok = not any(d.severity == "error" for d in diags)
        elapsed = int((time.perf_counter() - t0) * 1000)
        return CompileResult(ok=ok, diagnostics=diags, sorries=sorries,
                             env_id=0, elapsed_ms=elapsed)

    def run_tactic(self, source: str, goal_pos: Dict[str, int]) -> Dict[str, object]:
        # Heuristic "hammer": pick a plausible closing tactic from the surrounding text.
        suggestion = "omega" if self._ARITH.search(source) else "exact?"
        return {"success": True, "tactic_suggestion": suggestion, "engine": "mock"}


def _li_pos(p) -> tuple:
    """(line, col) from a lean-interact position (dict after model_dump, object, or None)."""
    if not p:
        return (0, 0)
    if isinstance(p, dict):
        return (int(p.get("line", 0) or 0), int(p.get("column", p.get("col", 0)) or 0))
    return (int(getattr(p, "line", 0) or 0), int(getattr(p, "column", 0) or 0))


def _norm_severity(s) -> str:
    s = str(s).lower()
    return "error" if "error" in s else "warning" if "warn" in s else "info"


def _goal_from_message(data: str) -> Optional[str]:
    """Recover the goal state Lean embeds in an ERROR body so repair can target the ACTUAL goal
    instead of falling back to the whole claim. `unsolved goals` prints the local context + the
    `⊢ …` goal; `type mismatch` / `application type mismatch` carry a `⊢` too. Keep the goal block
    (everything after an `unsolved goals` label, else from the first `⊢`). None when there is no
    `⊢`. This is what turns an error diagnostic into a usable `first_open_goals()` repair target —
    without it, a tactic that leaves 'unsolved goals' (an error, not a sorry) gives repair nothing
    to condition on, and the loop falls back to re-attacking the whole claim blind."""
    text = (data or "").strip()
    if "⊢" not in text:
        return None
    if text.lower().startswith("unsolved goals"):
        block = text.split("\n", 1)[1].strip() if "\n" in text else text
        return block[:4000] or None
    idx = text.find("⊢")
    return text[idx:].strip()[:4000] or None


def _from_lean_interact(resp, elapsed_ms: int) -> CompileResult:
    """Adapt a lean-interact response to our CompileResult.

    Verified field map (lean-interact 0.11.4):
      CommandResponse{messages, sorries, env} ·
      Message{start_pos, severity, data} · Sorry{start_pos, goal, proof_state} ·
      LeanError{message}.
    Tolerant of dict-vs-object and minor key drift so a version bump degrades, not crashes.
    """
    # A LeanError (REPL crash / parse failure) has `message` but no `messages`.
    if hasattr(resp, "message") and not hasattr(resp, "messages"):
        return CompileResult(False, [Diagnostic("error", 0, 0, str(resp.message))],
                             elapsed_ms=elapsed_ms)
    raw = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)

    diags = []
    for m in raw.get("messages") or []:
        line, col = _li_pos(m.get("start_pos") or m.get("pos"))
        data = str(m.get("data", "")).strip()
        # Attach the goal state Lean prints inside an error body (e.g. `unsolved goals`), so
        # `first_open_goals()` can hand repair the REAL goal — not the whole claim — to work on.
        diags.append(Diagnostic(_norm_severity(m.get("severity", "error")),
                                line, col, data, goal_state=_goal_from_message(data)))
    sorries = []
    for s in raw.get("sorries") or []:
        line, col = _li_pos(s.get("start_pos") or s.get("pos"))
        sorries.append(Sorry(line, col, str(s.get("goal", "")).strip(),
                             proof_state_id=s.get("proof_state", s.get("proofState"))))
    ok = not any(d.severity == "error" for d in diags)
    return CompileResult(ok=ok, diagnostics=diags, sorries=sorries,
                         env_id=raw.get("env"), elapsed_ms=elapsed_ms)


_IMPORT_LINE = re.compile(r"^\s*import\s+(\S+)")
_TRY_THIS = re.compile(r"Try this:\s*(.+)", re.DOTALL)
# the REPL prefixes a `Try this:` suggestion with a `[apply]`/`[exact]` source marker
_LEAD_MARKER = re.compile(r"^\[[^\]]*\]\s*")
# cheap -> expensive: stop at the FIRST tactic that closes the goal. This is the deterministic
# hammer (no hint arguments), so it stays cheap-first and bounded — `ring`/`linarith` widen it to
# competition algebra/linear-arithmetic goals while still failing fast on a goal they don't fit.
# The hint-bearing heavy closers a Putnam goal needs (`nlinarith [sq_nonneg ..]`, `positivity`,
# `gcongr`, `polyrith`) are proposed by the LLM repair agent / candidate_tactics, not probed blind.
# `aesop` is Mathlib's strongest hint-less general closer — it goes LAST (tried only after every
# cheaper tactic fails, bounded by the per-probe timeout) so it costs nothing on easy goals.
_PROBE_TACTICS = ("omega", "decide", "norm_num", "ring", "linarith", "simp", "exact?", "apply?",
                  "aesop")


def _split_leading_imports(src: str) -> tuple:
    """Blank out the contiguous leading `import` block.

    Returns (body, saw_import, all_mathlib). Each leading `import` line is replaced by an
    empty line — NOT removed — so every later line keeps its original number (the REPL's
    sorry positions then line up with the source the caller passed). `open`/`set_option`
    end the leading region and are preserved (they are not imports). `all_mathlib` is True
    iff every stripped import is in the Mathlib family, i.e. already provided by the warm
    base env; False means a non-Mathlib import is present and the caller must elaborate in a
    FRESH env (where the imports are still needed) rather than silently drop a dependency.
    """
    out: List[str] = []
    in_head = True
    saw_import = False
    all_mathlib = True
    for line in src.splitlines():
        if in_head:
            m = _IMPORT_LINE.match(line)
            if m:
                saw_import = True
                mod = m.group(1)
                if not (mod == "Mathlib" or mod.startswith("Mathlib.")):
                    all_mathlib = False
                out.append("")            # preserve line numbers
                continue
            # first non-blank, non-comment, non-import line closes the leading region
            if line.strip() and not line.lstrip().startswith("--"):
                in_head = False
        out.append(line)
    return "\n".join(out), saw_import, all_mathlib


def _msg_field(m, key: str) -> str:
    return str((m.get(key) if isinstance(m, dict) else getattr(m, key, "")) or "")


def _parse_try_this(messages) -> Optional[str]:
    """Recover the concrete term `exact?`/`apply?` suggests. The REPL phrases it as
    `Try this:\\n  [apply] exact <term>` — we drop the `[apply]`/`[exact]` source marker and
    keep the splice-able tactic (`exact <term>`)."""
    for m in messages or []:
        hit = _TRY_THIS.search(_msg_field(m, "data"))
        if hit:
            first = hit.group(1).strip().splitlines()[0].strip()
            return _LEAD_MARKER.sub("", first).strip() or None
    return None


def _pick_target(sorries: List[Sorry], goal_pos: Optional[Dict[str, int]]) -> Optional[Sorry]:
    """Resolve `goal_pos` (a hint) to one open sorry. One sorry -> use it; otherwise the
    sorry on the given line, else the nearest at/after it, else the first."""
    if not sorries:
        return None
    if len(sorries) == 1:
        return sorries[0]
    line = int((goal_pos or {}).get("line", 0) or 0)
    exact = [s for s in sorries if s.line == line]
    if exact:
        return exact[0]
    after = sorted((s for s in sorries if s.line >= line), key=lambda s: s.line)
    return after[0] if after else sorries[0]


class RealLeanBackend(LeanBackend):
    """Warm Lean REPL via LeanInteract -> leanprover-community/repl.

    API verified against lean-interact 0.11.4 (2026-06-25). The lazy imports keep the
    package importable without Lean tooling; all version-specific surface is isolated here
    and in `_from_lean_interact`.
    """

    def __init__(self, settings: Settings = SETTINGS) -> None:
        from lean_interact import (Command, LeanREPLConfig,  # type: ignore
                                   LeanServer, LocalProject, ProofStep)
        from lean_interact.interface import LeanError  # type: ignore

        self._Command, self._ProofStep, self._LeanError = Command, ProofStep, LeanError
        self._timeout = settings.compile_timeout_s
        # Cold Mathlib loads (oleans evicted from page cache) can take ~9min; give warm-up its
        # own generous, configurable budget rather than the tight per-compile timeout.
        self._warm_timeout = max(settings.compile_timeout_s, settings.warm_timeout_s)
        # LocalProject points the REPL at our ./lean lakefile (Mathlib dependency).
        self._config = LeanREPLConfig(project=LocalProject(directory=settings.lean_project))
        # Plain LeanServer, NOT AutoLeanServer: we need a persistent REPL whose env ids and
        # proof states stay valid across calls. AutoLeanServer's auto-restart / session cache
        # makes proof states from a warm-env command unaddressable by ProofStep ("Unknown
        # proof state"), which would break run_tactic's tactic-mode probing.
        self._server = LeanServer(self._config)
        self._base_env = None
        self._restarts = 0
        # Memoize compiles: best-of-N / re-formalize routinely revisit a source, and run_tactic
        # recompiles the source it is handed — all free hits against the constant Mathlib env.
        self._cache = _CompileCache(settings.compile_cache_size, settings.compile_cache)
        self._warm()

    def _warm(self) -> None:
        """Load Mathlib ONCE into a base env reused by every later compile and ProofStep.

        With LeanServer the returned env id stays valid for the REPL process's lifetime, so
        compiles are cheap and the proof states they yield are addressable by run_tactic. The
        warm import gets its own generous timeout, and a TimeoutError here is RAISED (not
        swallowed) so a slow warm can never be mistaken for an unavailable backend and
        silently downgraded to the mock.
        """
        try:
            warm = self._server.run(self._Command(cmd="import Mathlib"),
                                    timeout=self._warm_timeout)
        except TimeoutError as exc:
            raise RuntimeError(
                f"Lean REPL timed out warming Mathlib after {self._warm_timeout:.0f}s "
                "(oleans likely loading cold from disk); raise LEANSCRIBE_WARM_TIMEOUT_S, or "
                "pre-warm the page cache (cd lean && lake env lean <file importing Mathlib>).") from exc
        if isinstance(warm, self._LeanError):
            raise RuntimeError(f"Lean REPL failed to warm Mathlib: {warm.message}")
        self._base_env = getattr(warm, "env", None)

    # --- self-healing -------------------------------------------------------------
    # A plain LeanServer does NOT auto-restart, so a single crashing compile (a pathological
    # model-written source, an OOM, a timeout that kills the process) would otherwise leave the
    # REPL dead and doom every later call ("The Lean server is not running."). Detect a dead
    # server and restart + re-warm, bounded, so one bad proof can't sink a whole run.
    _MAX_RESTARTS = 5
    _DEAD = (ChildProcessError, BrokenPipeError, EOFError, ConnectionError)

    def _restart(self) -> None:
        if self._restarts >= self._MAX_RESTARTS:
            raise RuntimeError(
                f"Lean REPL died and exceeded {self._MAX_RESTARTS} restarts; giving up.")
        self._restarts += 1
        try:
            self._server.restart()
        except Exception:
            try:
                self._server.start()
            except Exception:
                pass
        self._base_env = None
        self._warm()   # re-import Mathlib; refresh self._base_env for the new process

    def _run(self, request, timeout):
        """Run a request, healing a dead REPL once and retrying. Idempotent requests only
        (compile Command); TimeoutError propagates to the caller's structured handler, and the
        next call's liveness check restarts the server if the timeout killed it."""
        try:
            if not self._server.is_alive():
                self._restart()
        except Exception:
            self._restart()
        try:
            return self._server.run(request, timeout=timeout)
        except TimeoutError:
            raise
        except self._DEAD:
            self._restart()
            return self._server.run(request, timeout=timeout)

    def compile(self, source: str) -> CompileResult:
        # Free hit when best-of-N / re-formalize (or run_tactic's internal recompile) revisits a
        # source already elaborated against this constant Mathlib env. Keyed on the raw source.
        key = source or ""
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        result = self._compile_uncached(source)
        self._cache.put(key, result)
        return result

    def _compile_uncached(self, source: str) -> CompileResult:
        t0 = time.perf_counter()
        # Untrusted input: a live agent can call this tool with empty/whitespace source. An
        # empty REPL Command fails pydantic validation and would crash the backend, so return
        # a structured diagnostic instead — the loop (and the calling agent) gets feedback.
        if not (source or "").strip():
            return CompileResult(False, [Diagnostic("error", 0, 0,
                                 "empty source: no Lean code to compile")])
        body, saw_import, all_mathlib = _split_leading_imports(source)
        if saw_import and not all_mathlib:
            # A non-Mathlib import the base env can't supply: elaborate cold, imports intact.
            cmd, env = source, None
        else:
            # Mathlib (or no) imports: run against the warm env with Mathlib already loaded.
            cmd, env = body, self._base_env
        if not (cmd or "").strip():
            # Imports-only source (everything blanked against the warm env): nothing to elaborate.
            return CompileResult(False, [Diagnostic("error", 0, 0,
                                 "no declarations to compile (only imports)")])
        try:
            resp = self._run(self._Command(cmd=cmd, env=env), timeout=self._timeout)
        except TimeoutError:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return CompileResult(False, [Diagnostic("error", 0, 0,
                                 f"compile timed out after {self._timeout}s")],
                                 elapsed_ms=elapsed)
        return _from_lean_interact(resp, int((time.perf_counter() - t0) * 1000))

    def run_tactic(self, source: str, goal_pos: Dict[str, int]) -> Dict[str, object]:
        """Drive tactic-mode proofStates: locate the target sorry, then try closing tactics
        against its proofState via ProofStep until one finishes the goal."""
        res = self.compile(source)
        target = _pick_target(res.sorries, goal_pos)
        if target is None or target.proof_state_id is None:
            return {"success": False, "tactic_suggestion": None, "engine": "lean-repl",
                    "goals": []}

        last_goals: List[str] = []
        for tactic in _PROBE_TACTICS:
            try:
                r = self._server.run(
                    self._ProofStep(tactic=tactic, proof_state=target.proof_state_id),
                    timeout=min(self._timeout, 10.0))
            except TimeoutError:
                continue
            except self._DEAD:
                # A tactic crashed the REPL: the target proofState is gone with the old
                # process. Heal for later calls and stop probing this (now invalid) state.
                self._restart()
                break
            if isinstance(r, self._LeanError):       # bad tactic at the REPL level
                continue
            status = str(getattr(r, "proof_status", "") or "")
            goals = list(getattr(r, "goals", None) or [])
            msgs = getattr(r, "messages", None) or []
            errored = status.startswith("Error") or any(
                "error" in _msg_field(m, "severity").lower() for m in msgs)
            if status == "Completed" or (not goals and not errored):
                suggestion = tactic
                if tactic in ("exact?", "apply?"):
                    suggestion = _parse_try_this(msgs) or tactic
                return {"success": True, "tactic_suggestion": suggestion,
                        "engine": "lean-repl", "goals": [],
                        "proof_status": status or "Completed"}
            last_goals = goals or last_goals
        return {"success": False, "tactic_suggestion": None, "engine": "lean-repl",
                "goals": last_goals}

    def close(self) -> None:  # pragma: no cover
        try:
            self._server.kill()
        except Exception:
            pass


def get_backend(settings: Settings = SETTINGS) -> LeanBackend:
    """Factory. `real` warms a Lean REPL; on failure it falls back to mock unless strict."""
    if settings.backend == "real":
        try:
            return RealLeanBackend(settings)
        except Exception as exc:  # ImportError, REPL build failure, etc.
            if settings.backend_strict:
                raise
            import sys
            print(f"[leanscribe] real backend unavailable ({exc!r}); using mock.",
                  file=sys.stderr)
    return MockLeanBackend()
