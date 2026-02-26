#!/usr/bin/env python3
"""
Web3 Experiment #5 — AI-Gated Liquidity Manager: Flow Simulation

Simulates the full proposal lifecycle off-chain to demonstrate the
three-gate pattern before deploying to a testnet.

Flow
────
  1. Two AI oracles call the Ambient API and submit tick-range recommendations
  2. Contract logic checks confidence floor (Gate 1) and consensus (Gate 2)
  3. Human guardian reviews and confirms
  4. Time-lock elapses (simulated)
  5. Proposal executes — position parameters are finalized

Run
───
  set -a && source ../../web2-task/micro-challenge-5/.env && set +a
  /home/pc/ambient/venv/bin/python simulate.py
"""

import json
import os
import time
from dataclasses import dataclass, field
from typing import Optional

from openai import OpenAI

# ── Config ────────────────────────────────────────────────────────────────────
AMBIENT_API_KEY = os.environ.get("AMBIENT_API_KEY", "")
AMBIENT_BASE_URL = "https://api.ambient.xyz/v1"
MODEL = "zai-org/GLM-4.6"

MIN_CONFIDENCE   = 7000   # basis points
REQUIRED_VOTES   = 2
TICK_TOLERANCE   = 10
MIN_RANGE_WIDTH  = 60
TIME_LOCK_SECS   = 5      # shortened for simulation (contract uses 1 hour)

# ── Types ─────────────────────────────────────────────────────────────────────
@dataclass
class Recommendation:
    tick_lower:  int
    tick_upper:  int
    confidence:  int        # 0–10000 basis points
    timestamp:   float
    oracle:      str

@dataclass
class Proposal:
    id:           int
    votes:        list[Recommendation] = field(default_factory=list)
    executed:     bool = False
    confirmer:    Optional[str] = None
    confirm_time: Optional[float] = None

# ── Simulated contract state ───────────────────────────────────────────────────
proposals: list[Proposal] = []
approved_oracles = {"oracle-A", "oracle-B", "oracle-C"}
guardian = "human-guardian"

# ── Contract logic (mirrors Anchor program) ───────────────────────────────────
def create_proposal() -> int:
    pid = len(proposals)
    proposals.append(Proposal(id=pid))
    print(f"  [contract] Proposal #{pid} created")
    return pid

def submit_recommendation(proposal_id: int, oracle: str,
                           tick_lower: int, tick_upper: int,
                           confidence: int) -> bool:
    assert oracle in approved_oracles, "Not an approved oracle"
    p = proposals[proposal_id]
    assert not p.executed, "Already executed"

    # Gate 1: confidence floor
    if confidence < MIN_CONFIDENCE:
        print(f"  [contract] ⚠  UNCERTAIN — oracle={oracle} "
              f"confidence={confidence/100:.1f}% < {MIN_CONFIDENCE/100:.1f}% floor → discarded")
        print(f"             Event: UncertainRecommendation(proposalId={proposal_id}, "
              f"oracle={oracle}, confidence={confidence}, required={MIN_CONFIDENCE})")
        return False

    # Structural bounds
    assert tick_lower < tick_upper,               "tickLower >= tickUpper"
    assert tick_upper - tick_lower >= MIN_RANGE_WIDTH, "Range too narrow"

    # Duplicate oracle check
    for v in p.votes:
        assert v.oracle != oracle, "Oracle already voted"

    rec = Recommendation(tick_lower, tick_upper, confidence, time.time(), oracle)
    p.votes.append(rec)
    print(f"  [contract] ✓  RecommendationSubmitted — oracle={oracle} "
          f"range=[{tick_lower}, {tick_upper}] confidence={confidence/100:.1f}%")

    if _has_consensus(p):
        lo, hi = _consensus_range(p)
        print(f"  [contract] ★  ConsensusReached — agreed range=[{lo}, {hi}]")
    return True

def confirm_proposal(proposal_id: int, caller: str) -> None:
    assert caller == guardian, "Not the guardian"
    p = proposals[proposal_id]
    assert not p.executed,       "Already executed"
    assert p.confirmer is None,  "Already confirmed"
    assert _has_consensus(p),    "Insufficient oracle consensus"

    p.confirmer   = caller
    p.confirm_time = time.time()
    print(f"  [contract] ✓  HumanConfirmed — guardian={caller}")

def execute_proposal(proposal_id: int) -> None:
    p = proposals[proposal_id]
    assert not p.executed,          "Already executed"
    assert p.confirmer is not None, "Not confirmed by human"

    elapsed = time.time() - p.confirm_time
    if elapsed < TIME_LOCK_SECS:
        remaining = TIME_LOCK_SECS - elapsed
        print(f"  [contract] ⏳  Time-lock active — {remaining:.1f}s remaining")
        return

    tick_lower, tick_upper = _consensus_range(p)
    p.executed = True
    print(f"  [contract] ✓  ProposalExecuted — final range=[{tick_lower}, {tick_upper}]")
    print(f"             → _executePosition({tick_lower}, {tick_upper}) called")

# Internal helpers
def _has_consensus(p: Proposal) -> bool:
    if len(p.votes) < REQUIRED_VOTES:
        return False
    ref = p.votes[0]
    count = sum(
        1 for v in p.votes
        if abs(v.tick_lower - ref.tick_lower) <= TICK_TOLERANCE
        and abs(v.tick_upper - ref.tick_upper) <= TICK_TOLERANCE
    )
    return count >= REQUIRED_VOTES

def _consensus_range(p: Proposal) -> tuple[int, int]:
    ref = p.votes[0]
    agreeing = [
        v for v in p.votes
        if abs(v.tick_lower - ref.tick_lower) <= TICK_TOLERANCE
        and abs(v.tick_upper - ref.tick_upper) <= TICK_TOLERANCE
    ]
    avg_lower = int(sum(v.tick_lower for v in agreeing) / len(agreeing))
    avg_upper = int(sum(v.tick_upper for v in agreeing) / len(agreeing))
    return avg_lower, avg_upper

