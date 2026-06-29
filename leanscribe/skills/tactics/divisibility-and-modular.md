name: divisibility-and-modular
triggers: ∣, dvd, %, mod, zmod, divides, congru

# Divisibility & modular arithmetic

**When to use.** The goal mentions `a ∣ b`, `%`, or `ZMod n`. Elementary number-theory
claims (e.g. `6 ∣ n^3 - n`) usually reduce to a finite modular check or to `omega` after
unfolding the divisibility.

**Tactics, in order of preference.**
1. `decide` — when the statement is a *decidable* finite check (small `ZMod`).
2. `omega` — after `Nat.dvd`/`Int.dvd` is turned into an equation `b = a * k`.
3. Retrieved lemmas — `Nat.dvd_sub'`, `Int.emod_emod_of_dvd`, `ZMod.natCast_self`,
   `Nat.Coprime` family. Query `search_premises` with the goal state.

**Example (mod-6 case split).**
```lean
example (n : ℕ) : 6 ∣ n^3 - n := by
  have : ∀ m : ZMod 6, m^3 - m = 0 := by decide
  -- transport back to ℕ via ZMod.natCast and divisibility ↔ (· : ZMod 6) = 0
  sorry
```

**If it fails.** Case-split on `n % 6` with `omega`/`interval_cases`, or look for a direct
Mathlib lemma.
