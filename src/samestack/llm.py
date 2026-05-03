"""Custom multi-provider SDK router (official SDKs + Bedrock + self-hosted; zero LiteLLM)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar, cast

from pydantic import BaseModel

from samestack.config import (
    AliasConfig,
    ModelEndpointConfig,
    PriceTable,
    load_models_config,
    load_price_table,
)
from samestack.telemetry import TelemetryManager

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class ModelCallResult:
    """Typed structured output plus exact token and cost accounting."""

    parsed: Any
    raw_text: str
    alias: str
    resolved_model: str
    provider: str
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    cost_usd: float
    cost_inr: float
    latency_ms: float
    cache_hit: bool = False


class TokenBucket:
    """Async token-bucket limiter for free-tier RPM pacing."""

    def __init__(self, rpm: int) -> None:
        self._rate_per_sec = max(0.1, rpm / 60.0)
        self._capacity = max(1.0, float(rpm) / 4.0)
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._updated
            self._tokens = min(self._capacity, self._tokens + elapsed * self._rate_per_sec)
            self._updated = now
            if self._tokens < 1.0:
                wait = (1.0 - self._tokens) / self._rate_per_sec
                await asyncio.sleep(wait)
                self._tokens = 0.0
                self._updated = time.monotonic()
            else:
                self._tokens -= 1.0


@dataclass(slots=True)
class ModelRouter:
    """Routes logical aliases across google-genai, anthropic, openai, boto3 Bedrock, and self-hosted servers."""

    aliases: dict[str, AliasConfig] = field(default_factory=load_models_config)
    prices: PriceTable = field(default_factory=load_price_table)
    telemetry: TelemetryManager = field(default_factory=TelemetryManager)
    offline_mode: bool = field(default_factory=lambda: os.getenv("REPLAY_MODE", "0") == "1")
    usage_log_path: Path | None = None
    on_usage: Callable[[dict[str, Any]], None] | None = None
    _buckets: dict[str, TokenBucket] = field(default_factory=dict, init=False)

    def _bucket_for(self, endpoint: ModelEndpointConfig) -> TokenBucket:
        key = f"{endpoint.provider}:{endpoint.model}"
        if key not in self._buckets:
            self._buckets[key] = TokenBucket(endpoint.rpm_limit)
        return self._buckets[key]

    def _endpoints_for(self, alias: str) -> list[ModelEndpointConfig]:
        cfg = self.aliases[alias]
        return [cfg.primary, *cfg.fallbacks]

    def _record_usage_event(
        self,
        *,
        operation: str,
        tenant_id: str,
        run_id: str,
        result: ModelCallResult,
    ) -> None:
        event = {
            "timestamp": datetime.now(UTC).isoformat(),
            "load_run": os.getenv("LOAD_RUN_ID", "local"),
            "run_id": run_id,
            "tenant_id": tenant_id,
            "operation": operation,
            "alias": result.alias,
            "resolved_model": result.resolved_model,
            "provider": result.provider,
            "input_tokens": result.input_tokens,
            "cached_tokens": result.cached_tokens,
            "output_tokens": result.output_tokens,
            "cost_usd": result.cost_usd,
            "cost_inr": result.cost_inr,
            "latency_ms": result.latency_ms,
            "cache_hit": result.cache_hit,
        }
        if self.on_usage is not None:
            self.on_usage(event)
        if self.usage_log_path is not None:
            self.usage_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.usage_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event) + "\n")

    async def generate_structured(
        self,
        *,
        alias: str,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[TModel],
        tenant_id: str,
        run_id: str,
        max_retries: int = 2,
    ) -> tuple[TModel, ModelCallResult]:
        """Generate schema-validated structured output with retries, fallback, and metering."""
        if self.offline_mode:
            parsed, res = self._offline_structured(
                alias=alias,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_schema=response_schema,
                tenant_id=tenant_id,
                run_id=run_id,
            )
            self._record_usage_event(
                operation="generate_content",
                tenant_id=tenant_id,
                run_id=run_id,
                result=res,
            )
            return parsed, res

        last_err: Exception | None = None
        for endpoint in self._endpoints_for(alias):
            for attempt in range(max_retries + 1):
                try:
                    await self._bucket_for(endpoint).acquire()
                    with self.telemetry.start_genai_span(
                        operation="generate_content",
                        provider=endpoint.provider,
                        request_model=endpoint.model,
                        tenant_id=tenant_id,
                        run_id=run_id,
                    ) as span:
                        start = time.perf_counter()
                        raw_text, in_tok, cached_tok, out_tok = await self._call_endpoint(
                            endpoint=endpoint,
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            schema=response_schema.model_json_schema(),
                        )
                        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                        cleaned_raw = _clean_json_text(raw_text)
                        parsed = response_schema.model_validate_json(cleaned_raw)
                        usd, inr = self.prices.compute_cost(endpoint.model, in_tok, cached_tok, out_tok)
                        self.telemetry.record_usage(
                            span,
                            response_model=endpoint.model,
                            input_tokens=in_tok,
                            cached_tokens=cached_tok,
                            output_tokens=out_tok,
                            cost_usd=usd,
                            cost_inr=inr,
                            prompt_text=user_prompt,
                            response_text=raw_text,
                            capture_content=self.telemetry.capture_content,
                        )
                        res = ModelCallResult(
                            parsed=parsed,
                            raw_text=raw_text,
                            alias=alias,
                            resolved_model=endpoint.model,
                            provider=endpoint.provider,
                            input_tokens=in_tok,
                            cached_tokens=cached_tok,
                            output_tokens=out_tok,
                            cost_usd=usd,
                            cost_inr=inr,
                            latency_ms=latency_ms,
                        )
                        self._record_usage_event(
                            operation="generate_content",
                            tenant_id=tenant_id,
                            run_id=run_id,
                            result=res,
                        )
                        return parsed, res
                except Exception as exc:
                    last_err = exc
                    if attempt < max_retries:
                        backoff = (0.25 * (2**attempt)) + random.uniform(0.0, 0.15)  # noqa: S311
                        await asyncio.sleep(backoff)
        raise RuntimeError(f"All endpoints failed for alias '{alias}': {last_err}") from last_err

    async def stream_structured(
        self,
        *,
        alias: str,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[TModel],
        tenant_id: str,
        run_id: str,
    ) -> AsyncIterator[str]:
        """Stream partial text chunks from primary provider or offline synthesis."""
        if self.offline_mode:
            _parsed, res = self._offline_structured(
                alias=alias,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_schema=response_schema,
                tenant_id=tenant_id,
                run_id=run_id,
            )
            words = res.raw_text.split(" ")
            for i, word in enumerate(words):
                yield word + ("" if i == len(words) - 1 else " ")
                await asyncio.sleep(0)
            return

        endpoint = self.aliases[alias].primary
        if endpoint.provider == "google":
            from google import genai

            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            async with genai.Client(api_key=api_key).aio as client:
                stream = await client.interactions.create(
                    model=endpoint.model,
                    system_instruction=system_prompt,
                    input=user_prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": response_schema.model_json_schema(),
                    },
                    stream=True,
                )
                async for event in cast(AsyncIterator[Any], stream):
                    if getattr(event, "event_type", None) == "step.delta":
                        delta = getattr(event, "delta", None)
                        if delta is not None and getattr(delta, "type", None) == "text":
                            text_piece = getattr(delta, "text", "")
                            if text_piece:
                                yield str(text_piece)
            return

        _parsed, result = await self.generate_structured(
            alias=alias,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_schema=response_schema,
            tenant_id=tenant_id,
            run_id=run_id,
        )
        yield result.raw_text

    async def embed_texts(
        self,
        texts: list[str],
        *,
        alias: str = "embed",
        tenant_id: str = "public",
        run_id: str = "ingest",
    ) -> tuple[list[list[float]], ModelCallResult]:
        """Embed batch of texts at 768 dimensions via gemini-embedding-2 or local deterministic fallback."""
        endpoint = self.aliases[alias].primary
        if (
            self.offline_mode
            or endpoint.provider == "local"
            or not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
        ):
            start = time.perf_counter()
            dims = endpoint.dimensions or 768
            vecs = [_deterministic_embedding(t, dims) for t in texts]
            toks = sum(max(1, len(t.split())) for t in texts)
            usd, inr = self.prices.compute_cost(endpoint.model, toks, 0, 0)
            res = ModelCallResult(
                parsed=vecs,
                raw_text="",
                alias=alias,
                resolved_model=f"{endpoint.model}-local" if endpoint.provider != "local" else endpoint.model,
                provider="local",
                input_tokens=toks,
                cached_tokens=0,
                output_tokens=0,
                cost_usd=usd,
                cost_inr=inr,
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )
            self._record_usage_event(operation="embeddings", tenant_id=tenant_id, run_id=run_id, result=res)
            return vecs, res

        from google import genai
        from google.genai import types

        await self._bucket_for(endpoint).acquire()
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        with self.telemetry.start_genai_span(
            operation="embeddings",
            provider=endpoint.provider,
            request_model=endpoint.model,
            tenant_id=tenant_id,
            run_id=run_id,
        ) as span:
            start = time.perf_counter()
            async with genai.Client(api_key=api_key).aio as client:
                contents_arg: list[Any] = list(texts)
                resp = await client.models.embed_content(
                    model=endpoint.model,
                    contents=contents_arg,
                    config=types.EmbedContentConfig(output_dimensionality=endpoint.dimensions or 768),
                )
            vecs = [list(emb.values or []) for emb in (resp.embeddings or [])]
            toks = sum(max(1, len(t.split())) for t in texts)
            usd, inr = self.prices.compute_cost(endpoint.model, toks, 0, 0)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            self.telemetry.record_usage(
                span,
                response_model=endpoint.model,
                input_tokens=toks,
                cached_tokens=0,
                output_tokens=0,
                cost_usd=usd,
                cost_inr=inr,
            )
            res = ModelCallResult(
                parsed=vecs,
                raw_text="",
                alias=alias,
                resolved_model=endpoint.model,
                provider=endpoint.provider,
                input_tokens=toks,
                cached_tokens=0,
                output_tokens=0,
                cost_usd=usd,
                cost_inr=inr,
                latency_ms=latency_ms,
            )
            self._record_usage_event(operation="embeddings", tenant_id=tenant_id, run_id=run_id, result=res)
            return vecs, res

    async def _call_endpoint(
        self,
        *,
        endpoint: ModelEndpointConfig,
        system_prompt: str,
        user_prompt: str,
        schema: dict[str, Any],
    ) -> tuple[str, int, int, int]:
        if endpoint.provider == "google":
            from google import genai

            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY / GOOGLE_API_KEY not configured")
            async with genai.Client(api_key=api_key).aio as client:
                interaction = await client.interactions.create(
                    model=endpoint.model,
                    system_instruction=system_prompt,
                    input=user_prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": schema,
                    },
                    store=False,
                )
            interaction_any: Any = interaction
            usage = getattr(interaction_any, "usage", None)
            in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
            cached_tok = int(getattr(usage, "total_cached_tokens", 0) or 0)
            out_tok = int(getattr(usage, "total_output_tokens", 0) or 0)
            return str(getattr(interaction_any, "output_text", None) or "{}"), in_tok, cached_tok, out_tok

        if endpoint.provider == "bedrock":
            return await asyncio.to_thread(
                _call_bedrock_converse,
                model_id=os.getenv("BEDROCK_PROFILE_ID") or endpoint.model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )

        if endpoint.provider == "anthropic":
            import anthropic

            api_key = os.environ.get("ANTHROPIC_API_KEY")
            if not api_key:
                raise RuntimeError("ANTHROPIC_API_KEY not configured")
            async with anthropic.AsyncAnthropic(api_key=api_key) as client:
                msg = await client.messages.create(
                    model=endpoint.model,
                    max_tokens=1024,
                    system=system_prompt,
                    messages=[{"role": "user", "content": user_prompt}],
                )
            text_parts = [str(getattr(b, "text", "")) for b in msg.content if getattr(b, "type", None) == "text"]
            in_tok = int(getattr(msg.usage, "input_tokens", 0) or 0)
            cached_tok = int(getattr(msg.usage, "cache_read_input_tokens", 0) or 0)
            out_tok = int(getattr(msg.usage, "output_tokens", 0) or 0)
            return "\n".join(text_parts), in_tok, cached_tok, out_tok

        import openai

        if endpoint.provider == "engineroom":
            api_key = os.environ.get("ENGINE_API_KEY", "engineroom-local")
        elif endpoint.provider == "groq":
            api_key = os.environ.get("GROQ_API_KEY", "")
        elif endpoint.provider == "mistral":
            api_key = os.environ.get("MISTRAL_API_KEY", "")
        else:
            api_key = os.environ.get("OPENAI_API_KEY", "")

        if not api_key:
            raise RuntimeError(f"API key missing for provider '{endpoint.provider}'")

        schema_hint = (
            f"{system_prompt}\n\n"
            "Return strictly valid JSON (no markdown fences or commentary) matching this JSON schema:\n"
            f"{json.dumps(schema)}\n"
            "For every citation, copy doc_id and clause_id exactly from [doc_id | clause_id] headers in CONTEXT_PASSAGES "
            "and quote verbatim text. If CONTEXT_PASSAGES is empty or lacks direct evidence, return citations=[] and "
            "set refused=true with refusal_code='insufficient_evidence'."
        )
        messages: list[Any] = [
            {"role": "system", "content": schema_hint},
            {"role": "user", "content": user_prompt},
        ]
        async with openai.AsyncOpenAI(
            api_key=api_key,
            base_url=endpoint.base_url,
            timeout=endpoint.timeout_s,
        ) as client:
            resp = await _create_openai_structured_completion(
                client=client,
                endpoint=endpoint,
                messages=messages,
                schema=schema,
            )
        content = resp.choices[0].message.content or "{}"
        u = resp.usage
        in_tok = int(getattr(u, "prompt_tokens", 0) or 0)
        details = getattr(u, "prompt_tokens_details", None)
        cached_tok = int(getattr(details, "cached_tokens", 0) or 0)
        out_tok = int(getattr(u, "completion_tokens", 0) or 0)
        return content, in_tok, cached_tok, out_tok

    def _offline_structured(
        self,
        *,
        alias: str,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[TModel],
        tenant_id: str,
        run_id: str,
    ) -> tuple[TModel, ModelCallResult]:
        endpoint = self.aliases[alias].primary
        with self.telemetry.start_genai_span(
            operation="generate_content",
            provider=endpoint.provider,
            request_model=endpoint.model,
            tenant_id=tenant_id,
            run_id=run_id,
        ) as span:
            payload = _synthesize_offline_payload(user_prompt, response_schema)
            raw_json = payload.model_dump_json()
            in_tok = max(60, len((system_prompt + user_prompt).split()))
            cached_tok = min(in_tok // 2, len(system_prompt.split()))
            out_tok = max(25, len(raw_json.split()))
            usd, inr = self.prices.compute_cost(endpoint.model, in_tok, cached_tok, out_tok)
            self.telemetry.record_usage(
                span,
                response_model=endpoint.model,
                input_tokens=in_tok,
                cached_tokens=cached_tok,
                output_tokens=out_tok,
                cost_usd=usd,
                cost_inr=inr,
            )
        return payload, ModelCallResult(
            parsed=payload,
            raw_text=raw_json,
            alias=alias,
            resolved_model=endpoint.model,
            provider=endpoint.provider,
            input_tokens=in_tok,
            cached_tokens=cached_tok,
            output_tokens=out_tok,
            cost_usd=usd,
            cost_inr=inr,
            latency_ms=10.5,
        )


def _clean_json_text(text: str) -> str:
    """Strip reasoning tags, markdown code fences, and stray prose around a JSON object."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    if cleaned and not cleaned.startswith("{"):
        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if 0 <= start_idx < end_idx:
            cleaned = cleaned[start_idx : end_idx + 1].strip()
    return cleaned or "{}"


async def _create_openai_structured_completion(
    *,
    client: Any,
    endpoint: ModelEndpointConfig,
    messages: list[Any],
    schema: dict[str, Any],
) -> Any:
    import openai

    use_no_think = endpoint.provider == "engineroom" and "qwen3" in endpoint.model.lower()
    attempts: list[dict[str, Any]] = []
    json_schema_fmt = {
        "type": "json_schema",
        "json_schema": {"name": "StructuredOutput", "schema": schema, "strict": False},
    }
    json_obj_fmt = {"type": "json_object"}
    if use_no_think:
        attempts.append({"response_format": json_schema_fmt, "extra_body": {"think": False}})
        attempts.append({"response_format": json_obj_fmt, "extra_body": {"think": False}})
    attempts.append({"response_format": json_schema_fmt})
    attempts.append({"response_format": json_obj_fmt})

    last_exc: Exception | None = None
    for kw in attempts:
        try:
            return await client.chat.completions.create(
                model=endpoint.model,
                messages=messages,
                temperature=0.0,
                **kw,
            )
        except (openai.BadRequestError, openai.UnprocessableEntityError) as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return await client.chat.completions.create(
        model=endpoint.model,
        messages=messages,
        response_format=json_obj_fmt,
    )


def _call_bedrock_converse(
    *,
    model_id: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, int, int, int]:
    import boto3

    client = boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "ap-south-1"))
    resp = client.converse(
        modelId=model_id,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": user_prompt}]}],
        inferenceConfig={"maxTokens": 1024, "temperature": 0.0},
    )
    msg_blocks = resp.get("output", {}).get("message", {}).get("content", [])
    text = "\n".join(str(b.get("text", "")) for b in msg_blocks if "text" in b) or "{}"
    usage = resp.get("usage", {})
    in_tok = int(usage.get("inputTokens", 0) or 0)
    cached_tok = int(usage.get("cacheReadInputTokens", 0) or 0)
    out_tok = int(usage.get("outputTokens", 0) or 0)
    return text, in_tok, cached_tok, out_tok


