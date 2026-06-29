"""The tiered demo bank — the source of truth for evaluation and the live demo.

Tier A: rock-solid, famous, legible to non-mathematicians -> use these live on camera.
Tier B: works most of the time -> drives the success-rate statistic.
Tier C: honest near-misses -> show the graceful-failure path (integrity scores points).

Kept as plain Python (no YAML dependency) so it imports anywhere. Each entry pairs an NL
claim with the Lean statement we expect, so the verifier's spec-diff has a target and the
eval can check statement fidelity, not just "something compiled".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class DemoClaim:
    id: str
    claim: str
    tier: str            # "A" | "B" | "C"
    domain: str
    expected_statement: str = ""   # the Lean signature we intend to prove (spec-diff target)
    note: str = ""


DEMO_BANK: List[DemoClaim] = [
    # --- Tier A: live-demo safe ---------------------------------------------------
    DemoClaim("six_div_n3_minus_n", "For every natural number n, 6 divides n^3 - n.",
              "A", "divisibility",
              "theorem six_div (n : ℕ) : 6 ∣ n^3 - n"),
    DemoClaim("sqrt2_irrational", "The square root of 2 is irrational.",
              "A", "irrationality",
              "theorem sqrt2_irr : Irrational (Real.sqrt 2)"),
    DemoClaim("infinitude_primes", "There are infinitely many primes.",
              "A", "primes",
              "theorem inf_primes : ∀ n : ℕ, ∃ p, n ≤ p ∧ Nat.Prime p"),
    DemoClaim("gauss_sum", "The sum of the first n natural numbers is n*(n+1)/2.",
              "A", "sums",
              "theorem gauss (n : ℕ) : 2 * (∑ i in Finset.range (n+1), i) = n * (n+1)"),

    # --- Tier B: success-rate set -------------------------------------------------
    DemoClaim("even_plus_even", "The sum of two even numbers is even.",
              "B", "parity", "theorem even_add (a b : ℕ) (ha : Even a) (hb : Even b) : Even (a + b)"),
    DemoClaim("coprime_pow", "If m and n are coprime, then m^k and n are coprime.",
              "B", "coprimality",
              "theorem cop_pow {m n k : ℕ} (h : Nat.Coprime m n) : Nat.Coprime (m^k) n"),
    DemoClaim("two_div_n_sq_plus_n", "For every n, 2 divides n^2 + n.",
              "B", "divisibility", "theorem two_div (n : ℕ) : 2 ∣ n^2 + n"),
    DemoClaim("mod_self_zero", "For every n, n mod n is 0 in ZMod n.",
              "B", "modular", "theorem zmod_self (n : ℕ) : (n : ZMod n) = 0"),
    DemoClaim("le_succ", "Every natural number is at most its successor.",
              "B", "order", "theorem le_succ (n : ℕ) : n ≤ n + 1"),

    # --- Tier C: honest near-misses (expected to fail / need human help) ----------
    DemoClaim("dirichlet_small", "There are infinitely many primes congruent to 1 mod 4.",
              "C", "primes", note="Hard: needs a real argument; expected near-miss."),
    DemoClaim("bertrand", "For every n > 1 there is a prime between n and 2n.",
              "C", "primes", note="Bertrand's postulate; in Mathlib but nontrivial to wire."),
]


def by_tier(tier: str) -> List[DemoClaim]:
    return [d for d in DEMO_BANK if d.tier == tier]
