name: omega-linear-arith
triggers: omega, ≤, <, ≥, >, +, -, *, nat, int, linear

# omega — linear arithmetic over ℕ / ℤ

**When to use.** The goal is a linear (in)equality or a system of them over `Nat`/`Int`:
sums, differences, `≤`/`<`, congruence-free divisibility-by-constant after `Nat.dvd`
unfolding. `omega` is a complete decision procedure here — reach for it first.

**Tactic.** `omega`

**Examples.**
```lean
example (n : ℕ) : n ≤ n + 3 := by omega
example (a b : ℤ) (h : a + 1 = b) : b - a = 1 := by omega
```

**If it fails.** The goal is probably non-linear (products of variables) or needs a lemma
first; fall back to `nlinarith`, `norm_num`, or a retrieved Mathlib lemma.
