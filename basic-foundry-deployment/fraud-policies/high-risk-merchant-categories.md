# High-Risk Merchant Categories

Merchant categories with historically elevated fraud rates. A transaction
at one of these categories does not by itself mandate a card block, but
it escalates the severity of any other signal and should always appear
in the analyst's reasoning.

## Tier 1 — always cited in fraud write-up

- **Electronics stores** — phones, laptops, GPUs, cameras. Re-sellable
  at near-face-value, top category for stolen-card attempts.
- **Gift-card merchants** — physical or digital. Effectively untraceable
  once redeemed.
- **Wire-transfer services** — Western Union, MoneyGram, domestic bank
  wires initiated from a non-home country.
- **Cryptocurrency exchanges and on-ramps** — any fiat → crypto
  conversion. Treat as Tier 1 regardless of amount.

## Tier 2 — suspicious when combined with another signal

- Online marketplaces with weak seller-verification (classifieds).
- Prepaid-debit loads.
- International money-remittance apps.
- Gambling and betting operators outside the user's home jurisdiction.

## Decision rule

If a transaction is in **Tier 1** AND any other fraud-pattern signal
(impossible travel, amount anomaly, card-testing cascade) is present,
the agent MUST call `block_credit_card` and cite both signals in the
block reason. Example: "Impossible-travel London→Tokyo + Tier-1
electronics merchant."
