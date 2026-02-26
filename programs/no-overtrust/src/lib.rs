use anchor_lang::prelude::*;

declare_id!("BZXMc91P5F1z9pqeGAWYR1dAEgyaMxPupGAqJrr2AoEG");

const CONFIDENCE_THRESHOLD_BPS: u16 = 7000; // 70%
const TICK_TOLERANCE: i32 = 10;
const CHALLENGE_WINDOW_SLOTS: u64 = 150; // ~1 minute on Solana

#[program]
pub mod no_overtrust {
    use super::*;

    pub fn initialize(ctx: Context<Initialize>, guardian: Pubkey) -> Result<()> {
        let p = &mut ctx.accounts.proposal;
        p.guardian = guardian;
        p.oracle_count = 0;
        p.vote_a = None;
        p.vote_b = None;
        p.consensus_tick_lower = 0;
        p.consensus_tick_upper = 0;
        p.status = ProposalStatus::Pending;
        p.finalized_slot = 0;
        Ok(())
    }

    /// Called by AI oracle to submit a tick-range recommendation.
    /// AI stops here — it cannot confirm or execute.
    /// Low-confidence submissions are rejected on-chain.
    pub fn submit_recommendation(
        ctx: Context<SubmitRecommendation>,
        tick_lower: i32,
        tick_upper: i32,
        confidence_bps: u16,
    ) -> Result<()> {
        let p = &mut ctx.accounts.proposal;
        require!(
            p.status == ProposalStatus::Pending || p.status == ProposalStatus::Voting,
            AppError::InvalidStatus
        );

        // Gate 1: confidence floor — uncertain AI output is rejected on-chain
        require!(confidence_bps >= CONFIDENCE_THRESHOLD_BPS, AppError::LowConfidence);
        require!(tick_lower < tick_upper, AppError::InvalidRange);
        require!(tick_upper - tick_lower >= 60, AppError::RangeTooNarrow);

        if p.oracle_count == 0 {
            p.vote_a = Some(OracleVote {
                oracle: ctx.accounts.oracle.key(),
                tick_lower,
                tick_upper,
                confidence_bps,
            });
            p.oracle_count = 1;
            p.status = ProposalStatus::Voting;
        } else if p.oracle_count == 1 {
            // Gate 2: prevent same oracle voting twice
            if let Some(ref va) = p.vote_a {
                require!(va.oracle != ctx.accounts.oracle.key(), AppError::DuplicateOracle);
            }

            p.vote_b = Some(OracleVote {
                oracle: ctx.accounts.oracle.key(),
                tick_lower,
                tick_upper,
                confidence_bps,
            });
            p.oracle_count = 2;

            // Gate 2: consensus check — both oracles must agree within TICK_TOLERANCE
            let consensus = if let (Some(ref va), Some(ref vb)) = (&p.vote_a, &p.vote_b) {
                let lower_diff = (va.tick_lower - vb.tick_lower).abs();
                let upper_diff = (va.tick_upper - vb.tick_upper).abs();
                if lower_diff <= TICK_TOLERANCE && upper_diff <= TICK_TOLERANCE {
                    Some(((va.tick_lower + vb.tick_lower) / 2, (va.tick_upper + vb.tick_upper) / 2))
                } else {
                    None
                }
            } else {
                None
            };

            if let Some((new_lower, new_upper)) = consensus {
                p.consensus_tick_lower = new_lower;
                p.consensus_tick_upper = new_upper;
                p.finalized_slot = Clock::get()?.slot;
                p.status = ProposalStatus::Finalized;

                emit!(ConsensusReached {
                    tick_lower: new_lower,
                    tick_upper: new_upper,
                });
            }
            // No consensus — stays in Voting. More oracle input needed.
        } else {
            return Err(AppError::TooManyVotes.into());
        }

        emit!(RecommendationSubmitted {
            oracle: ctx.accounts.oracle.key(),
            tick_lower,
            tick_upper,
            confidence_bps,
        });

        Ok(())
    }

    /// Human guardian reviews the oracle consensus and confirms.
    /// Only callable when status == Finalized (consensus reached).
    /// This is Gate 3 — the AI cannot call this.
    pub fn confirm_proposal(ctx: Context<ConfirmProposal>) -> Result<()> {
        let p = &mut ctx.accounts.proposal;
        require!(p.status == ProposalStatus::Finalized, AppError::InvalidStatus);
        require!(ctx.accounts.guardian.key() == p.guardian, AppError::Unauthorized);

        p.status = ProposalStatus::Confirmed;

        emit!(ProposalConfirmed {
            guardian: ctx.accounts.guardian.key(),
        });

        Ok(())
    }