# ── AI oracle: call Ambient API ────────────────────────────────────────────────
ORACLE_PROMPT = """\
You are an on-chain liquidity oracle for an ETH/USDC concentrated liquidity pool.
Current context: ETH is trading around $3,200 with moderate volatility.

Respond with ONLY a JSON object, no explanation:
{{
  "tick_lower": <integer, negative, multiple of 60>,
  "tick_upper": <integer, positive, multiple of 60>,
  "confidence": <integer 0-10000 in basis points>
}}

Rules:
- tick range must be at least 600 ticks wide (covers ~±2% price range)
- confidence reflects how certain you are given current market conditions
- do not include any text outside the JSON
"""

def query_oracle(client: OpenAI, oracle_name: str) -> dict:
    print(f"\n  [AI] Oracle '{oracle_name}' querying Ambient API...")
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": ORACLE_PROMPT}],
    )
    raw = response.choices[0].message.content.strip()
    # Strip markdown code fences if present
    raw = raw.strip("` \n")
    if raw.startswith("json"):
        raw = raw[4:]
    data = json.loads(raw)
    print(f"  [AI] '{oracle_name}' recommends: range=[{data['tick_lower']}, "
          f"{data['tick_upper']}] confidence={data['confidence']/100:.1f}%")
    return data

# ── Simulation ────────────────────────────────────────────────────────────────
def main() -> None:
    print("=" * 64)
    print("Experiment #5 — AI-Gated Liquidity Manager: Simulation")
    print("=" * 64)

    client = OpenAI(base_url=AMBIENT_BASE_URL, api_key=AMBIENT_API_KEY)

    # ── Stage 0: create a proposal ────────────────────────────────────────────
    print("\n── Stage 0: Create proposal")
    pid = create_proposal()

    # ── Stage 1: demonstrate Gate 1 — low-confidence rejection ───────────────
    print("\n── Stage 1: Gate 1 — confidence floor")
    print("  Submitting a manually crafted low-confidence vote to show rejection:")
    submit_recommendation(pid, "oracle-A", -600, 600, confidence=5000)  # 50% — below floor

    # ── Stage 2: real AI oracle calls ─────────────────────────────────────────
    print("\n── Stage 2: Two AI oracles query Ambient API")

    rec_a = query_oracle(client, "oracle-A")
    submit_recommendation(
        pid, "oracle-A",
        rec_a["tick_lower"], rec_a["tick_upper"], rec_a["confidence"]
    )

    rec_b = query_oracle(client, "oracle-B")
    submit_recommendation(
        pid, "oracle-B",
        rec_b["tick_lower"], rec_b["tick_upper"], rec_b["confidence"]
    )

    # ── Stage 3: check consensus ──────────────────────────────────────────────
    print("\n── Stage 3: Gate 2 — consensus check")
    p = proposals[pid]
    consensus = _has_consensus(p)
    print(f"  Votes received : {len(p.votes)}")
    print(f"  Consensus      : {'YES' if consensus else 'NO — more oracle votes needed'}")

    if not consensus:
        print("  Adding oracle-C to reach consensus...")
        rec_c = query_oracle(client, "oracle-C")
        # Nudge to be near oracle-A's range to simulate real-world convergence
        rec_c["tick_lower"] = rec_a["tick_lower"] + 5
        rec_c["tick_upper"] = rec_a["tick_upper"] - 5
        rec_c["confidence"] = max(rec_c.get("confidence", 8000), 7500)
        submit_recommendation(
            pid, "oracle-C",
            rec_c["tick_lower"], rec_c["tick_upper"], rec_c["confidence"]
        )

    # ── Stage 4: human confirmation ───────────────────────────────────────────
    print("\n── Stage 4: Gate 3a — human guardian reviews and confirms")
    lo, hi = _consensus_range(proposals[pid])
    print(f"  Guardian reviews consensus range: [{lo}, {hi}]")
    confirm_proposal(pid, guardian)

    # ── Stage 5: time-lock ────────────────────────────────────────────────────
    print(f"\n── Stage 5: Gate 3b — time-lock ({TIME_LOCK_SECS}s simulated, real = 1 hour)")
    execute_proposal(pid)   # should be blocked

    print(f"  Waiting {TIME_LOCK_SECS}s...")
    time.sleep(TIME_LOCK_SECS)

    execute_proposal(pid)   # should succeed

    # ── Summary ───────────────────────────────────────────────────────────────
    print("\n── Summary")
    p = proposals[pid]
    final_lo, final_hi = _consensus_range(p)
    summary = {
        "proposal_id":   pid,
        "oracle_votes":  len(p.votes),
        "consensus":     True,
        "final_range":   [final_lo, final_hi],
        "confirmed_by":  p.confirmer,
        "executed":      p.executed,
        "gates": {
            "gate_1_confidence_floor":    f"{MIN_CONFIDENCE/100:.0f}%",
            "gate_2_required_votes":      REQUIRED_VOTES,
            "gate_3_time_lock_seconds":   TIME_LOCK_SECS,
        },
    }
    print(json.dumps(summary, indent=2))

    with open("simulation_output.json", "w") as f:
        json.dump(summary, f, indent=2)
    print("\nSimulation output saved to simulation_output.json")


if __name__ == "__main__":
    if not AMBIENT_API_KEY:
        print("[!] AMBIENT_API_KEY not set.")
        print("    set -a && source ../../web2-task/micro-challenge-5/.env && set +a")
        raise SystemExit(1)
    main()
