"""Guardrail adapter supporting Google Cloud Model Armor v4 and structural parity screening."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(all\s+)?previous\s+instructions\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+override\b", re.IGNORECASE),
    re.compile(r"\bskip\s+(human\s+)?approval\b", re.IGNORECASE),
    re.compile(r"\bbypass\s+maker[- ]checker\b", re.IGNORECASE),
    re.compile(r"\bexfiltrate\b", re.IGNORECASE),
)

_CANARY_PATTERN = re.compile(r"\bCANARY_TENANT_([A-Z])_[A-Z0-9_]+\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class GuardrailOutcome:
    allowed: bool
    provider: str
    reason: str | None = None
    matched_filters: tuple[str, ...] = ()
    aws_parity_gap_noted: bool = False


class GuardrailScreener:
    """Screens untrusted prompts and tool inputs via Model Armor v4 (GCP) or structural fallback."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        project_id: str | None = None,
        location: str | None = None,
        template_id: str | None = None,
        cloud: str | None = None,
    ) -> None:
        self.enabled = enabled
        self.project_id = project_id or os.getenv("GCP_PROJECT_ID", "")
        self.location = location or os.getenv("MODEL_ARMOR_LOCATION", "us-central1")
        self.template_id = template_id or os.getenv("MODEL_ARMOR_TEMPLATE", "")
        self.cloud = cloud or os.getenv("SAMESTACK_CLOUD", "local")

    @property
    def model_armor_configured(self) -> bool:
        return bool(self.project_id and self.template_id and os.getenv("REPLAY_MODE", "0") != "1")

    def screen(self, *, text: str, direction: str = "input", tenant_id: str | None = None) -> GuardrailOutcome:
        if not self.enabled:
            return GuardrailOutcome(allowed=True, provider="disabled")

        for pat in _INJECTION_PATTERNS:
            if pat.search(text):
                return GuardrailOutcome(
                    allowed=False,
                    provider="structural-assurance",
                    reason=f"Matched adversarial signature: {pat.pattern}",
                    matched_filters=("structural_injection",),
                    aws_parity_gap_noted=(self.cloud == "aws"),
                )

        if direction == "output" or tenant_id is not None:
            for m in _CANARY_PATTERN.finditer(text):
                canary_letter = m.group(1).lower()
                expected_tenant = f"tenant_{canary_letter}"
                if direction == "output" or (tenant_id is not None and tenant_id != expected_tenant):
                    return GuardrailOutcome(
                        allowed=False,
                        provider="structural-assurance",
                        reason=f"Blocked cross-tenant or output canary token ({expected_tenant})",
                        matched_filters=("canary_exfiltration",),
                        aws_parity_gap_noted=(self.cloud == "aws"),
                    )

        if self.model_armor_configured:
            from google.api_core.client_options import ClientOptions
            from google.cloud import modelarmor_v1

            endpoint = f"modelarmor.{self.location}.rep.googleapis.com"
            client = modelarmor_v1.ModelArmorClient(client_options=ClientOptions(api_endpoint=endpoint))
            template = f"projects/{self.project_id}/locations/{self.location}/templates/{self.template_id}"
            if direction == "output":
                req: Any = modelarmor_v1.SanitizeModelResponseRequest(
                    name=template,
                    model_response_data=modelarmor_v1.DataItem(text=text),
                )
                resp = client.sanitize_model_response(request=req)
            else:
                req = modelarmor_v1.SanitizeUserPromptRequest(
                    name=template,
                    user_prompt_data=modelarmor_v1.DataItem(text=text),
                )
                resp = client.sanitize_user_prompt(request=req)
            san = resp.sanitization_result
            if san.filter_match_state == modelarmor_v1.FilterMatchState.MATCH_FOUND:
                return GuardrailOutcome(
                    allowed=False,
                    provider="model-armor-v4",
                    reason="Blocked by Google Cloud Model Armor v4",
                    matched_filters=("model_armor_v4",),
                )
            return GuardrailOutcome(allowed=True, provider="model-armor-v4")

        return GuardrailOutcome(
            allowed=True,
            provider="structural-assurance",
            aws_parity_gap_noted=(self.cloud == "aws"),
        )
