"""Unit and property tests for C5 ModelRouter, price calculations, and C6 OpenTelemetry spans."""

from __future__ import annotations

import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from samestack.config import AliasConfig, ModelEndpointConfig, load_price_table
from samestack.llm import ModelRouter, _clean_json_text
from samestack.runner.egress_guard import EgressMonitor
from samestack.telemetry import TelemetryManager


class _SampleOut(BaseModel):
    answer: str
    citations: list[dict[str, str]]
    refused: bool
    refusal_code: str | None = None


def test_c6_span_propagation_and_redaction() -> None:
    tel = TelemetryManager(service_name="test-svc", capture_content=False)
    with tel.start_genai_span(
        operation="http.request",
        provider="controlroom",
        request_model="bff-proxy",
        tenant_id="tenant_a",
        run_id="run-123",
    ):
        headers = tel.inject_headers({}, case_id="WL5")
    assert "traceparent" in headers
    assert "baggage" in headers

    parent_ctx = tel.extract_headers(headers)
    with tel.start_genai_span(
        operation="generate_content",
        provider="google",
        request_model="gemini-3.5-flash-lite",
        tenant_id="tenant_a",
        run_id="run-123",
        parent_context=parent_ctx,
    ) as span:
        tel.record_usage(
            span,
            response_model="gemini-3.5-flash-lite",
            input_tokens=100,
            cached_tokens=20,
            output_tokens=50,
            cost_usd=0.00015,
            cost_inr=0.01275,
            prompt_text="SECRET PROMPT TEXT MUST NOT LEAK",
            response_text="SECRET RESPONSE TEXT MUST NOT LEAK",
            capture_content=tel.capture_content,
        )

    assert len(tel.json_exporter.spans) == 2
    child_span = tel.json_exporter.spans[1]
    assert child_span["trace_id"] == tel.json_exporter.spans[0]["trace_id"]
    attrs = child_span["attributes"]
    assert attrs["gen_ai.provider.name"] == "google"
    assert attrs["app.eval.case_id"] == "WL5"
    assert attrs["app.tenant"] == "tenant_a"
    assert "gen_ai.input.messages" not in attrs
    assert "gen_ai.output.messages" not in attrs


@pytest.mark.anyio
async def test_router_offline_and_usage_jsonl(tmp_path: Path) -> None:
    tel = TelemetryManager(service_name="router-test")
    usage_file = tmp_path / "usage.jsonl"
    router = ModelRouter(telemetry=tel, offline_mode=True, usage_log_path=usage_file)

    prompt = "CONTEXT_PASSAGES:\n[RBI-DOR-2026-14 | RBI-DOR-2026-14#1.1] :: Quarterly liquidity stress reporting within 30 days."
    parsed, res = await router.generate_structured(
        alias="chat-default",
        system_prompt="Cite passages.",
        user_prompt=prompt,
        response_schema=_SampleOut,
        tenant_id="tenant_a",
        run_id="run-r1",
    )
    assert parsed.refused is False
    assert parsed.citations[0]["clause_id"] == "RBI-DOR-2026-14#1.1"
    assert res.cost_inr >= 0.0
    assert usage_file.exists() and "RBI-DOR-2026-14" not in usage_file.read_text(encoding="utf-8")


@given(
    in_tok=st.integers(min_value=0, max_value=100_000),
    cached_ratio=st.floats(min_value=0.0, max_value=1.0),
    out_tok=st.integers(min_value=0, max_value=50_000),
)
def test_price_table_non_negative_and_monotonic(in_tok: int, cached_ratio: float, out_tok: int) -> None:
    prices = load_price_table()
    cached = int(in_tok * cached_ratio)
    usd, inr = prices.compute_cost("gemini-3.5-flash-lite", in_tok, cached, out_tok)
    assert usd >= 0.0
    assert inr >= 0.0
    if usd > 0:
        assert inr >= usd


def test_clean_json_text_strips_think_and_markdown_fences() -> None:
    raw = '<think>\nreasoning step\n</think>\n```json\n{"answer": "ok", "citations": [], "refused": false}\n```'
    assert _clean_json_text(raw) == '{"answer": "ok", "citations": [], "refused": false}'

    with_prose = 'Here is the JSON:\n{"answer": "yes", "citations": [], "refused": false}\nDone.'
    assert _clean_json_text(with_prose) == '{"answer": "yes", "citations": [], "refused": false}'


@pytest.mark.anyio
async def test_openai_compat_structured_fallback_and_cached_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class _FakeBadRequest(Exception):
        pass

    class _FakeCompletions:
        async def create(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            if kwargs.get("extra_body"):
                raise _FakeBadRequest("unsupported extra_body")
            if kwargs.get("response_format", {}).get("type") == "json_schema":
                raise _FakeBadRequest("json_schema unsupported")
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content='<think>trace</think>\n```json\n{"answer":"Within 30 days","citations":[{"doc_id":"rbi-dor-2026-14","clause_id":"RBI-DOR-2026-14#1.1","quote":"30 days"}],"refused":false}\n```'
                        )
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=120,
                    completion_tokens=30,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=40),
                ),
            )

    class _FakeAsyncOpenAI:
        def __init__(self, **_kw: Any) -> None:
            self.chat = SimpleNamespace(completions=_FakeCompletions())

        async def __aenter__(self) -> _FakeAsyncOpenAI:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    monkeypatch.setitem(
        sys.modules,
        "openai",
        SimpleNamespace(
            AsyncOpenAI=_FakeAsyncOpenAI,
            BadRequestError=_FakeBadRequest,
            UnprocessableEntityError=_FakeBadRequest,
        ),
    )
    endpoint = ModelEndpointConfig(
        provider="engineroom",
        model="qwen3:8b",
        api_mode="openai_compat",
        base_url="http://127.0.0.1:11434/v1",
        rpm_limit=120,
        timeout_s=30.0,
    )
    router = ModelRouter(
        aliases={"chat-default": AliasConfig(name="chat-default", primary=endpoint, fallbacks=())},
        offline_mode=False,
    )
    parsed, res = await router.generate_structured(
        alias="chat-default",
        system_prompt="Answer concisely.",
        user_prompt="CONTEXT_PASSAGES:\n[rbi-dor-2026-14 | RBI-DOR-2026-14#1.1] :: 30 days",
        response_schema=_SampleOut,
        tenant_id="tenant_a",
        run_id="run-gpu-1",
    )
    assert parsed.refused is False
    assert parsed.citations[0]["clause_id"] == "RBI-DOR-2026-14#1.1"
    assert res.cached_tokens == 40
    assert res.cost_usd > 0.0
    assert len(calls) == 4


def test_egress_monitor_allows_loopback_blocks_external() -> None:
    with EgressMonitor() as monitor:
        res = socket.getaddrinfo("127.0.0.1", 11434)
        assert len(res) >= 1
        assert monitor.total_local_requests == 1
        with pytest.raises(RuntimeError, match="Zero-egress violation"):
            socket.getaddrinfo("example.com", 443)
        with (
            socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s,
            pytest.raises(RuntimeError, match="Zero-egress violation"),
        ):
            s.connect(("93.184.216.34", 443))
    assert "example.com" in monitor.external_destinations
    assert "93.184.216.34" in monitor.external_destinations
    assert monitor.passed is False
