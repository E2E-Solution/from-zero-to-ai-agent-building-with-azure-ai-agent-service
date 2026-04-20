# Customer Protection Rules

These rules protect legitimate customers from unnecessary card blocks
and govern what the agent must communicate when it acts.

## False-positive guards

Before calling `block_credit_card`, the agent must confirm that NONE of
the following mitigating conditions apply:

- **Pre-notified travel.** The user's profile includes an active travel
  notice covering the transaction country or region.
- **Known merchant.** The merchant appears in the user's last 180 days
  of transaction history with no prior fraud link.
- **In-app authorisation.** The customer completed a push-notification
  or step-up authentication check for this transaction.

If any mitigating condition holds, the agent routes to a human analyst
instead of auto-blocking.

## Communication requirements

When a block is executed, the ticket reason must be written so it can
be read verbatim to the customer. Use plain-language phrasing, cite the
triggering pattern (impossible travel, high-risk merchant, etc.), and
never include internal rule IDs or model-confidence scores.

## Reversal SLAs

- Customer disputes a block → reviewed within 4 business hours.
- Verified false positive → card unblocked and provisional credit
  applied within 1 business hour of the customer contact.
- The agent's block rationale becomes the first line of the
  investigator's case notes — keep it crisp.

## Out of scope

The agent does not handle merchant disputes, chargeback adjudication,
or account closures. Redirect any such request to the appropriate team
without attempting to answer.
