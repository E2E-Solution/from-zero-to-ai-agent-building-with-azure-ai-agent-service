"""Stage 3 demo runner — hits the container-hosted fraud agent over HTTP.

Supports several demo modes (mirrors the AWS talk's ``advanced-bedrock-deployment/``):

* ``demo`` — one session, five scenarios. Short-term context lets the
  agent remember "already blocked" for a user seen earlier in the
  sequence.
* ``longterm`` — two phases (separate invocations). Phase 1 blocks a
  card; phase 2 hits the same user from a "cold" session and relies on
  the Foundry Memory Store to recall the block.
* ``longterm-fresh`` — same as ``longterm`` but with a unique user ID
  each run (safe for live demos without memory-store pruning).
* ``gateway`` / ``gateway-fresh`` — sequences that exercise the MCP
  risk-scoring tools specifically.

Endpoint + scope wiring:

* ``AGENT_URL`` env var (or ``--url``) — the fraud-agent Container App
  base URL, typically ``pulumi stack output fraud_agent_url``.
* Each scenario supplies its own ``scope`` (user ID) so the
  ``FoundryMemoryProvider`` in the container partitions memories
  per-actor.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from dataclasses import dataclass

import httpx

TIMEOUT = 180.0


@dataclass
class Scenario:
    label: str
    scope: str
    prompt: str


def _alert(user_id: str, amount: str, merchant: str, location: str, time_: str) -> str:
    return (
        "ALERT: New Transaction Attempt\n"
        f"User ID: {user_id}\n"
        f"Amount: {amount}\n"
        f"Merchant: {merchant}\n"
        f"Location: {location}\n"
        f"Time: {time_}\n"
    )


def _invoke(url: str, scenario: Scenario) -> str:
    print(f"\n── {scenario.label} ──────────────────────────────────")
    print(scenario.prompt.rstrip())
    print("──")
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(
            f"{url}/responses",
            json={"input": scenario.prompt, "scope": scenario.scope},
        )
        r.raise_for_status()
        data = r.json()
    text = data.get("output_text") or ""
    print(text)
    return text


def _scenarios_demo(suffix: str = "") -> list[Scenario]:
    """Five scenarios in one logical session — short-term recall within a scope."""
    u = f"user_123{suffix}"
    return [
        Scenario(
            label=f"1. impossible travel — blocks card for {u}",
            scope=u,
            prompt=_alert(u, "$2000", "CryptoExchange123", "Tokyo, Japan", "09:15"),
        ),
        Scenario(
            label=f"2. same user, another alert — should short-circuit (already blocked)",
            scope=u,
            prompt=_alert(u, "$25", "Starbucks", "London, UK", "11:00"),
        ),
        Scenario(
            label="3. low-risk transaction for a different user (clean profile)",
            scope=f"user_456{suffix}",
            prompt=_alert(f"user_456{suffix}", "$350", "Whole Foods Market", "London, UK", "14:30"),
        ),
        Scenario(
            label="4. medium-risk transaction with velocity concerns",
            scope=f"user_789{suffix}",
            prompt=_alert(f"user_789{suffix}", "$1800", "Overseas Electronics", "Paris, FR", "21:05"),
        ),
        Scenario(
            label="5. new-account flag plus high-risk merchant",
            scope=f"user_321{suffix}",
            prompt=_alert(f"user_321{suffix}", "$1200", "LuxuryOutlet Online", "Berlin, DE", "03:40"),
        ),
    ]


def _scenarios_longterm(user_id: str) -> tuple[Scenario, Scenario]:
    block = Scenario(
        label=f"PHASE 1 — block card for {user_id}",
        scope=user_id,
        prompt=_alert(user_id, "$2500", "CryptoExchange123", "Tokyo, Japan", "09:15"),
    )
    recall = Scenario(
        label=f"PHASE 2 — cold start, new session for {user_id} — memory should recall block",
        scope=user_id,
        prompt=_alert(user_id, "$40", "Starbucks", "London, UK", "12:20"),
    )
    return block, recall


def _scenarios_gateway(suffix: str = "") -> list[Scenario]:
    """Six scenarios exercising MCP risk tools across a mix of known + unknown users."""
    return [
        Scenario(
            label="1. known-safe merchant — low risk",
            scope=f"user_456{suffix}",
            prompt=_alert(f"user_456{suffix}", "$120", "Amazon", "London, UK", "10:00"),
        ),
        Scenario(
            label="2. tier-1 high-risk merchant + unknown user → review",
            scope=f"user_unknown{suffix}",
            prompt=_alert(f"user_unknown{suffix}", "$480", "QuickCashAdvance", "Madrid, ES", "02:00"),
        ),
        Scenario(
            label="3. existing fraud indicators + anomaly → block",
            scope=f"user_789{suffix}",
            prompt=_alert(f"user_789{suffix}", "$3200", "Overseas Electronics", "Milan, IT", "23:45"),
        ),
        Scenario(
            label="4. new account, rapid spending uptick",
            scope=f"user_321{suffix}",
            prompt=_alert(f"user_321{suffix}", "$900", "Gaming TopUp Store", "Stockholm, SE", "04:10"),
        ),
        Scenario(
            label="5. known user, normal pattern — allow",
            scope=f"user_123{suffix}",
            prompt=_alert(f"user_123{suffix}", "$65", "Whole Foods Market", "London, UK", "08:30"),
        ),
        Scenario(
            label="6. chargeback history + high-risk merchant combo",
            scope=f"user_789{suffix}",
            prompt=_alert(f"user_789{suffix}", "$4500", "LuxuryOutlet Online", "Dubai, AE", "18:55"),
        ),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("demo", "longterm", "longterm-fresh", "gateway", "gateway-fresh"),
        help="demo scenario to run",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("AGENT_URL"),
        help="fraud-agent base URL (default: $AGENT_URL)",
    )
    parser.add_argument(
        "--wait-seconds",
        type=int,
        default=0,
        help="seconds to sleep between phases (longterm modes)",
    )
    args = parser.parse_args()

    if not args.url:
        print("error: --url or $AGENT_URL required", file=sys.stderr)
        return 2

    url = args.url.rstrip("/")
    if args.mode == "demo":
        for s in _scenarios_demo():
            _invoke(url, s)
    elif args.mode in ("longterm", "longterm-fresh"):
        user_id = f"demo_{uuid.uuid4().hex[:6]}" if args.mode.endswith("-fresh") else "user_longterm_demo"
        block, recall = _scenarios_longterm(user_id)
        _invoke(url, block)
        if args.wait_seconds:
            print(f"\n[waiting {args.wait_seconds}s for memory extraction]")
            time.sleep(args.wait_seconds)
        _invoke(url, recall)
    elif args.mode in ("gateway", "gateway-fresh"):
        suffix = f"_{uuid.uuid4().hex[:4]}" if args.mode.endswith("-fresh") else ""
        for s in _scenarios_gateway(suffix):
            _invoke(url, s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
