name: coprimality-and-primes
triggers: coprime, gcd, prime, ∣, irrational

# Coprimality & primes

**When to use.** Goals about `Nat.Coprime`, `gcd`, `Nat.Prime`, or classic results
(infinitude of primes, irrationality from prime factorization).

**Key Mathlib lemmas (retrieve, don't invent).**
- `Nat.Coprime.pow`, `Nat.Coprime.mul_right`, `Nat.coprime_primes`
- `Nat.exists_infinite_primes` — `∀ n, ∃ p, n ≤ p ∧ p.Prime` (infinitude of primes)
- `Nat.Prime.irrational_sqrt`, `irrational_sqrt_two`
- `Nat.Coprime` ↔ `Nat.gcd _ _ = 1`

**Example.**
```lean
example : ∀ n : ℕ, ∃ p, n ≤ p ∧ Nat.Prime p := Nat.exists_infinite_primes
```

**Pattern.** Most of these close by `exact <lemma>` or `apply <lemma>` once the right
premise is retrieved — which is exactly what `search_premises` is for. Prefer one precise
lemma over a `simp` soup.