def _deterministic_embedding(text: str, dims: int = 768) -> list[float]:
    vec = [0.0] * dims
    for tok in re.findall(r"[a-z0-9_.-]+", text.lower()):
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        for slot in range(4):
            idx = int.from_bytes(digest[slot * 4 : slot * 4 + 4], "big") % dims
            sign = 1.0 if (digest[16 + slot] & 1) == 0 else -1.0
            vec[idx] += sign
    norm = sum(v * v for v in vec) ** 0.5
    return [v / norm for v in vec] if norm > 0 else vec


def _synthesize_offline_payload[T: BaseModel](user_prompt: str, response_schema: type[T]) -> T:
    """Build deterministic grounded JSON matching the requested Pydantic model from prompt context."""
    marker = "CONTEXT_PASSAGES:\n"
    ctx_block = user_prompt.split(marker, 1)[1] if marker in user_prompt else ""
    lines = [ln.strip() for ln in ctx_block.splitlines() if ln.strip()]
    first_doc = ""
    first_clause = ""
    first_text = ""
    for ln in lines:
        if ln.startswith("[") and "|" in ln and "::" in ln:
            header, body = ln.split("::", 1)
            meta = header.strip("[] ")
            parts = [p.strip() for p in meta.split("|")]
            if len(parts) >= 2:
                first_doc = parts[0]
                first_clause = parts[1]
                first_text = body.strip()
                break

    if not first_clause:
        data: dict[str, Any] = {
            "answer": "Insufficient verified regulatory evidence found for the requested date and entity scope.",
            "citations": [],
            "refused": True,
            "refusal_code": "insufficient_evidence",
        }
    else:
        snippet = first_text[:240].strip()
        data = {
            "answer": f"As per {first_clause}: {snippet}",
            "citations": [{"doc_id": first_doc, "clause_id": first_clause, "quote": snippet}],
            "refused": False,
            "refusal_code": None,
        }
    return response_schema.model_validate(data)
