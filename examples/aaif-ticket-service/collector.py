"""A local OTLP/HTTP receiver that keeps what kyvvu-engine exports, as OTLP/JSON.

kyvvu-engine sends spans as protobuf to ``/v1/traces``. This receiver decodes
each request and renders it in the OTLP/JSON encoding (hex trace and span ids),
so the export can be saved as a file and read without a collector.
"""

import base64
import http.server
import threading

from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

_ID_FIELDS = ("traceId", "spanId", "parentSpanId")


def _hex_ids(node):
    """OTLP/JSON writes ids as hex; protobuf's JSON form writes bytes as base64."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _ID_FIELDS and isinstance(value, str):
                node[key] = base64.b64decode(value).hex()
            else:
                _hex_ids(value)
    elif isinstance(node, list):
        for item in node:
            _hex_ids(item)
    return node


class Collector:
    def __init__(self) -> None:
        self.resource_spans: list = []
        collector = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                request = ExportTraceServiceRequest()
                request.ParseFromString(body)
                collector.resource_spans.extend(
                    _hex_ids(MessageToDict(request)).get("resourceSpans", [])
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.end_headers()

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def spans(self) -> list:
        return [s for block in self.resource_spans
                for scope in block.get("scopeSpans", []) for s in scope.get("spans", [])]

    def close(self) -> None:
        self._server.shutdown()
