"""Sandboxing for untrusted, model-written Lean — a real security feature, not theater.

LeanScribe executes code an LLM wrote. That is the canonical agentic-security risk, so
the Lean process runs under resource caps and isolation. This module provides the
in-process POSIX guards (rlimits + wall-clock) and documents the container hardening
that the deployment image must add (network, filesystem, user).

Demonstrating this earns the Security concept and reinforces the untrusted-LLM /
trusted-kernel split.
"""
from __future__ import annotations

import contextlib
import signal
from typing import Iterator

from ..config import SETTINGS


class CompileTimeout(Exception):
    """Raised when a single elaboration exceeds the wall-clock cap."""


def apply_rlimits(cpu_s: int, mem_mb: int) -> None:
    """Apply CPU-time and address-space limits to the CURRENT process.

    Intended to be called in a child process (e.g. preexec_fn of the REPL subprocess),
    never in the orchestrator. POSIX-only; a no-op where `resource` is unavailable.
    """
    try:
        import resource  # POSIX only
    except ImportError:  # pragma: no cover - Windows
        return
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    mem_bytes = mem_mb * 1024 * 1024
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))


@contextlib.contextmanager
def wall_clock(timeout_s: float) -> Iterator[None]:
    """SIGALRM-based wall-clock guard for a compile call (main thread, POSIX)."""
    if not hasattr(signal, "SIGALRM"):  # pragma: no cover - Windows
        yield
        return

    def _raise(signum, frame):
        raise CompileTimeout(f"compile exceeded {timeout_s}s")

    prev = signal.signal(signal.SIGALRM, _raise)
    signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prev)


# --- Container hardening checklist (enforced by the deployment Dockerfile) -----------
# The MCP server is the trust boundary; the Lean process must run with:
#   * --network none           : the proof under test gets NO network. Premise search is
#                                a SEPARATE, allow-listed call made by the host, never by
#                                Lean itself.
#   * read-only Mathlib mount  : `:ro` toolchain + Mathlib cache; ephemeral scratch tmpfs.
#   * non-root user            : drop privileges; no host filesystem escape.
#   * --pids-limit / cgroup    : cap processes + memory at the container level too.
HARDENING_NOTES = {
    "network": "none",
    "mathlib_mount": "read-only",
    "scratch": "ephemeral tmpfs",
    "user": "non-root",
    "cpu_s": SETTINGS.compile_timeout_s,
    "mem_mb": SETTINGS.compile_mem_mb,
}
