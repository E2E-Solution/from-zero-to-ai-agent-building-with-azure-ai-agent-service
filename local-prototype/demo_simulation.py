"""Stage 1 demo client — drives the local hosted-agent server.

POSTs the canonical impossible-travel fraud alert to ``/responses`` on
``http://localhost:8088`` (the same shape Foundry's hosted-agent runtime
serves in production) and prints the model's verdict.

Boot the server first:

    uv run python server.py

…or run ``./run.sh`` which orchestrates both.
"""

from __future__ import annotations

import os
import time

import requests

NEW_TRANSACTION_EVENT = """\
ALERT: New Transaction Attempt
User ID: user_123
Amount: $2000
Merchant: Electronics Store
Location: Tokyo, Japan
Time: 09:15
"""

SERVER_URL = os.environ.get("LOCAL_AGENT_URL", "http://localhost:8088")
READINESS_TIMEOUT_S = int(os.environ.get("LOCAL_AGENT_READY_TIMEOUT", "600"))


def wait_for_readiness() -> None:
    """Poll ``/readiness`` until the server reports healthy or we time out.

    First boot can take a while because Foundry Local downloads the model
    on the first request — give it enough headroom.
    """
    deadline = time.monotonic() + READINESS_TIMEOUT_S
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            r = requests.get(f"{SERVER_URL}/readiness", timeout=2)
            if r.ok:
                return
        except requests.RequestException as e:
            last_err = e
        time.sleep(2)
    raise RuntimeError(
        f"Server at {SERVER_URL} did not become ready within "
        f"{READINESS_TIMEOUT_S}s (last error: {last_err})"
    )


def main() -> None:
    print(f"--- WAITING FOR LOCAL HOSTED-AGENT SERVER ({SERVER_URL}) ---")
    wait_for_readiness()
    print("Server ready.\n")

    print("--- INCOMING EVENT STREAM ---")
    print(NEW_TRANSACTION_EVENT)
    print("-----------------------------\n")
    print("AGENT ACTIVATED. POST /responses...\n")

    r = requests.post(
        f"{SERVER_URL}/responses",
        json={"input": NEW_TRANSACTION_EVENT, "stream": False},
        timeout=300,
    )
    r.raise_for_status()
    body = r.json()

    # The Responses-protocol payload mirrors OpenAI's: ``output_text`` is the
    # convenience accessor, ``output`` carries the structured turn list.
    text = body.get("output_text")
    if not text and isinstance(body.get("output"), list):
        chunks: list[str] = []
        for item in body["output"]:
            for c in item.get("content", []) or []:
                if c.get("type") == "output_text" and c.get("text"):
                    chunks.append(c["text"])
        text = "\n".join(chunks)

    print(text or body)
    print("\n--- ANALYSIS COMPLETE ---")


if __name__ == "__main__":
    main()
