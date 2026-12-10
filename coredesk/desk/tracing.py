"""OpenTelemetry tracing for Grok Bot (coredesk) on Railway.

Off by default. It turns on only when Railway has injected the exporter
variables (OTEL_EXPORTER_OTLP_ENDPOINT), which happens on the first deploy
after tracing is enabled for the service. With no endpoint set -- locally, in
paper runs without Railway, in the tests -- `setup()` is a no-op, so the bot
behaves exactly as before and a tracing problem can never stop it from starting.

Secrets live in URLs here: the Helius key rides in the RPC URL query string
(`?api-key=...`) and the dashboard login rides in `?key=...`. Before any span
is exported, `_ScrubProcessor` strips the query string from every URL attribute,
so no key ever reaches a span. This mirrors the rule that RPC errors never carry
the URL. The scrub runs on export, not on an httpx hook, so it covers sync and
async clients and every instrumentation version the same way.
"""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from urllib.parse import urlsplit, urlunsplit

log = logging.getLogger("desk.tracing")

# URL-bearing span attributes across OTel semantic-convention versions.
_URL_ATTRS = ("url.full", "http.url", "http.target")

_enabled = False


def scrub_url(url: str) -> str:
    """Return `url` without its query string, so an api-key or dashboard token
    embedded in the query never ends up in a span. Path and host are kept."""
    try:
        s = urlsplit(url)
    except ValueError:
        return url
    if not s.query:
        return url
    return urlunsplit((s.scheme, s.netloc, s.path, "", ""))


def enabled() -> bool:
    return _enabled


def _make_scrub_processor():
    """A SpanProcessor that strips query strings from URL attributes just before
    a span is handed to the exporter. Registered ahead of the export processor."""
    from opentelemetry.attributes import BoundedAttributes
    from opentelemetry.sdk.trace import SpanProcessor

    class _ScrubProcessor(SpanProcessor):
        def on_end(self, span) -> None:  # noqa: ANN001
            attrs = span.attributes
            if not attrs:
                return
            if not any(k in attrs for k in _URL_ATTRS) and "url.query" not in attrs:
                return
            clean = dict(attrs)
            for k in _URL_ATTRS:
                if k in clean:
                    clean[k] = scrub_url(str(clean[k]))
            if "url.query" in clean:
                clean["url.query"] = ""
            try:
                span._attributes = BoundedAttributes(attributes=clean, immutable=True)
            except Exception:  # noqa: BLE001  never break export over a scrub
                pass

    return _ScrubProcessor()


def setup() -> None:
    """Install the SDK and the httpx/sqlite3 instrumentations, once, if Railway
    has provided an OTLP endpoint. Never raises: a tracing failure must not keep
    the bot from running."""
    global _enabled
    if _enabled:
        return
    if not (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")):
        return  # Railway adds these on the next deploy after tracing is enabled
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.sqlite3 import SQLite3Instrumentor
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        # No explicit endpoint/headers/service name: every OTel SDK reads those
        # from the OTEL_* variables Railway injects. W3C trace context is the
        # Python SDK's default propagator, so we continue the edge's trace.
        provider = TracerProvider()
        provider.add_span_processor(_make_scrub_processor())  # scrub before export
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)

        HTTPXClientInstrumentor().instrument()  # Helius, RPC, Jupiter, scout, ntfy
        SQLite3Instrumentor().instrument()       # the local desk database

        _enabled = True
        log.info("tracing on (exporting spans to Railway)")
    except Exception as exc:  # noqa: BLE001  observability is never worth a crash
        log.warning("tracing setup skipped: %s", type(exc).__name__)


@contextmanager
def server_span(method: str, path: str, headers):
    """Wrap one incoming dashboard request in a SERVER span that continues the
    edge's trace. `path` is the path only -- the dashboard URL can carry
    `?key=<token>`, which must never reach a span. A no-op when tracing is off."""
    if not _enabled:
        yield None
        return
    try:
        from opentelemetry import trace
        from opentelemetry.propagate import extract
        from opentelemetry.trace import SpanKind

        carrier = {k: v for k, v in headers.items()} if headers is not None else {}
        ctx = extract(carrier)
        tracer = trace.get_tracer("coredesk.dashboard")
        with tracer.start_as_current_span(f"{method} {path}", context=ctx,
                                           kind=SpanKind.SERVER) as span:
            span.set_attribute("http.request.method", method)
            span.set_attribute("url.path", path)  # path only, never the query
            yield span
    except Exception:  # noqa: BLE001
        yield None
