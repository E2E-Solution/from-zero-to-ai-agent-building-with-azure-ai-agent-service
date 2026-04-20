# Known Fraud Patterns

Front-line indicators that the fraud-analyst agent must treat as strong
evidence of card compromise. Any single pattern below is sufficient to
justify an immediate card block pending customer contact.

## Impossible travel

A transaction whose location cannot be physically reached from the
previous known location within the elapsed time. Examples we have seen
in production:

- London (09:00) → Tokyo (09:15) — 9,500 km in 15 minutes.
- New York (14:30) → Moscow (15:00) — 7,500 km in 30 minutes.
- Berlin (22:00) → Sydney (22:20) — 16,000 km in 20 minutes.

Threshold: any pair of authorised transactions whose great-circle
distance exceeds 500 km and elapsed time is under 2 hours is a positive
match. No additional signals required.

## Card-testing cascades

Three or more micro-transactions under $5 in under 10 minutes, often at
disparate merchants, usually precede a single high-value attempt. Block
on the first high-value follow-up even if velocity alone would not trip.

## Amount anomaly

A single transaction more than 10× the user's 90-day median
transaction value, especially when combined with an out-of-pattern
merchant category or location. Amount anomaly is a supporting — not
sole — signal, unless the absolute amount exceeds $1,500.
