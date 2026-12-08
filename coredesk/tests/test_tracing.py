"""Tracing is off unless Railway injects the OTLP variables, and no key in a
URL ever reaches a span (Helius rides in the RPC URL, the dashboard token in
?key=)."""
import importlib

from desk import tracing


def test_scrub_url_drops_helius_api_key():
    url = "https://mainnet.helius-rpc.com/?api-key=secret-123"
    assert tracing.scrub_url(url) == "https://mainnet.helius-rpc.com/"
    assert "secret-123" not in tracing.scrub_url(url)
    assert "api-key" not in tracing.scrub_url(url)


def test_scrub_url_drops_dashboard_token():
    assert tracing.scrub_url("https://host/api/state?key=dash-token") == "https://host/api/state"


def test_scrub_url_keeps_path_and_host():
    assert tracing.scrub_url("https://api.jup.ag/swap/v2/order") == "https://api.jup.ag/swap/v2/order"


def test_scrub_url_without_query_is_unchanged():
    assert tracing.scrub_url("https://host/path") == "https://host/path"


def test_setup_is_noop_without_otlp_endpoint(monkeypatch):
    for var in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    importlib.reload(tracing)
    tracing.setup()
    assert tracing.enabled() is False


def test_server_span_is_noop_when_disabled():
    importlib.reload(tracing)
    with tracing.server_span("GET", "/", {}) as span:
        assert span is None


def test_scrub_processor_strips_api_key_from_real_spans():
    """The security property: no exported span carries an api-key, for sync and
    async httpx clients alike. Guards against the Helius key leaking into traces."""
    import asyncio
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import httpx
    from opentelemetry import trace
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(tracing._make_scrub_processor())
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    instrumentor = HTTPXClientInstrumentor()
    instrumentor.instrument()

    class _H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):  # quiet
            pass

    server = HTTPServer(("127.0.0.1", 0), _H)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        async def _go():
            async with httpx.AsyncClient() as c:
                await c.get(f"http://127.0.0.1:{port}/?api-key=LEAKASYNC&foo=bar")

        asyncio.run(_go())
        with httpx.Client() as c:
            c.get(f"http://127.0.0.1:{port}/?api-key=LEAKSYNC")
    finally:
        server.shutdown()
        instrumentor.uninstrument()

    spans = exporter.get_finished_spans()
    assert len(spans) == 2
    for span in spans:
        for value in (span.attributes or {}).values():
            assert "LEAK" not in str(value)
            assert "api-key" not in str(value)
