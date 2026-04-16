"""Contract validation tests for C1, C3, C4, C5, C7, and C8."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import validate
from workloads.db.seed_c1 import build_c1_seed

from samestack.config import REPO_ROOT


def test_c1_seed_validates_against_manifest_schema(tmp_path: Path) -> None:
    manifest = build_c1_seed(tmp_path)
    schema = json.loads((REPO_ROOT / "contracts/c1/manifest.schema.json").read_text(encoding="utf-8"))
    validate(instance=manifest, schema=schema)
    assert len(manifest["tenants"]) == 5


def test_c3_c4_c5_c7_c8_contract_files_valid() -> None:
    c3 = json.loads((REPO_ROOT / "contracts/c3/openapi.json").read_text(encoding="utf-8"))
    assert "/v1/search" in c3["paths"]
    assert "/v1/answer" in c3["paths"]
    assert "/v1/changes" in c3["paths"]

    c4_schema = json.loads((REPO_ROOT / "contracts/c4/events.schema.json").read_text(encoding="utf-8"))
    assert "approval.requested" in c4_schema["properties"]["type"]["enum"]

    card = json.loads((REPO_ROOT / "contracts/c4/agent-card.json").read_text(encoding="utf-8"))
    assert card["protocolVersion"] == "1.0"

    c5_schema = json.loads((REPO_ROOT / "contracts/c5/iac-drift.schema.json").read_text(encoding="utf-8"))
    assert "drifted_resources" in c5_schema["required"]

    c8_schema = json.loads((REPO_ROOT / "contracts/c8/evidence.schema.json").read_text(encoding="utf-8"))
    assert "rows" in c8_schema["properties"]

    deploy_doc = (REPO_ROOT / "contracts/c7/deploy.md").read_text(encoding="utf-8")
    assert "SAMESTACK_AUTH_MODE" in deploy_doc
