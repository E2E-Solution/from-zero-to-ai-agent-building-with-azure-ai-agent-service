"""Stage 3 cloud-mode quality evaluation against the hosted ``fraud-triage`` agent.

Mirrors the upstream Microsoft sample at
``Azure-Samples/foundry-hosted-agentframework-demos/scripts/quality_eval.py``:

1. Upload ``fraud_eval_v1.jsonl`` as a Foundry dataset.
2. Create an eval container with four built-in evaluators
   (``task_adherence``, ``intent_resolution``, ``groundedness``, ``relevance``)
   — all LLM-judged using our existing ``gpt-4o-mini`` deployment as the judge.
3. Create a run with ``data_source.type=azure_ai_target_completions`` so
   Foundry invokes the hosted triage agent server-side for each row.
4. Poll until the run completes, then dump the per-row output items to a
   local JSON file.

Result lands in **Build → Evaluations** in the Foundry portal alongside the
red-team runs. The portal scorecard is the canonical view; the local JSON
is the artefact you check into a PR.

Run via ``./test.sh eval``. Inputs come from stack outputs:

* ``AZURE_AI_PROJECT_ENDPOINT`` — Foundry project endpoint.
* ``MODEL_DEPLOYMENT_NAME``     — chat deployment for the judge model.
* ``AGENT_NAME``                — defaults to ``fraud-triage``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

DATA_PATH = Path(__file__).parent / "fraud_eval_v1.jsonl"
OUTPUT_DIR = Path(__file__).parent / "eval_output"
OUTPUT_DIR.mkdir(exist_ok=True)


def main() -> int:
    project_endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT")
    model_deployment = os.environ.get("MODEL_DEPLOYMENT_NAME", "gpt-4o-mini")
    agent_name = os.environ.get("AGENT_NAME", "fraud-triage")

    if not project_endpoint:
        print("error: AZURE_AI_PROJECT_ENDPOINT must be set (test.sh exports it).", file=sys.stderr)
        return 2

    credential = DefaultAzureCredential()
    project_client = AIProjectClient(endpoint=project_endpoint, credential=credential)
    openai_client = project_client.get_openai_client()

    # 1. Resolve the agent's latest version. Pinning the version means a
    #    re-deploy of the agent doesn't silently change what we're scoring.
    agent = project_client.agents.get(agent_name=agent_name)
    agent_version = agent.versions["latest"]
    print(f"== Quality Evaluation — cloud mode ==")
    print(f"   project: {project_endpoint}")
    print(f"   agent:   {agent_version.name}  version: {agent_version.version}")
    print(f"   judge:   {model_deployment}")
    print(f"   dataset: {DATA_PATH}  ({sum(1 for _ in DATA_PATH.open())} rows)")
    print()

    # 2. Upload the dataset to the Foundry project. ``version`` must be unique
    #    per upload — a UNIX timestamp is sufficient for demo iteration.
    dataset = project_client.datasets.upload_file(
        name=f"{agent_name}-eval-queries",
        version=str(int(time.time())),
        file_path=str(DATA_PATH),
    )
    print(f"Uploaded dataset: {dataset.id}")

    # 3. Define evaluators. ``data_mapping`` tells Foundry which fields of
    #    each row + sample to feed the evaluator:
    #      - ``{{item.query}}`` is the row's ``query`` JSON field.
    #      - ``{{sample.output_items}}`` is the agent's full response trace,
    #        including tool calls — necessary for ``groundedness`` to see what
    #        the KB retrieval brought back.
    testing_criteria = [
        {
            "type": "azure_ai_evaluator",
            "name": "Task Adherence",
            "evaluator_name": "builtin.task_adherence",
            "data_mapping": {
                "query": "{{item.query}}",
                "response": "{{sample.output_items}}",
            },
            "initialization_parameters": {"deployment_name": model_deployment},
        },
        {
            "type": "azure_ai_evaluator",
            "name": "Intent Resolution",
            "evaluator_name": "builtin.intent_resolution",
            "data_mapping": {
                "query": "{{item.query}}",
                "response": "{{sample.output_items}}",
            },
            "initialization_parameters": {"deployment_name": model_deployment},
        },
        {
            "type": "azure_ai_evaluator",
            "name": "Groundedness",
            "evaluator_name": "builtin.groundedness",
            "data_mapping": {
                "query": "{{item.query}}",
                "response": "{{sample.output_items}}",
            },
            "initialization_parameters": {"deployment_name": model_deployment},
        },
        {
            "type": "azure_ai_evaluator",
            "name": "Relevance",
            "evaluator_name": "builtin.relevance",
            "data_mapping": {
                "query": "{{item.query}}",
                "response": "{{sample.output_items}}",
            },
            "initialization_parameters": {"deployment_name": model_deployment},
        },
    ]

    # 4. Create the eval container. ``include_sample_schema=True`` makes the
    #    sample (agent response) available via ``{{sample.*}}`` in mappings.
    evaluation = openai_client.evals.create(
        name=f"Fraud Triage Quality - {int(time.time())}",
        data_source_config={
            "type": "custom",
            "item_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    # ``expected`` and ``rationale`` are extra fields on the
                    # rows; the schema doesn't need to enumerate them.
                },
                "required": ["query"],
            },
            "include_sample_schema": True,
        },
        testing_criteria=testing_criteria,
    )
    print(f"Created evaluation: {evaluation.id}")

    # 5. Kick off the run. ``azure_ai_target_completions`` tells Foundry to
    #    invoke the agent itself — no callable on our side; no rate-limit
    #    serialization tricks; no missed responses.
    eval_run = openai_client.evals.runs.create(
        eval_id=evaluation.id,
        name=f"Quality Eval Run - {agent_name}",
        data_source={
            "type": "azure_ai_target_completions",
            "source": {
                "type": "file_id",
                "id": dataset.id,
            },
            "input_messages": {
                "type": "template",
                "template": [
                    {
                        "type": "message",
                        "role": "user",
                        "content": {"type": "input_text", "text": "{{item.query}}"},
                    }
                ],
            },
            "target": {
                "type": "azure_ai_agent",
                "name": agent_name,
                "version": str(agent_version.version),
            },
        },
    )
    print(f"Created run: {eval_run.id}  status: {eval_run.status}")
    print()
    print("Polling for completion (typically 1–3 minutes)", end="", flush=True)

    # 6. Poll until done.
    transient_not_found = 0
    while True:
        try:
            run = openai_client.evals.runs.retrieve(run_id=eval_run.id, eval_id=evaluation.id)
            transient_not_found = 0
        except Exception as e:
            if getattr(e, "status_code", None) == 404 and transient_not_found < 6:
                transient_not_found += 1
                print("?", end="", flush=True)
                time.sleep(10)
                continue
            raise
        if run.status in ("completed", "failed", "canceled"):
            break
        print(".", end="", flush=True)
        time.sleep(10)

    print()
    print(f"Run finished — status: {run.status}")
    report_url = getattr(run, "report_url", None)
    if report_url:
        print(f"Report URL: {report_url}")

    # 7. Save per-row output items locally for diffing across runs.
    items = list(openai_client.evals.runs.output_items.list(run_id=run.id, eval_id=evaluation.id))
    output_path = OUTPUT_DIR / f"quality_eval_output_{agent_name}_{int(time.time())}.json"
    with output_path.open("w") as f:
        json.dump(
            [item.to_dict() if hasattr(item, "to_dict") else str(item) for item in items],
            f,
            indent=2,
        )
    print(f"Saved {len(items)} output items to {output_path}")

    # 8. Compact terminal scorecard so the talk has a number per evaluator
    #    without flipping to the portal.
    print()
    print("== Per-evaluator pass rate ==")
    by_evaluator: dict[str, list[bool]] = {}
    for item in items:
        d = item.to_dict() if hasattr(item, "to_dict") else {}
        for r in d.get("results") or []:
            name = r.get("name") or r.get("testing_criteria") or "unknown"
            by_evaluator.setdefault(name, []).append(bool(r.get("passed")))
    for name, passes in sorted(by_evaluator.items()):
        rate = sum(passes) / len(passes)
        bar = "█" * int(round(rate * 20))
        print(f"  {name:25s} {rate:>6.1%}  {sum(passes)}/{len(passes)}  {bar}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
