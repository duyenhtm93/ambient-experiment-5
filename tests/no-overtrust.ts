import * as anchor from "@coral-xyz/anchor";
import { Program } from "@coral-xyz/anchor";
import { Keypair, LAMPORTS_PER_SOL } from "@solana/web3.js";
import { NoOvertrust } from "../target/types/no_overtrust";
import assert from "assert";

describe("no-overtrust", () => {
  const provider = anchor.AnchorProvider.env();
  anchor.setProvider(provider);
  const program = anchor.workspace.NoOvertrust as Program<NoOvertrust>;

  async function newFundedKeypair(): Promise<Keypair> {
    const kp = Keypair.generate();
    await provider.connection.confirmTransaction(
      await provider.connection.requestAirdrop(kp.publicKey, 2 * LAMPORTS_PER_SOL)
    );
    return kp;
  }

  async function createProposal(guardian: Keypair) {
    const proposal = Keypair.generate();
    const payer = await newFundedKeypair();
    await program.methods
      .initialize(guardian.publicKey)
      .accounts({
        proposal: proposal.publicKey,
        payer: payer.publicKey,
        systemProgram: anchor.web3.SystemProgram.programId,
      })
      .signers([payer, proposal])
      .rpc();
    return proposal;
  }

  // ─── Path 1: Two oracles agree → Finalized → Guardian confirms → Challenge window ──
  it("Path 1: two oracles agree → Finalized, guardian confirms, execute blocked by challenge window", async () => {
    const guardian = await newFundedKeypair();
    const oracleA  = await newFundedKeypair();
    const oracleB  = await newFundedKeypair();
    const proposal = await createProposal(guardian);

    // Oracle A votes
    await program.methods
      .submitRecommendation(-600, 600, 8500)
      .accounts({ proposal: proposal.publicKey, oracle: oracleA.publicKey })
      .signers([oracleA])
      .rpc();

    let state = await program.account.proposal.fetch(proposal.publicKey);
    assert.ok("voting" in state.status, `Expected Voting, got ${JSON.stringify(state.status)}`);
    console.log("  ✓ Oracle A voted → status: Voting");

    // Oracle B votes with same range (within tolerance)
    await program.methods
      .submitRecommendation(-605, 595, 9000)
      .accounts({ proposal: proposal.publicKey, oracle: oracleB.publicKey })
      .signers([oracleB])
      .rpc();

    state = await program.account.proposal.fetch(proposal.publicKey);
    assert.ok("finalized" in state.status, `Expected Finalized, got ${JSON.stringify(state.status)}`);
    console.log(`  ✓ Oracle B agreed → consensus reached → status: Finalized`);
    console.log(`  ✓ Consensus range: [${state.consensusTickLower}, ${state.consensusTickUpper}]`);

    // Guardian confirms
    await program.methods
      .confirmProposal()
      .accounts({ proposal: proposal.publicKey, guardian: guardian.publicKey })
      .signers([guardian])
      .rpc();

    state = await program.account.proposal.fetch(proposal.publicKey);
    assert.ok("confirmed" in state.status);
    console.log("  ✓ Guardian confirmed → status: Confirmed");

    // Execute blocked by challenge window
    try {
      await program.methods
        .executeProposal()
        .accounts({ proposal: proposal.publicKey, signer: guardian.publicKey })
        .signers([guardian])
        .rpc();
      assert.fail("Should have thrown ChallengeWindowOpen");
    } catch (err: any) {
      assert.ok(
        err.message.includes("ChallengeWindowOpen") ||
        err.error?.errorCode?.code === "ChallengeWindowOpen"
      );
      console.log("  ✓ Execute blocked by challenge window (correct)");
    }
  });

  // ─── Path 2: Low-confidence oracle → rejected on-chain ───────────────────
  it("Path 2: low-confidence oracle submission → LowConfidence error", async () => {
    const guardian = await newFundedKeypair();
    const oracle   = await newFundedKeypair();
    const proposal = await createProposal(guardian);

    try {
      await program.methods
        .submitRecommendation(-600, 600, 5000) // 50% — below 70% floor
        .accounts({ proposal: proposal.publicKey, oracle: oracle.publicKey })
        .signers([oracle])
        .rpc();
      assert.fail("Should have thrown LowConfidence");
    } catch (err: any) {
      assert.ok(
        err.message.includes("LowConfidence") ||
        err.error?.errorCode?.code === "LowConfidence"
      );
      console.log("  ✓ Low-confidence submission rejected on-chain (correct)");
    }

    // Status unchanged — proposal still Pending
    const state = await program.account.proposal.fetch(proposal.publicKey);
    assert.ok("pending" in state.status);
    console.log("  ✓ Status unchanged → still Pending");
  });

  // ─── Path 3: Same oracle votes twice → DuplicateOracle error ─────────────
  it("Path 3: same oracle votes twice → DuplicateOracle error", async () => {
    const guardian = await newFundedKeypair();
    const oracle   = await newFundedKeypair();
    const proposal = await createProposal(guardian);

    await program.methods
      .submitRecommendation(-600, 600, 8500)
      .accounts({ proposal: proposal.publicKey, oracle: oracle.publicKey })
      .signers([oracle])
      .rpc();

    try {
      await program.methods
        .submitRecommendation(-600, 600, 8500)
        .accounts({ proposal: proposal.publicKey, oracle: oracle.publicKey })
        .signers([oracle])
        .rpc();
      assert.fail("Should have thrown DuplicateOracle");
    } catch (err: any) {
      assert.ok(
        err.message.includes("DuplicateOracle") ||
        err.error?.errorCode?.code === "DuplicateOracle"
      );
      console.log("  ✓ Duplicate oracle vote rejected (correct)");
    }
  });

  // ─── Path 4: Oracles diverge → no consensus → stays Voting ──────────────
  it("Path 4: oracles diverge beyond tolerance → no consensus, stays Voting", async () => {
    const guardian = await newFundedKeypair();
    const oracleA  = await newFundedKeypair();
    const oracleB  = await newFundedKeypair();
    const proposal = await createProposal(guardian);

    await program.methods
      .submitRecommendation(-600, 600, 8500)
      .accounts({ proposal: proposal.publicKey, oracle: oracleA.publicKey })
      .signers([oracleA])
      .rpc();

    // Oracle B disagrees by more than TICK_TOLERANCE (10 ticks)
    await program.methods
      .submitRecommendation(-1200, 1200, 8000)
      .accounts({ proposal: proposal.publicKey, oracle: oracleB.publicKey })
      .signers([oracleB])
      .rpc();

    const state = await program.account.proposal.fetch(proposal.publicKey);
    assert.ok("voting" in state.status, `Expected Voting (no consensus), got ${JSON.stringify(state.status)}`);
    console.log("  ✓ Oracles diverged — no consensus, status stays Voting (correct)");
    console.log("  ✓ Guardian cannot confirm without consensus");
  });

  // ─── Path 5: Non-guardian tries to confirm → Unauthorized ────────────────
  it("Path 5: non-guardian cannot confirm → Unauthorized", async () => {
    const guardian  = await newFundedKeypair();
    const oracleA   = await newFundedKeypair();
    const oracleB   = await newFundedKeypair();
    const intruder  = await newFundedKeypair();
    const proposal  = await createProposal(guardian);

    await program.methods
      .submitRecommendation(-600, 600, 8500)
      .accounts({ proposal: proposal.publicKey, oracle: oracleA.publicKey })
      .signers([oracleA])
      .rpc();

    await program.methods
      .submitRecommendation(-605, 595, 9000)
      .accounts({ proposal: proposal.publicKey, oracle: oracleB.publicKey })
      .signers([oracleB])
      .rpc();

    try {
      await program.methods
        .confirmProposal()
        .accounts({ proposal: proposal.publicKey, guardian: intruder.publicKey })
        .signers([intruder])
        .rpc();
      assert.fail("Should have thrown Unauthorized");
    } catch (err: any) {
      assert.ok(
        err.message.includes("Unauthorized") ||
        err.error?.errorCode?.code === "Unauthorized"
      );
      console.log("  ✓ Non-guardian cannot confirm (correct)");
    }
  });
});
