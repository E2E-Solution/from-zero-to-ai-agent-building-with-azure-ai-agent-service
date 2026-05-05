"""Stage 3 demo runner — two modes, one coherent story per agent.

* ``agents`` — exercises the **MAF hosted ``fraud-triage`` agent**. Six calls in
  one talk-track:

    1. block (impossible-travel + crypto merchant)
    2. same-user follow-up — should short-circuit on memory
    3. ── NEW SESSION ── boundary
    4. cross-session recall — same user, fresh conversation
    5. clean profile (different user) — allow
    6. medium-risk velocity (different user) — block

  Together these cover: MCP risk + block path, in-session memory, cross-session
  recall, allow path, and a second block. Replaces the older ``demo`` /
  ``longterm`` / ``longterm-fresh`` / ``gateway`` / ``gateway-fresh`` modes.

* ``gateway`` — exercises the **declarative ``fraud-gateway-agent``** behind
  APIM. Bursts ``GOVERNED_BURST`` concurrent calls; APIM's 5/30s policy
  produces ``HTTP 429 Too Many Requests`` on the overshoot. Replaces the
  older ``gateway-governed`` mode (the only governed mode that hits this
  agent — the old ``gateway`` mode confusingly hit triage).

Use ``--fresh`` on either mode to suffix all user-IDs with a per-run uuid so
re-runs don't pollute prior memory.

Endpoint + scope wiring:

* ``agents``: ``AGENT_URL`` env var or ``--url`` = Triage's Responses URL
  (e.g. ``https://<account>.services.ai.azure.com/api/projects/<project>/agents/fraud-triage/endpoint/protocols/openai/v1/responses``).
* ``gateway``: ``AZURE_AI_PROJECT_ENDPOINT`` env var or ``--project-endpoint``
  = Foundry data-plane endpoint, plus ``--agent-name`` (default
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
FOUNDRY_SCOPE = "https://ai.azure.com/.default"

# ANSI colour for the on-stage banners. Disabled when stdout isn't a tty.
_USE_COLOUR = sys.stdout.isatty()
_GREEN = "\033[32m" if _USE_COLOUR else ""
_RED = "\033[31m" if _USE_COLOUR else ""
_YELLOW = "\033[33m" if _USE_COLOUR else ""
_CYAN = "\033[36m" if _USE_COLOUR else ""
_BOLD = "\033[1m" if _USE_COLOUR else ""
_RESET = "\033[0m" if _USE_COLOUR else ""

_CREDENTIAL = None


def _bearer() -> str:
    """Lazy DefaultAzureCredential; the credential caches internally."""
    global _CREDENTIAL
    if _CREDENTIAL is None:
        from azure.identity import DefaultAzureCredential

        _CREDENTIAL = DefaultAzureCredential()
    return _CREDENTIAL.get_token(FOUNDRY_SCOPE).token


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


def _responses_url(base: str) -> str:
    """Normalize a Triage/agent base URL to the working POST target.

    Foundry hosted-agent Responses endpoints expect path
    ``.../endpoint/protocols/openai/responses?api-version=v1``. The Pulumi
    stack still exports the older ``/openai/v1/responses`` form that the
    data plane no longer accepts (HTTP 400 "API version not supported").
    Translate so the runner works against either form without redeploying.
    """
    base = base.rstrip("/")
    legacy_suffix = "/openai/v1/responses"
    if base.endswith(legacy_suffix):
        base = base[: -len(legacy_suffix)] + "/openai/responses"
    if not base.endswith("/responses"):
        base += "/responses"
    if "?" not in base:
        base += "?api-version=v1"
    elif "api-version=" not in base:
        base += "&api-version=v1"
    return base


def _invoke(url: str, scenario: Scenario) -> str:
    print(f"\n── {scenario.label} ──────────────────────────────────")
    print(scenario.prompt.rstrip())
    print("──")
    headers = {
        "Authorization": f"Bearer {_bearer()}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.post(
            _responses_url(url),
            headers=headers,
            # agent_session_id is the field Foundry's hosted-agent runtime
            # honours for session affinity (priority 1 in
            # azure.ai.agentserver.responses.hosting._request_parsing
            # ._resolve_session_id). Same scope across calls = same
            # session_id = same memory bucket.
            json={"input": scenario.prompt, "agent_session_id": scenario.scope},
        )
        r.raise_for_status()
        data = r.json()
    text = data.get("output_text") or _extract_output_text(data)
    print(text)
    return text


def _extract_output_text(data: dict) -> str:
    """Pull text from the structured ``output`` array.

    Newer Foundry hosted-agent responses don't include the top-level
    ``output_text`` shortcut, so we walk the typed message blocks.
    """
    chunks: list[str] = []
    for item in data.get("output", []) or []:
        if item.get("type") != "message":
            continue
        for piece in item.get("content", []) or []:
            t = piece.get("text")
            if t:
                chunks.append(t)
    return "\n".join(chunks)


def _agents_scenarios(suffix: str) -> list[Scenario]:
    """Six calls that tell the full triage-agent story end-to-end.

    Same-user pairs share a scope so memory shorts-circuits the second hit
    where designed to. The (3) marker is rendered separately as the
    ── NEW SESSION ── banner.
    """
    primary = f"user_123{suffix}"
    clean = f"user_456{suffix}"
    velocity = f"user_789{suffix}"
    return [
        Scenario(
            label=f"1. impossible travel — block card for {primary}",
            scope=primary,
            prompt=_alert(primary, "$2000", "CryptoExchange123", "Tokyo, Japan", "09:15"),
        ),
        Scenario(
            label=f"2. same-user follow-up — memory should short-circuit {primary}",
            scope=primary,
            prompt=_alert(primary, "$25", "Starbucks", "London, UK", "11:00"),
        ),
        # The third call lives outside this list — it's bracketed by the
        # ── NEW SESSION ── banner so the audience sees the boundary.
        Scenario(
            label=f"4. cross-session recall — fresh conversation, same {primary}",
            scope=primary,
            prompt=_alert(primary, "$40", "Whole Foods Market", "London, UK", "12:20"),
        ),
        Scenario(
            label=f"5. clean profile — allow ({clean})",
            scope=clean,
            prompt=_alert(clean, "$350", "Whole Foods Market", "London, UK", "14:30"),
        ),
        Scenario(
            label=f"6. medium-risk velocity — block ({velocity})",
            scope=velocity,
            prompt=_alert(velocity, "$1800", "Overseas Electronics", "Paris, FR", "21:05"),
        ),
    ]


def _run_agents(url: str, suffix: str) -> None:
    scenarios = _agents_scenarios(suffix)
    # Calls 1-2: same-session block + short-circuit attempt.
    for index, s in enumerate(scenarios[:2]):
        _invoke(url, s)
        if index == 0:
            time.sleep(3)
    # Banner makes the cross-session boundary obvious on stage.
    print(
        f"\n{_CYAN}{_BOLD}── NEW SESSION (cross-session memory recall) ──{_RESET}\n"
    )
    # Calls 3-5: new-session recall, then clean + velocity scenarios.
    for s in scenarios[2:]:
        _invoke(url, s)


def _invoke_governed(project_endpoint: str, agent_name: str, prompt: str) -> tuple[int, str]:
    """Single Responses-API call against the declarative governed agent.

    Returns ``(status, text)``. ``429`` is expected under APIM rate-limit.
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
    except Exception as e:
        status = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", 0)
        return int(status or 0), str(e)


