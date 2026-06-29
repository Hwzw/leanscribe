import Mathlib

/-!
# LeanScribe — Lean side

This module is imported ONCE into the warm REPL session at startup (so every later compile
skips the Mathlib import cost). It also holds a couple of kernel-checked sanity theorems:
if these build, the toolchain + Mathlib cache are wired correctly and the oracle is live.

The agent's actual targets live in `leanscribe/eval/demo_bank.py`; they are intentionally
NOT pre-proved here — proving them end-to-end from natural language is the whole point.
-/

/-- Sanity: a trivial linear-arithmetic fact the kernel accepts. -/
theorem leanscribe_sanity (n : ℕ) : n ≤ n + 1 := by omega

/-- Sanity: `decide` closes a decidable numeric goal. -/
theorem leanscribe_decide : (2 + 2 = 4) := by decide

/-- Sanity: commutativity of `+` on ℕ via `omega` (linear). -/
theorem leanscribe_add_comm (a b : ℕ) : a + b = b + a := by omega
