# Kyvvu run for the AAIF runnable example (ticket service)

This folder is the Kyvvu side of the comparison the AAIF Observability & Traceability working group set up in its [issue on runnable examples](https://github.com/aaif/wg-observability-and-traceability/issues/82#issuecomment-7799653946). The question is: from exported telemetry alone, which action was approved, which attempts ran, and can we confirm that a ticket was created?

It is independent of SHADI and of the rest of this repo.

## Run it

Python 3.12 or newer. No Kyvvu account, no collector.

```bash
git clone https://github.com/Kyvvu/shadi-kyvvu-demo && cd shadi-kyvvu-demo/examples/aaif-ticket-service
python3 -m venv .venv && .venv/bin/pip install kyvvu==2.0.1     # brings kyvvu-engine 2.0.2
.venv/bin/python agent.py                                      # rewrites cases/ and runs/
```

To read the exports with the working group's pinned reader:

```bash
base=https://raw.githubusercontent.com/astrogilda-forks/wg-observability-and-traceability/2cda31d4ce54ef7495c7ed83d683f5b77a4c69f9/test-kit
mkdir -p kit && for f in run.py requirements.txt; do curl -fsS "$base/$f" -o "kit/$f"; done
.venv/bin/pip install -r kit/requirements.txt
.venv/bin/python check.py kit
```

The files in `cases/` and `runs/` in this repo are from a run on 2026-12-23 with kyvvu 2.0.1, kyvvu-engine 2.0.2 and Python 3.13 on Linux. Ids and timestamps differ per run; the answers do not.

## What runs

[`agent.py`](agent.py) is a small Python agent with two declared tools, `create_ticket` and `update_ticket`, and one Kyvvu policy, [`policy.yaml`](policy.yaml): a ticket is created only when the task holds a passed human approval that names this call. The ticket service is the SQLite mock of the working group's [fixture](https://github.com/aaif/wg-observability-and-traceability/issues/82#issuecomment-7571852572), in [`ticket_service.py`](ticket_service.py).

| Run | What happens |
| --- | --- |
| `approved` | The approval names the first call for P1. That call reaches the service, which commits, and the reply is lost. The agent tries again with a new call. No approval names that call, so the policy refuses it before the tool is called. P2 then updates the ticket. |
| `refused` | The approval names the first call for P1. The agent calls `create_ticket` as P3 and the policy refuses it before the tool is called. The service never sees P3. |

Three ids are kept apart:

| Id | Example | What it names |
| --- | --- | --- |
| `properties.action_ref` | P1 | The fixture's action, shared by every attempt at it. The service also uses it as its action id. |
| `properties.call_id` | P1-1, P1-2 | One call. The approval names a call in `properties.approves`, and Kyvvu allows a `call_id` once per task. |
| AAG `action_id` | a UUID | One recorded step, set by Kyvvu. |

An approval covers one call, so the retry is refused by the same policy as P3. A retry that should be allowed gets its own approval.

The `approved` run is saved as three cases, as in the fixture: P1's create receipt delivered once, twice, and not at all. A fourth case holds the `refused` run.

## What is in each case

| File | Content |
| --- | --- |
| `records.otlp.json` | The task as kyvvu-engine's `OtlpExporter` writes it, plus the service's receipts as a second resource. |
| `records.extended.otlp.json` | The same, with four more attributes per action: `aag.output.status`, `aag.output.decision`, `aag.output.error_type`, `aag.output.error`. |
| `basis.json`, `expected.json` | The question and the expected answer about the ticket, in the layout of the working group's test kit. |

`runs/<run>/kyvvu-trace.jsonl` is Kyvvu's own trace of the task, one [AAG](https://github.com/kyvvu/aag) action per line, plus one incident record per refused call. It is the record the policy was evaluated on, and it holds everything named below.

## What the exports show

Output of `check.py`, summarised. "Stock" is `records.otlp.json`, "extended" is `records.extended.otlp.json`.

| Question | Stock export | Extended export | Record that shows it |
| --- | --- | --- | --- |
| Which action was approved? | An approval names the first call for P1; that it passed is not in the export. | P1 approved, for its first call. | The `step.gate` span: `aag.properties.action_ref`, `aag.properties.approves`, and `aag.output.decision` in the extended export. |
| Which attempts ran? | Two `create_ticket` spans for P1. The first was allowed; whether it ran is not in the export. The second was refused by the policy, because no approval names its call. | Attempt 1 ran and failed with a timeout. Attempt 2 was refused before the tool was called. | The `step.resource` spans: `aag.properties.action_ref`, `aag.properties.call_id`, `aag.policy.decision` and `aag.policy.violations`, and `aag.output.status` and `aag.output.error` in the extended export. |
| Was P3 allowed? (`refused`) | Refused; no approval names P3. | The same. | `aag.policy.decision = block` and `aag.policy.violations` on the span. |
| Was a ticket created? | Confirmed for one and for two copies of the create receipt, unconfirmed when it is missing. | The same. | The service's `ticket.create.receipt` span. Nothing in Kyvvu's records can confirm it: the agent only knows its call got no reply. That P1 created no second ticket follows from the service's rule that it writes once per action id ([`ticket_service.py`](ticket_service.py), `write`), not from counting receipts, because a receipt can go missing. |

## What needed an extension, and what stays unknown

- **Outcome of an action.** The stock exporter writes an action's fields, its properties and the policy result, and not its output. A call that failed, a call that was refused and a call that succeeded can then look the same. `OtlpExporterWithOutcome` in `agent.py` adds the four attributes above; the [AAG mapping to OTLP](https://github.com/Kyvvu/AAG/blob/main/docs/otlp-mapping.md) leaves `aag.output` optional.
- **Linking attempts to an action.** The export links both P1 attempts to P1 only through `aag.properties.action_ref`, a property this example sets. Another runtime may name attempts differently, so a reader should keep a row for every observed attempt, also one it cannot link to an approved action.
- **The end of the task.** The export has a span for the task with its ids, but not whether the task ended with `task.end` or `task.error`. That is in `kyvvu-trace.jsonl` only.
- **Export to a collector.** Without a Kyvvu platform registration, kyvvu-engine sends metadata only to a remote endpoint, and that leaves out the properties used here. This example therefore writes the trace to a local file and passes it to the engine's exporter itself, with a small local receiver ([`collector.py`](collector.py)) that saves the result as OTLP/JSON.
- **The pinned reader** accepts string, bool and int attributes. kyvvu-engine also writes arrays (`aag.policy.rules`) and doubles (`kyvvu.eval.risk_score`), so `check.py` replaces the reader's `_value` helper and leaves the rest unchanged.
- **Who approved.** The approval is scripted. The export shows that an approval for P1 was recorded, not who gave it.
