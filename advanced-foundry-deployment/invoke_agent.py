"""Stage 3 demo runner — hits the container-hosted fraud agent + the
Foundry-hosted governed agent.

Modes that hit the **MAF container** on ACA (via its ``/responses`` wrapper):

* ``demo`` — one session, five scenarios. Short-term context lets the
  agent remember "already blocked" for a user seen earlier.
* ``longterm`` / ``longterm-fresh`` — two-phase cross-session memory recall.
* ``gateway`` / ``gateway-fresh`` — six MCP-heavy scenarios.

Mode that hits the **Foundry-hosted declarative agent** (routes through APIM):

* ``gateway-governed`` — invokes the ``fraud-gateway-agent`` via the
  Foundry Responses API with concurrent requests. The APIM rate-limit
  policy (5 calls / 30 s) triggers HTTP 429 after the first burst, proving
  the gateway is in the path.

Endpoint + scope wiring:

* Container modes: ``AGENT_URL`` env var or ``--url`` = fraud-agent ACA base URL.
* Governed mode: ``AZURE_AI_PROJECT_ENDPOINT`` env var or ``--project-endpoint``
  = Foundry data-plane endpoint, plus ``--agent-name`` (default:
  ``fraud-gateway-agent``).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import sys
import time
import uuid
from dataclasses import dataclass

import httpx

TIMEOUT = 180.0
GOVERNED_BURST = 12  # concurrent hits — overshoots the 5/30s APIM rule by ~2.4x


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


def _invoke_governed(project_endpoint: str, agent_name: str, prompt: str) -> tuple[int, str]:
    """Single Responses-API call against the declarative governed agent.

    Returns (status_code, text). 429 is expected under APIM rate-limit.
    """
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    credential = DefaultAzureCredential()
    project = AIProjectClient(endpoint=project_endpoint, credential=credential)
    openai = project.get_openai_client()
    try:
        response = openai.responses.create(
            input=prompt,
            extra_body={
                "agent_reference": {"name": agent_name, "type": "agent_reference"},
            },
        )
        return 200, getattr(response, "output_text", "") or str(response)
    except Exception as e:  # httpx / openai errors carry .status_code
        status = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", 0)
        return int(status or 0), str(e)


def _run_governed_demo(project_endpoint: str, agent_name: str) -> None:
    """Hammer the governed agent until APIM starts returning 429."""
    print(f"\n== Governed agent demo ==")
    print(f"   project: {project_endpoint}")
    print(f"   agent:   {agent_name}")
    print(f"   burst:   {GOVERNED_BURST} concurrent requests")
    print(f"   policy:  5 calls per 30 s → expect some 429s\n")

    prompt = _alert("user_gateway_demo", "$2500", "CryptoExchange123", "Tokyo, Japan", "09:15")
    ok = blocked = other = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=GOVERNED_BURST) as pool:
        futures = [
            pool.submit(_invoke_governed, project_endpoint, agent_name, prompt)
            for _ in range(GOVERNED_BURST)
        ]
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            status, body = fut.result()
            if status == 200:
                ok += 1
                print(f"   [{i:02d}] 200 OK  {body[:80]}")
            elif status == 429:
                blocked += 1
                print(f"   [{i:02d}] 429 Too Many Requests — APIM rate-limit fired")
            else:
                other += 1
                print(f"   [{i:02d}] {status or '?'}  {body[:160]}")

    print(f"\nSummary: {ok} OK, {blocked} throttled (429), {other} other")
    if blocked == 0:
        print(
            "note: no 429s — either the APIM policy hasn't propagated yet (wait ~2 min),\n"
            "      or the preview MCP-governance routing isn't active for this tool."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=(
            "demo",
            "longterm",
            "longterm-fresh",
            "gateway",
            "gateway-fresh",
            "gateway-governed",
        ),
        help="demo scenario to run",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("AGENT_URL"),
        help="fraud-agent ACA base URL (default: $AGENT_URL). Required for non-governed modes.",
    )
    parser.add_argument(
        "--project-endpoint",
        default=os.environ.get("AZURE_AI_PROJECT_ENDPOINT"),
        help="Foundry data-plane endpoint (default: $AZURE_AI_PROJECT_ENDPOINT). Required for gateway-governed.",
    )
    parser.add_argument(
        "--agent-name",
        default=os.environ.get("GOVERNED_AGENT_NAME", "fraud-gateway-agent"),
        help="Governed agent name (default: $GOVERNED_AGENT_NAME or 'fraud-gateway-agent').",
    )
    parser.add_argument(
        "--wait-seconds",
        type=int,
        default=0,
        help="seconds to sleep between phases (longterm modes)",
    )
    args = parser.parse_args()

    if args.mode == "gateway-governed":
        if not args.project_endpoint:
            print("error: --project-endpoint or $AZURE_AI_PROJECT_ENDPOINT required", file=sys.stderr)
            return 2
        _run_governed_demo(args.project_endpoint.rstrip("/"), args.agent_name)
        return 0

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