def _invoke_gateway_apim(gateway_url: str, subscription_key: str, agent_name: str, prompt: str, scope: str) -> tuple[int, str]:
    """Single Responses-API call through the APIM UI gateway."""
    url = f"{gateway_url.rstrip('/')}/agents/{agent_name}/responses"
    headers = {
        "Ocp-Apim-Subscription-Key": subscription_key,
        "Authorization": f"Bearer {_bearer()}",
        "Content-Type": "application/json",
    }
    payload = {"input": prompt}
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            response = client.post(url, headers=headers, json=payload)
        if response.status_code != 200:
            return response.status_code, response.text
        data = response.json()
        return 200, data.get("output_text") or _extract_output_text(data) or str(data)
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", 0)
        return int(status or 0), str(e)


def _run_gateway(
    project_endpoint: str,
    agent_name: str,
    suffix: str,
    *,
    gateway_url: str | None = None,
    subscription_key: str | None = None,
) -> None:
    """Hammer the governed agent until APIM starts returning 429."""
    print("\n== Governed agent gateway demo ==")
    if gateway_url and subscription_key:
        print(f"   gateway: {gateway_url}")
    else:
        print(f"   project: {project_endpoint}")
    print(f"   agent:   {agent_name}")
    print(f"   burst:   {GOVERNED_BURST} concurrent requests")
    print("   policy:  5 calls per 30 s → expect some 429s\n")

    user = f"user_gateway_demo{suffix}"
    prompt = _alert(user, "$2500", "CryptoExchange123", "Tokyo, Japan", "09:15")
    ok = blocked = other = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=GOVERNED_BURST) as pool:
        if gateway_url and subscription_key:
            futures = [
                pool.submit(_invoke_gateway_apim, gateway_url, subscription_key, agent_name, prompt, user)
                for _ in range(GOVERNED_BURST)
            ]
        else:
            futures = [
                pool.submit(_invoke_governed, project_endpoint, agent_name, prompt)
                for _ in range(GOVERNED_BURST)
            ]
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            status, body = fut.result()
            if status == 200:
                ok += 1
                print(f"   [{i:02d}] {_GREEN}✅ 200 OK{_RESET}   {body[:80]}")
            elif status == 429:
                blocked += 1
                print(
                    f"   [{i:02d}] {_RED}{_BOLD}🚫 429 RATE-LIMITED{_RESET} "
                    f"{_RED}— APIM rate-limit fired (retry after 30s){_RESET}"
                )
            else:
                other += 1
                print(f"   [{i:02d}] {_YELLOW}{status or '?'}{_RESET}  {body[:160]}")

    print(
        f"\nSummary: {_GREEN}{ok} OK{_RESET}, "
        f"{_RED}{blocked} throttled (429){_RESET}, {other} other"
    )
    if blocked == 0:
        print(
            "note: no 429s — either the APIM policy hasn't propagated yet (wait ~2 min),\n"
            "      or the preview MCP-governance routing isn't active for this tool."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("agents", "gateway"),
        help="`agents` exercises the hosted triage agent; "
             "`gateway` bursts the declarative governed agent through APIM.",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Suffix user-IDs with a per-run uuid so re-runs don't see prior memory.",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("AGENT_URL"),
        help="Triage Responses URL (default: $AGENT_URL). Required for `agents`.",
    )
    parser.add_argument(
        "--project-endpoint",
        default=os.environ.get("AZURE_AI_PROJECT_ENDPOINT"),
        help="Foundry data-plane endpoint (default: $AZURE_AI_PROJECT_ENDPOINT). Required for `gateway`.",
    )
    parser.add_argument(
        "--agent-name",
        default=os.environ.get("GOVERNED_AGENT_NAME", "fraud-gateway-agent"),
        help="Governed agent name (default: $GOVERNED_AGENT_NAME or 'fraud-gateway-agent').",
    )
    parser.add_argument(
        "--gateway-url",
        default=os.environ.get("UI_API_BASE_URL"),
        help="APIM gateway API base URL, e.g. https://<apim>.azure-api.net/foundry.",
    )
    parser.add_argument(
        "--subscription-key",
        default=os.environ.get("UI_SUBSCRIPTION_KEY"),
        help="APIM subscription key for the gateway API.",
    )
    args = parser.parse_args()

    suffix = f"_{uuid.uuid4().hex[:6]}" if args.fresh else ""

    if args.mode == "gateway":
        if not args.project_endpoint:
            print("error: --project-endpoint or $AZURE_AI_PROJECT_ENDPOINT required", file=sys.stderr)
            return 2
        _run_gateway(
            args.project_endpoint.rstrip("/"),
            args.agent_name,
            suffix,
            gateway_url=args.gateway_url,
            subscription_key=args.subscription_key,
        )
        return 0

    # mode == "agents"
    if not args.url:
        print("error: --url or $AGENT_URL required", file=sys.stderr)
        return 2
    _run_agents(args.url, suffix)
    return 0


if __name__ == "__main__":
    sys.exit(main())