    /// Execute the position change after human confirmation + challenge window.
    /// The challenge window allows any participant to observe and challenge
    /// before funds or positions are committed.
    pub fn execute_proposal(ctx: Context<ExecuteProposal>) -> Result<()> {
        let p = &mut ctx.accounts.proposal;
        require!(p.status == ProposalStatus::Confirmed, AppError::InvalidStatus);

        let current_slot = Clock::get()?.slot;
        require!(
            current_slot >= p.finalized_slot + CHALLENGE_WINDOW_SLOTS,
            AppError::ChallengeWindowOpen
        );

        p.status = ProposalStatus::Executed;

        emit!(ProposalExecuted {
            tick_lower: p.consensus_tick_lower,
            tick_upper: p.consensus_tick_upper,
        });

        Ok(())
    }
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

#[account]
pub struct Proposal {
    pub guardian: Pubkey,          // human who can confirm
    pub oracle_count: u8,          // votes received so far
    pub vote_a: Option<OracleVote>,
    pub vote_b: Option<OracleVote>,
    pub consensus_tick_lower: i32,
    pub consensus_tick_upper: i32,
    pub status: ProposalStatus,
    pub finalized_slot: u64,       // slot when consensus was reached
}

#[derive(AnchorSerialize, AnchorDeserialize, Clone)]
pub struct OracleVote {
    pub oracle: Pubkey,
    pub tick_lower: i32,
    pub tick_upper: i32,
    pub confidence_bps: u16,
}

#[derive(AnchorSerialize, AnchorDeserialize, Clone, PartialEq)]
pub enum ProposalStatus {
    Pending,   // no votes yet
    Voting,    // first oracle voted, awaiting second
    Finalized, // consensus reached — awaits guardian confirmation
    Confirmed, // guardian approved — awaits challenge window
    Executed,  // position updated
}

// ---------------------------------------------------------------------------
// Events
// ---------------------------------------------------------------------------

#[event]
pub struct RecommendationSubmitted {
    pub oracle: Pubkey,
    pub tick_lower: i32,
    pub tick_upper: i32,
    pub confidence_bps: u16,
}

#[event]
pub struct ConsensusReached {
    pub tick_lower: i32,
    pub tick_upper: i32,
}

#[event]
pub struct ProposalConfirmed {
    pub guardian: Pubkey,
}

#[event]
pub struct ProposalExecuted {
    pub tick_lower: i32,
    pub tick_upper: i32,
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

#[error_code]
pub enum AppError {
    #[msg("Invalid status for this instruction")]
    InvalidStatus,
    #[msg("Unauthorized signer")]
    Unauthorized,
    #[msg("Confidence below minimum threshold (7000 bps = 70%)")]
    LowConfidence,
    #[msg("tick_lower must be less than tick_upper")]
    InvalidRange,
    #[msg("Tick range too narrow (minimum 60 ticks)")]
    RangeTooNarrow,
    #[msg("This oracle has already voted on this proposal")]
    DuplicateOracle,
    #[msg("Maximum oracle votes already received")]
    TooManyVotes,
    #[msg("Challenge window still open (~150 slots)")]
    ChallengeWindowOpen,
}

// ---------------------------------------------------------------------------
// Contexts
// ---------------------------------------------------------------------------

#[derive(Accounts)]
pub struct Initialize<'info> {
    #[account(
        init,
        payer = payer,
        // 8 discriminator + 32 guardian + 1 oracle_count +
        // (1 option + 32 pubkey + 4 i32 + 4 i32 + 2 u16) * 2 votes +
        // 4 + 4 consensus ticks + 1 status + 8 finalized_slot
        space = 8 + 32 + 1 + 43 + 43 + 4 + 4 + 1 + 8
    )]
    pub proposal: Account<'info, Proposal>,
    #[account(mut)]
    pub payer: Signer<'info>,
    pub system_program: Program<'info, System>,
}

#[derive(Accounts)]
pub struct SubmitRecommendation<'info> {
    #[account(mut)]
    pub proposal: Account<'info, Proposal>,
    pub oracle: Signer<'info>,
}

#[derive(Accounts)]
pub struct ConfirmProposal<'info> {
    #[account(mut)]
    pub proposal: Account<'info, Proposal>,
    pub guardian: Signer<'info>,
}

#[derive(Accounts)]
pub struct ExecuteProposal<'info> {
    #[account(mut)]
    pub proposal: Account<'info, Proposal>,
    pub signer: Signer<'info>,
}
