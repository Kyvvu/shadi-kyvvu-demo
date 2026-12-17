"""The mock ticket service of the AAIF runnable example, as a class.

The service logic and the receipt spans follow the fixture niejingchuan posted
on the working group issue:
https://github.com/aaif/wg-observability-and-traceability/issues/82#issuecomment-7571852572

The service keeps one receipt per action id, so a retried create returns the
receipt of the first call. It knows nothing about Kyvvu or the agent.
"""

import sqlite3

SERVICE = "test-ticket-service"
TENANT = "demo-tenant"


class TicketService:
    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE tickets (ticket TEXT PRIMARY KEY, status TEXT NOT NULL);
            CREATE TABLE receipts (action TEXT PRIMARY KEY, operation TEXT NOT NULL,
                                   receipt TEXT UNIQUE NOT NULL, ticket TEXT NOT NULL);
            """
        )

    def write(self, action: str, operation: str, ticket: str) -> dict:
        """Create or update a ticket once per action id and return its receipt."""
        with self.db:
            existing = self.db.execute(
                "SELECT * FROM receipts WHERE action = ?", (action,)
            ).fetchone()
            if existing:
                assert existing["operation"] == operation
                return dict(existing)
            if operation == "create":
                self.db.execute("INSERT INTO tickets VALUES (?, 'open')", (ticket,))
            elif operation == "update":
                changed = self.db.execute(
                    "UPDATE tickets SET status='reviewed' WHERE ticket=?", (ticket,)
                )
                assert changed.rowcount == 1
            else:
                raise ValueError(operation)
            self.db.execute(
                "INSERT INTO receipts VALUES (?, ?, ?, ?)",
                (action, operation, "R-" + action, ticket),
            )
        return self.receipt(action)

    def receipt(self, action: str) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM receipts WHERE action = ?", (action,)
        ).fetchone()
        return dict(row) if row else None


def _attrs(fields: dict) -> list:
    return [{"key": k, "value": {"stringValue": v}} for k, v in fields.items()]


def receipt_span(trace_id: str, number: int, start_ns: int, row: dict) -> dict:
    """One receipt as the service exports it, with the fixture's attribute names."""
    return {
        "traceId": trace_id,
        "spanId": format(0x5E00000000000000 + number, "016x"),
        "name": "ticket." + row["operation"] + ".receipt",
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(start_ns + 100),
        "attributes": _attrs(
            {
                "receipt.id": row["receipt"],
                "receipt.action_id": row["action"],
                "receipt.ticket_id": row["ticket"],
                "receipt.service": SERVICE,
            }
        ),
    }


def service_block(spans: list) -> dict:
    return {
        "resource": {"attributes": _attrs({"service.name": SERVICE, "tenant.id": TENANT})},
        "scopeSpans": [{"scope": {"name": "local-ticket-fixture"}, "spans": spans}],
    }
