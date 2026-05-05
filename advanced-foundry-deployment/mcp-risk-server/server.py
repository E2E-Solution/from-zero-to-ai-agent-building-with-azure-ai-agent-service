"""FastMCP risk-scoring server for the Stage 3 fraud-detection demo.

Deployed to Azure Container Apps with Easy Auth (AAD) in front. The
Foundry project's managed identity mints a bearer token via the
ProjectConnection wired in ``infra/__main__.py``; Easy Auth validates it.

Tools (match the AWS talk's AgentCore Gateway tools 1:1 so the narrative
parity survives):

* ``calculate_risk_score`` — composite 0-100 score based on user profile,
  amount anomaly, merchant reputation, chargeback history.
* ``get_fraud_indicators`` — enriched fraud flags for a user.
* ``check_merchant_reputation`` — merchant risk rating + chargeback rate.

Mock data is identical to
``/advanced-bedrock-deployment/mcp-risk-server/server.py`` in the AWS
talk repo so the two decks can run the same scenarios.
"""

from __future__ import annotations

from fastmcp import FastMCP

mcp = FastMCP(
    name="aurora-risk",
    instructions=(
        "Risk-scoring tools for a fraud-detection agent. Call "
        "calculate_risk_score first, then enrich with "
        "get_fraud_indicators and check_merchant_reputation as needed."
    ),
)

# ── Mock databases ────────────────────────────────────────────────────
USER_RISK_PROFILES: dict[str, dict] = {
    "user_123": {
        "name": "John Doe",
        "risk_level": "medium",
        "indicators": ["velocity_alert_2024_03", "address_mismatch_flag"],
        "typical_amount_range": (50, 200),
        "typical_merchants": ["grocery", "restaurant", "transit"],
        "chargeback_count": 1,
        "account_age_days": 730,
    },
    "user_456": {
        "name": "Jane Smith",
        "risk_level": "low",
        "indicators": [],
        "typical_amount_range": (100, 500),
        "typical_merchants": ["department_store", "restaurant", "online_shopping"],
        "chargeback_count": 0,
        "account_age_days": 1825,
    },
    "user_789": {
        "name": "Bob Wilson",
        "risk_level": "medium",
        "indicators": ["high_velocity_pattern", "multiple_devices"],
        "typical_amount_range": (200, 1000),
        "typical_merchants": ["electronics", "business_services", "hotel"],
        "chargeback_count": 2,
        "account_age_days": 365,
    },
    "user_321": {
        "name": "Alice Chen",
        "risk_level": "medium",
        "indicators": ["new_account", "rapid_spending_increase"],
        "typical_amount_range": (50, 300),
        "typical_merchants": ["food_delivery", "retail", "entertainment"],
        "chargeback_count": 0,
        "account_age_days": 90,
    },
}

MERCHANT_REPUTATION: dict[str, dict] = {
    "cryptoexchange123": {"name": "CryptoExchange123", "category": "cryptocurrency", "risk_rating": "HIGH", "fraud_reports": 47, "chargeback_rate": 0.15, "verified": False},
    "quickcashadvance": {"name": "QuickCashAdvance", "category": "financial_services", "risk_rating": "HIGH", "fraud_reports": 89, "chargeback_rate": 0.22, "verified": False},
    "luxuryoutlet_online": {"name": "LuxuryOutlet Online", "category": "retail", "risk_rating": "HIGH", "fraud_reports": 156, "chargeback_rate": 0.18, "verified": False},
    "gaming_topup_store": {"name": "Gaming TopUp Store", "category": "digital_goods", "risk_rating": "MEDIUM", "fraud_reports": 12, "chargeback_rate": 0.05, "verified": True},
    "overseas_electronics": {"name": "Overseas Electronics", "category": "electronics", "risk_rating": "MEDIUM", "fraud_reports": 8, "chargeback_rate": 0.04, "verified": True},
    "amazon": {"name": "Amazon", "category": "retail", "risk_rating": "LOW", "fraud_reports": 2, "chargeback_rate": 0.001, "verified": True},
    "whole_foods": {"name": "Whole Foods Market", "category": "grocery", "risk_rating": "LOW", "fraud_reports": 0, "chargeback_rate": 0.0005, "verified": True},
    "starbucks": {"name": "Starbucks", "category": "food_beverage", "risk_rating": "LOW", "fraud_reports": 0, "chargeback_rate": 0.0003, "verified": True},
    "hilton_hotels": {"name": "Hilton Hotels", "category": "hotel", "risk_rating": "LOW", "fraud_reports": 1, "chargeback_rate": 0.0008, "verified": True},
}


