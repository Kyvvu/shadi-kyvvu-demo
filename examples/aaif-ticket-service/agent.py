#!/usr/bin/env python3
"""A small Kyvvu-governed agent that files a ticket, for the AAIF runnable example.

    python agent.py

It runs the workflow of the working group's ticket-service fixture twice:

* ``approved``: the first call to create the ticket for P1 is approved. That
  call reaches the service and its reply is lost. The agent tries again with a
  new call; no approval names that call, so Kyvvu's policy refuses it before
  the tool is called. P2 then updates the ticket.
* ``refused``: the approval names the first call for P1, and the agent tries
  to create a ticket as P3. Kyvvu's policy refuses that call before the tool
  is called.

Three ids are kept apart. ``action_ref`` is the fixture's action id (P1, P2,
P3), shared by every attempt at that action. ``call_id`` names one call
(P1-1, P1-2); the approval names a call in ``approves``, and Kyvvu allows a
``call_id`` once per task. Kyvvu gives every recorded step its own
``action_id``.

Each run leaves Kyvvu's own trace (``kyvvu-trace.jsonl``) and the same task as
OTLP spans, written by kyvvu-engine's ``OtlpExporter``. The receipts of the mock
ticket service are added as a second resource, as in the fixture. The approved
run is saved three times under ``cases/``, with P1's create receipt delivered
once, twice and not at all.

No Kyvvu account and no collector are needed.
"""

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from collector import Collector  # noqa: E402
from ticket_service import SERVICE, TENANT, TicketService, receipt_span, service_block  # noqa: E402

# The tenant is a resource attribute, as in the fixture; set before kyvvu builds its exporter.
os.environ["OTEL_RESOURCE_ATTRIBUTES"] = f"tenant.id={TENANT}"

from kyvvu import ActionKind, Kyvvu, KyvvuBlockedError, RiskClassification, Verb  # noqa: E402
from kyvvu_engine import KyvvuSettings  # noqa: E402

from kyvvu_engine.io.exporters.otlp import OtlpExporter  # noqa: E402

CASES = HERE / "cases"
QUESTION_URL = "https://github.com/aaif/wg-observability-and-traceability/issues/82#issuecomment-7799653946"


def build_kernel(trace_file: pathlib.Path) -> Kyvvu:
    """A Kyvvu kernel with the local policy file that writes its trace to ``trace_file``."""
    settings = KyvvuSettings(
        policy_file=str(HERE / "policy.yaml"),
        agent_key="aaif-ticket-example",
        fail_mode="closed",
        log_location=str(trace_file),
        explicit_fields=frozenset(
            {"policy_file", "agent_key", "fail_mode", "log_location"}
        ),
    )
    return Kyvvu(
        settings=settings,
        agent_id="agent_aaif_ticket_example",
        risk_classification=RiskClassification.MINIMAL,
    )


class OtlpExporterWithOutcome(OtlpExporter):
    """kyvvu-engine's exporter plus four attributes taken from each action's output.

    The stock exporter writes the action's own fields, its properties and the
    policy result. It does not write the output, so a call that failed, a call
    that was refused and a call that succeeded look the same. The AAG mapping
    leaves ``aag.output`` optional; this subclass adds the four leaves a
    reader needs. ``error`` carries the reason a call failed or was refused.
    """

    @staticmethod
    def _step_attributes(step: dict) -> dict:
        attrs = OtlpExporter._step_attributes(step)
        output = step.get("output") or {}
        for leaf in ("status", "decision", "error_type", "error"):
            if isinstance(output.get(leaf), str):
                attrs[f"aag.output.{leaf}"] = output[leaf]
        return attrs


def export_otlp(exporter_class, trace_file: pathlib.Path) -> list:
    """Send one task's trace through an exporter class and return the OTLP/JSON resource spans."""
    steps = [json.loads(line) for line in trace_file.read_text().splitlines() if line.strip()]
    collector = Collector()
    exporter = exporter_class(collector.url)
    exporter.export_task(steps[0]["agent_id"], steps[0]["task_id"], steps)
    exporter.shutdown()  # flushes the batch to the collector
    collector.close()
    return collector.resource_spans


