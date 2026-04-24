"""Configuration loading and path resolution for SameStack."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True, slots=True)
class ModelEndpointConfig:
    provider: str
    model: str
    api_mode: str = "interactions"
    base_url: str | None = None
    dimensions: int | None = None
    rpm_limit: int = 15
    timeout_s: float = 20.0


@dataclass(frozen=True, slots=True)
class AliasConfig:
    name: str
    primary: ModelEndpointConfig
    fallbacks: tuple[ModelEndpointConfig, ...]


@dataclass(frozen=True, slots=True)
class ModelPrice:
    model: str
    provider: str
    input_per_1m_usd: float
    cached_input_per_1m_usd: float
    output_per_1m_usd: float


@dataclass(frozen=True, slots=True)
class PriceTable:
    effective_date: str
    usd_to_inr: float
    models: dict[str, ModelPrice]

    def compute_cost(
        self,
        model: str,
        input_tokens: int,
        cached_tokens: int,
        output_tokens: int,
    ) -> tuple[float, float]:
        rate = self.models.get(model)
        if rate is None:
            return 0.0, 0.0
        non_cached = max(0, input_tokens - cached_tokens)
        usd = (
            (non_cached * rate.input_per_1m_usd)
            + (cached_tokens * rate.cached_input_per_1m_usd)
            + (output_tokens * rate.output_per_1m_usd)
        ) / 1_000_000.0
        return round(usd, 8), round(usd * self.usd_to_inr, 6)


def _endpoint_from_dict(raw: dict[str, Any]) -> ModelEndpointConfig:
    return ModelEndpointConfig(
        provider=str(raw["provider"]),
        model=str(raw["model"]),
        api_mode=str(raw.get("api_mode", "interactions")),
        base_url=str(raw["base_url"]) if raw.get("base_url") else None,
        dimensions=int(raw["dimensions"]) if raw.get("dimensions") is not None else None,
        rpm_limit=int(raw.get("rpm_limit", 15)),
        timeout_s=float(raw.get("timeout_s", 20.0)),
    )


def load_models_config(path: Path | None = None) -> dict[str, AliasConfig]:
    env_path = os.getenv("MODELS_CONFIG_PATH")
    target = path or (Path(env_path) if env_path else REPO_ROOT / "configs/models.yaml")
    if not target.is_absolute():
        target = REPO_ROOT / target
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    aliases: dict[str, AliasConfig] = {}
    engine_url = os.getenv("ENGINE_BASE_URL")
    engine_model = os.getenv("ENGINE_MODEL")

    for name, block in raw["aliases"].items():
        primary = _endpoint_from_dict(block["primary"])
        if primary.provider == "engineroom":
            primary = ModelEndpointConfig(
                provider=primary.provider,
                model=engine_model or primary.model,
                api_mode=primary.api_mode,
                base_url=engine_url or primary.base_url,
                dimensions=primary.dimensions,
                rpm_limit=primary.rpm_limit,
                timeout_s=primary.timeout_s,
            )
        fallbacks = tuple(_endpoint_from_dict(fb) for fb in block.get("fallbacks", []))
        aliases[name] = AliasConfig(name=name, primary=primary, fallbacks=fallbacks)
    return aliases


def load_price_table(path: Path | None = None) -> PriceTable:
    env_path = os.getenv("PRICES_CONFIG_PATH")
    target = path or (Path(env_path) if env_path else REPO_ROOT / "configs/prices.yaml")
    if not target.is_absolute():
        target = REPO_ROOT / target
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    models: dict[str, ModelPrice] = {}
    for model_name, item in raw["models"].items():
        models[model_name] = ModelPrice(
            model=model_name,
            provider=str(item["provider"]),
            input_per_1m_usd=float(item["input_per_1m_usd"]),
            cached_input_per_1m_usd=float(item["cached_input_per_1m_usd"]),
            output_per_1m_usd=float(item["output_per_1m_usd"]),
        )
    return PriceTable(
        effective_date=str(raw["effective_date"]),
        usd_to_inr=float(raw["usd_to_inr"]),
        models=models,
    )


def git_commit_sha() -> str:
    git_exe = shutil.which("git") or "git"
    proc = subprocess.run(
        [git_exe, "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    sha = proc.stdout.strip()
    return sha if proc.returncode == 0 and len(sha) >= 7 else "0000000dev"
