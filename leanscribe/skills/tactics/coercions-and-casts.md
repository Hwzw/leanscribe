name: coercions-and-casts
triggers: ↑, cast, push_cast, norm_cast, coe

# coercions & casts — ℕ / ℤ / ℚ / ℝ and the `↑` arrow

**When to use.** The goal or a hypothesis shows a coercion arrow `↑` (a `Nat.cast` / `Int.cast`),
e.g. `↑(k + 1)`, `↑k * x`, `(n : ℝ)`. The usual blocker: `↑(k + 1)` is **not** definitionally
`↑k + 1`, so `ring` / `linarith` / `nlinarith` stall until the casts are normalized. This bites
hardest right after `induction` on a `ℕ` variable inside a real/int goal (the `succ` case
introduces `↑(k + 1)`).

**Tactic.**
- `push_cast` — pushes casts toward the leaves: `↑(k + 1) → ↑k + 1`, `↑(a * b) → ↑a * ↑b`. Run it
  **first**, then close with `ring` / `linarith` / `nlinarith`.
- `norm_cast` — pulls casts out / removes them, often moving an `↑`-laden goal back to `ℕ`/`ℤ`
  where `omega` or a `Nat` lemma finishes. Use when the goal is "the same statement, just cast".
- `exact_mod_cast h` / `push_cast at h` — transport a hypothesis across a cast.
- Supporting lemmas: `Nat.cast_add`, `Nat.cast_mul`, `Nat.cast_succ`, `Nat.cast_pow`,
  `Nat.cast_le`, `Nat.cast_lt`, `Nat.cast_nonneg`.

**Examples.**
```lean
example (k : ℕ) (x : ℝ) : 1 + ↑(k + 1) * x = 1 + (↑k + 1) * x := by
  push_cast
  ring

example (a b : ℕ) (h : (a : ℤ) ≤ b) : a ≤ b := by
  exact_mod_cast h
```

**If it fails.** Normalize the casts first (`push_cast`, or `push_cast at h` on the hypothesis),
*then* apply your arithmetic tactic — do not expect `ring`/`nlinarith` to see through an
un-normalized `↑(…)`. If a whole goal is just a cast of a `ℕ`/`ℤ` fact, try `norm_cast` and finish
with `omega`.
