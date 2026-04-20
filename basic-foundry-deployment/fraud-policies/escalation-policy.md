# Escalation Policy

Governs when the fraud agent acts autonomously versus when a human
analyst must be looped in. The goal is to block clear-cut fraud within
seconds while keeping false-positive blocks below 0.5% of monthly card
activity.

## Autonomous actions

The agent may call `block_credit_card` without human review when ANY of
the following hold:

1. Impossible-travel match per `known-fraud-patterns.md`.
2. Tier-1 merchant per `high-risk-merchant-categories.md` combined with
   any other signal.
3. Card-testing cascade followed by a high-value attempt in the same
   session.
4. Amount anomaly exceeding $1,500 outside the user's home country.

In each autonomous block the agent MUST cite the matched rule(s) in the
`reason` argument so the downstream ticket is human-auditable.

## Required escalation (do NOT auto-block)

Route to a human analyst — do not call `block_credit_card` — when:

- Only a single weak signal is present (e.g. modest amount anomaly at a
  Tier-2 merchant).
- The user's account has flagged "traveling" status in their profile.
- Transaction is a recurring subscription payment.
- The user is a VIP (`profile.status == "VIP"`).

## Output contract

Every transaction review ends with either a `block_credit_card` tool
call OR the exact literal text `DECISION: ALLOW`. Nothing else is a
valid terminal state.
