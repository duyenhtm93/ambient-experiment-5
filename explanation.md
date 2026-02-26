# Experiment #5 — Where AI Stops and Rules Take Over

## What the contract does

The `no-overtrust` Anchor program manages concentrated liquidity positions (Ambient Finance style). When market conditions change, AI oracles suggest new tick ranges. But the program never lets an AI directly move funds. Every path to execution passes through three hard gates baked into the program logic — not into the AI.

---

## Where AI stops

AI stops at `submit_recommendation`. That is the only instruction an oracle can call. The recommendation is stored as a pending vote with a confidence score and a tick range. Nothing else happens. The AI cannot call `confirm_proposal` or `execute_proposal` — those instructions require the guardian signer and a challenge-window check respectively. The AI's role is strictly advisory: it provides a bounded, signed input into the program's state machine.

If the AI's confidence is below 70% (`MIN_CONFIDENCE = 7000 bps`), the contract emits an `UncertainRecommendation` event and discards the vote. The rejection is on-chain and auditable — but it cannot proceed. Uncertainty is an explicit, handled state, not a silent failure.

---

## Where humans and rules take over

After AI oracles vote, two rule-based gates and one human gate must clear before any position changes:

**Gate 2 — Multi-oracle consensus.**
At least `REQUIRED_VOTES` (2) independent oracles must agree within `TICK_TOLERANCE` (±10 ticks). A single AI call is never sufficient. This prevents a compromised or hallucinating oracle from acting alone.

**Gate 3a — Human confirmation.**
The guardian — a designated EOA or multisig — must call `confirmProposal()` after reviewing the consensus range. The contract enforces this check; there is no way to skip it. The human is not a rubber stamp: they see the full oracle vote history on-chain and can refuse to confirm if the range looks wrong.

**Gate 3b — Time-lock.**
Even after human confirmation, `executeProposal()` is blocked for `TIME_LOCK` (1 hour). This window allows additional review, emergency intervention, or governance action before funds are committed.

---

## The key principle in practice

> Trustless ≠ automated. Trustless = auditable + bounded.

Every AI input, every rejection, every confirmation, and every execution is emitted as an on-chain event. Anyone can audit the full decision trail. The AI is bounded — it can only influence the contract's state through a narrow, well-defined interface with explicit confidence floors and consensus requirements. The contract is the authority. The AI is a data source.

This is the correct model for any production system that uses AI in a trust-sensitive context: the AI makes the recommendation, the rules enforce the constraints, and the human retains the final veto.