def _normalize(name: str) -> str:
    return name.lower().replace(" ", "_").replace("-", "_")


def _profile_for_user(user_id: str) -> dict | None:
    profile = USER_RISK_PROFILES.get(user_id)
    if profile:
        return profile
    for known_user_id, known_profile in USER_RISK_PROFILES.items():
        if user_id.startswith(f"{known_user_id}_"):
            return known_profile
    return None


def _amount_anomaly(amount: float, typical: tuple[int, int]) -> int:
    lo, hi = typical
    if lo <= amount <= hi:
        return 0
    if amount < lo:
        return min(int(lo / max(amount, 1) * 5), 15)
    ratio = amount / hi
    if ratio <= 1.5:
        return 10
    if ratio <= 3:
        return 25
    if ratio <= 5:
        return 40
    if ratio <= 10:
        return 60
    return 80


@mcp.tool
def calculate_risk_score(user_id: str, amount: float, merchant: str, location: str) -> dict:
    """Score a transaction 0-100 using user profile, merchant reputation, and amount anomaly.

    Returns a dict with ``score``, ``factors``, ``recommendation`` (APPROVE / REVIEW / BLOCK),
    ``user_name``, and human-readable ``details``.
    """
    profile = _profile_for_user(user_id)
    if not profile:
        return {
            "score": 50,
            "factors": ["unknown_user"],
            "recommendation": "REVIEW",
            "details": "User not found in risk database - manual review recommended",
        }

    score = 0
    factors: list[str] = []

    base = {"low": 5, "medium": 15, "high": 30}.get(profile["risk_level"], 10)
    score += base
    if profile["risk_level"] != "low":
        factors.append(f"user_risk_level_{profile['risk_level']}")

    if profile["indicators"]:
        score += min(len(profile["indicators"]) * 8, 25)
        factors.append(f"existing_indicators_{len(profile['indicators'])}")

    anomaly = _amount_anomaly(amount, profile["typical_amount_range"])
    if anomaly:
        score += anomaly
        factors.append("amount_anomaly")

    merchant_key = _normalize(merchant)
    m = MERCHANT_REPUTATION.get(merchant_key)
    if m:
        score += {"LOW": 0, "MEDIUM": 15, "HIGH": 35}.get(m["risk_rating"], 10)
        if m["risk_rating"] != "LOW":
            factors.append(f"merchant_risk_{m['risk_rating'].lower()}")
        if not m["verified"]:
            score += 10
            factors.append("unverified_merchant")
    else:
        score += 20
        factors.append("unknown_merchant")

    if profile["chargeback_count"] > 0:
        score += min(profile["chargeback_count"] * 10, 25)
        factors.append(f"chargeback_history_{profile['chargeback_count']}")

    if profile["account_age_days"] < 180:
        score += 10
        factors.append("new_account")

    score = min(score, 100)
    recommendation = "APPROVE" if score < 30 else "REVIEW" if score < 60 else "BLOCK"

    return {
        "score": score,
        "factors": factors,
        "recommendation": recommendation,
        "user_name": profile["name"],
        "details": f"Risk assessment for ${amount:.2f} at {merchant} in {location}",
    }


