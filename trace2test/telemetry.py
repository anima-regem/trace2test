"""Shared OpenTelemetry bootstrap for every Python service in this repo.

Sets up traces, metrics, and logs over OTLP/HTTP, plus a processor that copies
`trace2test.*` baggage entries onto every span so replay runs are queryable in SigNoz.
"""

import json
import logging
import uuid

from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.baggage import get_all
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import Counter, MeterProvider
from opentelemetry.sdk.metrics.export import AggregationTemporality, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from trace2test.contract import BAGGAGE_PREFIX, PAYLOAD_ATTR_LIMIT


class BaggageToAttributesProcessor(SpanProcessor):
    """Copy trace2test.* baggage entries to span attributes at span start."""

    def on_start(self, span, parent_context=None):
        for key, value in get_all(parent_context).items():
            if key.startswith(BAGGAGE_PREFIX):
                span.set_attribute(key, str(value))


def setup_telemetry(service_name: str, otlp_endpoint: str) -> tuple[trace.Tracer, metrics.Meter]:
    """Initialise global OTel providers. Call once per process, before FastAPI app import."""
    resource = Resource.create(
        {"service.name": service_name, "service.instance.id": uuid.uuid4().hex[:12]}
    )

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BaggageToAttributesProcessor())
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{otlp_endpoint}/v1/traces"))
    )
    trace.set_tracer_provider(tracer_provider)

    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(
                # Delta temporality: each export carries the increment itself, so
                # SigNoz rate/increase alerts survive process restarts and multiple
                # emitters without cumulative reset-detection heuristics.
                OTLPMetricExporter(
                    endpoint=f"{otlp_endpoint}/v1/metrics",
                    preferred_temporality={Counter: AggregationTemporality.DELTA},
                ),
                export_interval_millis=5_000,
            )
        ],
    )
    metrics.set_meter_provider(meter_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{otlp_endpoint}/v1/logs"))
    )
    set_logger_provider(logger_provider)
    handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    return trace.get_tracer(service_name), metrics.get_meter(service_name)


def bounded_json(obj) -> str:
    """Serialize a payload for a span attribute, bounded to PAYLOAD_ATTR_LIMIT chars."""
    try:
        text = json.dumps(obj, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(obj)
    if len(text) > PAYLOAD_ATTR_LIMIT:
        return text[: PAYLOAD_ATTR_LIMIT - 15] + '"...TRUNCATED"'
    return text


def current_trace_id() -> str:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x")
