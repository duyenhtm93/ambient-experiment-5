# Web3 Developer Loop — Experiment #5
## "Design a contract that does not over-trust AI."

A Solana program that manages concentrated liquidity position proposals
where AI oracles can recommend, but cannot move positions on their own.
Every execution requires multi-oracle consensus and explicit human confirmation.

**Principle:** Trustless ≠ automated. Trustless = auditable + bounded.

---

## State machine

```
Pending
  │
  ▼ submit_recommendation (oracle A)
Voting
  │
  ▼ submit_recommendation (oracle B — must agree within ±10 ticks)
  ├── diverged   → stays Voting (no consensus, more oracles needed)
  └── agreed     → Finalized
                      │
                      ▼ confirm_proposal (guardian only)
                  Confirmed
                      │
                      ▼ execute_proposal (after 150-slot challenge window)
                  Executed
```

---

## The trust boundary

| What AI can do | What AI cannot do |
|---|---|
| Submit a tick-range recommendation | Confirm a proposal |
| Report its confidence level | Execute a position change |
| Vote on a proposal | Override the challenge window |
| Trigger consensus | Bypass the guardian gate |

---

## Three gates before execution

### Gate 1 — Confidence floor
Any submission below `7000 bps (70%)` is rejected on-chain with `LowConfidence`.
The AI's own uncertainty is an explicit, enforced constraint — not advisory.

### Gate 2 — Multi-oracle consensus
Two independent oracles must agree within `±10 ticks`.
One AI call is never sufficient. Diverging oracles leave the proposal in `Voting`.

### Gate 3 — Human confirmation + challenge window
The guardian reviews the on-chain consensus range and calls `confirm_proposal()`.
Even after confirmation, `execute_proposal()` is blocked for 150 slots (~1 minute)
so any participant can observe the pending change before it executes.

---

## Build & test

```bash
# Requires Anchor CLI + Solana tool suite
anchor build
anchor test
```

## Deploy

```bash
cargo-build-sbf --tools-version v1.52 --manifest-path programs/no-overtrust/Cargo.toml
solana program deploy target/deploy/no_overtrust.so --with-compute-unit-price 5000
```
