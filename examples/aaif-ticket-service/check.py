#!/usr/bin/env python3
"""Read the cases in ``cases/`` and print what each export supports.

    python check.py /path/to/test-kit      # the directory that holds the pinned run.py

Two checks, both from the exported records only:

1. Was a ticket created? This uses the ``reference`` reader of the working
   group's test kit, unchanged, and compares with ``expected.json``. That reader
   accepts string, bool and int attributes only, and kyvvu-engine also writes
   arrays and doubles, so its ``_value`` helper is replaced here by one that
   accepts every OTLP value kind.
2. Which action was approved, and which attempts ran? Read from Kyvvu's spans,
   for the stock export and for the extended one.
"""

import importlib.util
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent


def any_value(attr: dict):
    value = attr["value"]
    if "arrayValue" in value:
        return [any_value({"value": item}) for item in value["arrayValue"].get("values", [])]
    if "intValue" in value:
        return int(value["intValue"])
    return next(iter(value.values()), None)


def load_reader(kit: pathlib.Path):
    spec = importlib.util.spec_from_file_location("kit_run", kit / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._value = any_value
    return module


def kyvvu_answers(export: dict, action: str) -> dict:
    """Answer the two questions about ``action`` from the kyvvu-engine spans alone."""
    spans = []
    for block in export["resourceSpans"]:
        resource = {a["key"]: any_value(a) for a in block["resource"]["attributes"]}
        if resource.get("service.name") != "kyvvu-engine":
            continue
        for scope in block["scopeSpans"]:
            for span in scope["spans"]:
                spans.append({a["key"]: any_value(a) for a in span.get("attributes", [])})
    spans.sort(key=lambda a: int(a.get("aag.seq", 0)))

    gates = [a for a in spans if a.get("aag.kind") == "step.gate"
             and a.get("aag.properties.action_ref") == action]
    if not gates:
        approved = "no approval names this action"
    elif all("aag.output.decision" not in g for g in gates):
        approved = "an approval names this action; its decision is not in the export"
    else:
        approved = "approved" if any(g.get("aag.output.decision") == "pass" for g in gates) else "not approved"

    attempts = []
    for a in spans:
        if a.get("aag.properties.action_ref") != action or a.get("aag.kind") == "step.gate":
            continue
        status = a.get("aag.output.status")
        decision = a.get("aag.policy.decision")
        if status == "blocked" or decision == "block":
            reason = a.get("aag.output.error")
            attempts.append("refused before the tool was called" + (f" ({reason})" if reason else ""))
        elif status:
            attempts.append(f"ran ({status})")
        elif decision:
            attempts.append("allowed; whether the tool ran is not in the export")
        else:
            attempts.append("recorded; decision and outcome are not in the export")
    return {"approved": approved, "attempts": attempts}


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    reader = load_reader(pathlib.Path(sys.argv[1]))
    wrong = 0
    for case in sorted((HERE / "cases").iterdir()):
        context = json.loads((case / "basis.json").read_text())["evaluation_context"]
        expected = json.loads((case / "expected.json").read_text())
        print(f"\n{case.name}  (question about {context['action']})")
        for label, filename in (("stock", "records.otlp.json"), ("extended", "records.extended.otlp.json")):
            export = json.loads((case / filename).read_text())
            effect = reader.reference(export, context, None, ("effect_correlation",))
            ok = effect == expected
            wrong += not ok
            answers = kyvvu_answers(export, context["action"])
            print(f"  {label}")
            print(f"    approval: {answers['approved']}")
            for n, attempt in enumerate(answers["attempts"], start=1):
                print(f"    attempt {n}: {attempt}")
            tickets = effect["confirmed_tickets"]
            print(f"    ticket:   {effect['effect']}" + (f" {tickets}" if tickets else "")
                  + ("" if ok else f"   DIFF, expected {expected}"))
    print(f"\n{'all effect answers as expected' if not wrong else f'{wrong} effect answers differ'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