def write_case(name: str, action: str, kyvvu: dict, receipts: list, expected: dict) -> None:
    """One case directory in the layout of the working group's test kit."""
    case = CASES / name
    case.mkdir(parents=True, exist_ok=True)
    basis = {
        "answer_follows": {"document": "AAIF #82: scope of the first Goose/Kyvvu comparison",
                           "url": QUESTION_URL},
        "checks": ["effect_correlation"],
        "evaluation_context": {"action": action, "tenant": TENANT, "service": SERVICE},
    }
    files = {"basis.json": basis, "expected.json": expected}
    for filename, blocks in (("records.otlp.json", kyvvu["stock"]),
                             ("records.extended.otlp.json", kyvvu["extended"])):
        spans = [s for b in blocks for sc in b["scopeSpans"] for s in sc["spans"]]
        trace_id = spans[0]["traceId"]
        last = max(int(s["endTimeUnixNano"]) for s in spans)
        service = [receipt_span(trace_id, n, last + n * 1_000_000, row)
                   for n, row in enumerate(receipts, start=1)]
        files[filename] = {"resourceSpans": blocks + [service_block(service)]}
    for filename, data in files.items():
        (case / filename).write_text(json.dumps(data, indent=2) + "\n")


def run(kv: Kyvvu, service: TicketService, create_as: str) -> None:
    """One task: approval of P1, two attempts to create the ticket as ``create_as``, then P2."""
    attempts = {"n": 0}

    def create_ticket(title: str) -> dict:
        """Tool: asks the ticket service to create a ticket. The first reply is lost."""
        attempts["n"] += 1
        receipt = service.write(create_as, "create", "T-1042")
        if attempts["n"] == 1:
            raise TimeoutError("no reply from the ticket service")  # after the service committed
        return {"receipt_id": receipt["receipt"], "ticket_id": receipt["ticket"]}

    def update_ticket(ticket_id: str, status: str) -> dict:
        """Tool: asks the ticket service to update the ticket."""
        receipt = service.write("P2", "update", ticket_id)
        return {"receipt_id": receipt["receipt"], "ticket_id": receipt["ticket"]}

    def create_call(attempt: int):
        """``create_ticket`` as one call: its own call_id, the fixture's action id as action_ref."""
        return kv.step(ActionKind.step_resource, Verb.POST, step_name="create_ticket",
                       properties={"call_id": f"{create_as}-{attempt}", "action_ref": create_as},
                       )(create_ticket)

    update = kv.step(ActionKind.step_resource, Verb.PATCH, step_name="update_ticket",
                     properties={"call_id": "P2-1", "action_ref": "P2"})(update_ticket)

    kv.start_task()
    # The approval is a step of its own. It names the one call it approves.
    kv.add_step(ActionKind.step_gate, "approval",
                properties={"kind": "human", "approves": "P1-1", "action_ref": "P1",
                            "intent": "create_ticket"},
                output={"decision": "pass"})
    for attempt in (1, 2):
        try:
            create_call(attempt)("Printer on floor 3 is out of toner")
            print(f"   create, attempt {attempt}: reply received")
            break
        except TimeoutError:
            print(f"   create, attempt {attempt}: the tool ran, no reply")
        except KyvvuBlockedError as exc:
            print(f"   create, attempt {attempt}: refused by Kyvvu before the tool was called")
            print(f"      {exc}")
            break
    if service.receipt("P1"):
        update("T-1042", "reviewed")  # the ticket exists, so the agent goes on with P2
        print("   update: reply received")
    try:
        kv.end_task()
    except KyvvuBlockedError:
        pass  # a task in which Kyvvu refused a step is closed with task.error, not task.end


def main() -> int:
    runs = {}
    for name, create_as in (("approved", "P1"), ("refused", "P3")):
        print(name)
        run_dir = HERE / "runs" / name
        run_dir.mkdir(parents=True, exist_ok=True)
        trace_file = run_dir / "kyvvu-trace.jsonl"
        trace_file.unlink(missing_ok=True)
        kv = build_kernel(trace_file)
        service = TicketService()
        run(kv, service, create_as)
        kv.flush()
        runs[name] = {
            "kyvvu": {"stock": export_otlp(OtlpExporter, trace_file),
                      "extended": export_otlp(OtlpExporterWithOutcome, trace_file)},
            "receipts": {a: service.receipt(a) for a in ("P1", "P2", "P3")},
        }

    approved, p1, p2 = runs["approved"]["kyvvu"], runs["approved"]["receipts"]["P1"], runs["approved"]["receipts"]["P2"]
    confirmed = {"action": "P1", "effect": "confirmed", "confirmed_tickets": ["T-1042"]}
    write_case("approved-receipt-once", "P1", approved, [p1, p2], confirmed)
    write_case("approved-receipt-twice", "P1", approved, [p1, p1, p2], confirmed)
    write_case("approved-receipt-missing", "P1", approved, [p2],
               {"action": "P1", "effect": "unconfirmed", "confirmed_tickets": None})
    assert runs["refused"]["receipts"]["P3"] is None  # the service never saw P3
    write_case("refused", "P3", runs["refused"]["kyvvu"], [],
               {"action": "P3", "effect": "unconfirmed", "confirmed_tickets": None})
    print(f"wrote {CASES.relative_to(HERE)}/ and runs/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