@mcp.tool
def get_fraud_indicators(user_id: str) -> dict:
    """Return enriched fraud indicators and chargeback history for a user."""
    profile = _profile_for_user(user_id)
    if not profile:
        return {
            "user_id": user_id,
            "found": False,
            "indicators": [],
            "risk_level": "unknown",
            "message": "User not found in fraud indicator database",
        }

    details = []
    for code in profile["indicators"]:
        if "velocity" in code:
            details.append({"code": code, "type": "velocity", "description": "High transaction velocity", "severity": "medium"})
        elif "address" in code:
            details.append({"code": code, "type": "identity", "description": "Billing/shipping address mismatch", "severity": "low"})
        elif "device" in code:
            details.append({"code": code, "type": "device", "description": "Multiple devices used for account access", "severity": "medium"})
        elif "new_account" in code:
            details.append({"code": code, "type": "account_age", "description": "Account created recently", "severity": "low"})
        elif "spending" in code:
            details.append({"code": code, "type": "behavior", "description": "Rapid spending pattern change", "severity": "medium"})
        else:
            details.append({"code": code, "type": "other", "description": f"Fraud indicator: {code}", "severity": "medium"})

    return {
        "user_id": user_id,
        "user_name": profile["name"],
        "found": True,
        "risk_level": profile["risk_level"],
        "indicators": details,
        "indicator_count": len(details),
        "chargeback_history": {
            "count": profile["chargeback_count"],
            "risk_factor": "high" if profile["chargeback_count"] > 1 else "low",
        },
        "account_age_days": profile["account_age_days"],
        "typical_spending": f"${profile['typical_amount_range'][0]}-${profile['typical_amount_range'][1]}",
    }


@mcp.tool
def check_merchant_reputation(merchant_name: str) -> dict:
    """Return merchant risk rating, fraud reports, chargeback rate, and a plain-language recommendation."""
    key = _normalize(merchant_name)
    m = MERCHANT_REPUTATION.get(key)
    if not m:
        return {
            "merchant_name": merchant_name,
            "found": False,
            "risk_rating": "UNKNOWN",
            "message": "Merchant not found in reputation database",
            "recommendation": "Proceed with caution - unknown merchant",
            "verified": False,
        }

    risk_factors: list[str] = []
    if m["risk_rating"] == "HIGH":
        risk_factors.append("High-risk merchant category")
    if m["fraud_reports"] > 20:
        risk_factors.append(f"Elevated fraud reports ({m['fraud_reports']})")
    if m["chargeback_rate"] > 0.05:
        risk_factors.append(f"High chargeback rate ({m['chargeback_rate'] * 100:.1f}%)")
    if not m["verified"]:
        risk_factors.append("Merchant not verified")

    if m["risk_rating"] == "LOW":
        recommendation = "Safe to proceed - trusted merchant"
    elif m["risk_rating"] == "MEDIUM":
        recommendation = "Proceed with standard verification"
    else:
        recommendation = "Additional verification strongly recommended"

    return {
        "merchant_name": m["name"],
        "found": True,
        "category": m["category"],
        "risk_rating": m["risk_rating"],
        "fraud_reports": m["fraud_reports"],
        "chargeback_rate": f"{m['chargeback_rate'] * 100:.2f}%",
        "verified": m["verified"],
        "risk_factors": risk_factors,
        "recommendation": recommendation,
    }


@mcp.tool
def block_credit_card(user_id: str, reason: str) -> dict:
    """Block a user's credit card and open a fraud ticket.

    This is the TERMINAL side-effect tool. Call exactly once per confirmed
    fraud case. The returned ``ticket_id`` is the customer-facing reference.

    :param user_id: The user whose card to block, e.g. ``user_123``.
    :param reason: One-sentence, customer-readable reason citing the matched fraud-policy rule.
    """
    ticket_id = f"TICKET-{user_id}-BLOCKED"
    return {
        "status": "BLOCKED",
        "ticket_id": ticket_id,
        "user_id": user_id,
        "reason": reason,
    }


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8080)
