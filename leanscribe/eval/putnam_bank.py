"""Putnam-style competition bank — the breadth surface for "supports most Putnam problems".

An honest framing of what is achievable today: no system (AlphaProof-class research included)
*fully proves* most Putnam problems. What LeanScribe does reliably is **faithfully formalize
the statement** (the anti-drift verifier guarantees fidelity), **prove the tractable subset**,
and **gracefully localize `sorry`s** on the rest. These entries are exactly that spread.

Each entry is a real competition-style result with a HAND-VERIFIED, true, Mathlib-expressible
Lean statement (the `expected_statement` is the verifier's spec-diff target — it must be
correct). The tier is the *expected proof outcome*, not the statement difficulty:

  A — tractable: the oracle loop should close it (omega / nlinarith / a library lemma).
  B — borderline: needs best-of-N or the right hint term; lands sometimes.
  C — hard: statement-only is the win — expect a faithful spec + a localized `sorry`.

Reuses `DemoClaim` so the bank plugs into `run_eval` and the UI unchanged. The production
target is the public **PutnamBench** dataset (Tsoukalas et al.) — same shape, drop-in: point a
loader at it and these rows are replaced wholesale.
"""
from __future__ import annotations

from dataclasses import replace
from typing import List

from ..config import BUDGET, Budget
from .demo_bank import DemoClaim

PUTNAM_BANK: List[DemoClaim] = [
    # --- Tier A: tractable (the loop should close these) --------------------------
    DemoClaim("putnam_sum_odds",
              "The sum of the first n odd numbers equals n squared.",
              "A", "finite sums",
              "theorem putnam_sum_odds (n : ℕ) : ∑ i ∈ Finset.range n, (2 * i + 1) = n ^ 2",
              note="Induction / Finset.sum_range_succ; a clean warm-up."),
    DemoClaim("putnam_two_var_amgm",
              "For all real a and b, 2*a*b is at most a^2 + b^2.",
              "A", "inequalities",
              "theorem putnam_two_var_amgm (a b : ℝ) : 2 * a * b ≤ a ^ 2 + b ^ 2",
              note="The AM-GM square trick: nlinarith [sq_nonneg (a - b)]."),
    DemoClaim("putnam_abs_add",
              "For all real a and b, |a + b| ≤ |a| + |b|.",
              "A", "inequalities",
              "theorem putnam_abs_add (a b : ℝ) : |a + b| ≤ |a| + |b|",
              note="Triangle inequality; a single library lemma (abs_add)."),
    DemoClaim("putnam_lt_two_pow",
              "Every natural number n is strictly less than 2^n.",
              "A", "growth",
              "theorem putnam_lt_two_pow (n : ℕ) : n < 2 ^ n",
              note="Library lemma (Nat.lt_two_pow); exact? finds it."),

    # --- Tier B: borderline (best-of-N / the right hint) --------------------------
    DemoClaim("putnam_cauchy_schwarz",
              "For all reals a,b,c,d: (a*c + b*d)^2 ≤ (a^2 + b^2)*(c^2 + d^2).",
              "B", "inequalities",
              "theorem putnam_cauchy_schwarz (a b c d : ℝ) : "
              "(a * c + b * d) ^ 2 ≤ (a ^ 2 + b ^ 2) * (c ^ 2 + d ^ 2)",
              note="Cauchy–Schwarz in 2D: nlinarith [sq_nonneg (a*d - b*c)]."),
    DemoClaim("putnam_bernoulli",
              "For real x ≥ -1 and natural n, 1 + n*x ≤ (1 + x)^n.",
              "B", "inequalities",
              "theorem putnam_bernoulli (x : ℝ) (hx : -1 ≤ x) (n : ℕ) : "
              "1 + (n : ℝ) * x ≤ (1 + x) ^ n",
              note="Bernoulli's inequality; Mathlib one_add_mul_le_pow."),
    DemoClaim("putnam_sum_cubes",
              "The square of the sum 0..n-1 equals the sum of their cubes.",
              "B", "finite sums",
              "theorem putnam_sum_cubes (n : ℕ) : "
              "(∑ i ∈ Finset.range n, i) ^ 2 = ∑ i ∈ Finset.range n, i ^ 3",
              note="Nicomachus's identity; induction with Finset.sum_range_succ."),

    # --- Tier C: hard (a faithful statement + localized sorry is the win) ---------
    DemoClaim("putnam_irrational_sqrt2_add_sqrt3",
              "The number √2 + √3 is irrational.",
              "C", "irrationality",
              "theorem putnam_irrational_sqrt2_add_sqrt3 : Irrational (Real.sqrt 2 + Real.sqrt 3)",
              note="True but needs a real argument; expect statement-only."),
    DemoClaim("putnam_pigeonhole_mod5",
              "Among any 6 integers, two differ by a multiple of 5.",
              "C", "combinatorics",
              "theorem putnam_pigeonhole_mod5 (s : Finset ℤ) (h : 6 ≤ s.card) : "
              "∃ a ∈ s, ∃ b ∈ s, a ≠ b ∧ (5 : ℤ) ∣ (a - b)",
              note="Pigeonhole on residues mod 5; hard to auto-prove, clean to state."),
]


def budget_for_tier(tier: str, base: Budget = BUDGET) -> Budget:
    """Scale the run budget to the expected difficulty. Tractable problems run on the lean
    default (fast); harder tiers get more iterations / best-of-N / wall-clock so the loop has
    room to decompose — the efficiency default stays fast, only Putnam-hard opts into more."""
    t = (tier or "B").upper()
    if t == "A":
        return base
    if t == "B":
        return replace(base, max_iters=max(base.max_iters, 10),
                       best_of_n=max(base.best_of_n, 4),
                       wall_clock_s=max(base.wall_clock_s, 240.0))
    # C and anything unknown: the hard set — give the loop the most room.
    return replace(base, max_iters=max(base.max_iters, 12),
                   best_of_n=max(base.best_of_n, 5),
                   wall_clock_s=max(base.wall_clock_s, 300.0))


def by_tier(tier: str) -> List[DemoClaim]:
    return [d for d in PUTNAM_BANK if d.tier == tier]
