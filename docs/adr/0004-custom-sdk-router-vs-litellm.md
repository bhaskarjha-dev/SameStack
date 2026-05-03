# ADR-P4: Custom Multi-Provider SDK Router (llm.py) vs LiteLLM

- **Status:** Accepted
- **Date:** 2026-05-03

## Context

Services call Gemini models (AI Studio / Gemini Enterprise Agent Platform), Claude, Amazon Bedrock inference profiles, OpenAI-compatible free-tier endpoints (Groq, Mistral), and self-hosted local OpenAI-compatible servers (`EngineRoom` / `vLLM` / `Ollama`). Following 2026 PyPI supply-chain incidents affecting third-party LLM proxy packages, supply-chain surface area and per-token billing accuracy are critical security and cost requirements.

## Decision

Implement a small, strictly typed custom multi-provider router in [`src/samestack/llm.py`](../../src/samestack/llm.py) wrapping pinned official provider SDKs (`google-genai`, `anthropic`, `openai`, and `boto3` for Bedrock) directly. Expose logical aliases (`chat-default`, `chat-cheap`, `judge`, `embed`, `guard`, `rerank`) configured via YAML files and metered against [`configs/prices.yaml`](../../configs/prices.yaml). Zero `LiteLLM` package or proxy dependencies are permitted.

## Rejected Alternatives

1. **LiteLLM SDK or Proxy server:** Retired across the stack due to supply-chain attack surface, heavy transitive dependency graph, opaque retry/fallback behavior, and an extra network hop that distorts latency and per-call cost accounting.
2. **Provider-specific logic scattered across service handlers:** Breaks cloud portability when moving between GCP Gemini Agent Platform, AWS Bedrock, and local self-hosted models.
3. **LangChain model wrappers:** Adds unnecessary abstraction layers and lag behind upstream SDK structured-output and interactions features.

## Consequences

- Every model dependency is an exact-pinned official vendor SDK.
- Switching from GCP/AWS hosted APIs to the self-hosted `EngineRoom` profile (`AC7`) requires only setting `MODELS_CONFIG_PATH=configs/models.selfhosted.yaml` without code changes.
- Token counts and list-price INR/USD costs attach uniformly to `C6` OpenTelemetry spans and load-test JSONL logs.

## Revisit Trigger

Re-evaluate if a minimal, audited, zero-proxy standard specification emerges or if a new official provider SDK introduces breaking transport changes.
