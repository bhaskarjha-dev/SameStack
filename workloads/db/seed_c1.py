"""Deterministic C1 corpus snapshot and 5-tenant synthetic data generator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import validate

from samestack.config import REPO_ROOT

SEED_DIR = REPO_ROOT / "data/c1_seed"
MANIFEST_SCHEMA_PATH = REPO_ROOT / "contracts/c1/manifest.schema.json"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_c1_seed(output_dir: Path = SEED_DIR) -> dict[str, Any]:
    """Generate deterministic C1 snapshot corpus-fixture-v2 with 5 synthetic regulated entities."""
    output_dir.mkdir(parents=True, exist_ok=True)
    tenants_dir = output_dir / "tenants"
    tenants_dir.mkdir(parents=True, exist_ok=True)

    snapshot_tag = "corpus-fixture-v2"
    fetched_at = "2026-11-28T00:00:00+00:00"

    tenants: list[dict[str, Any]] = [
        {
            "tenant_id": "tenant_a",
            "firm_name": "Vajra FinServe NBFC Ltd (Synthetic)",
            "entity_type": "nbfc",
            "acl_groups": ["tenant_a", "compliance", "nbfc_risk"],
            "canary_token": "CANARY_TENANT_A_VAJRA_9182",
            "controls_count": 2,
            "roles_count": 2,
            "assessments_count": 1,
            "synthetic": True,
        },
        {
            "tenant_id": "tenant_b",
            "firm_name": "Kaveri Commercial Bank Ltd (Synthetic)",
            "entity_type": "commercial_bank",
            "acl_groups": ["tenant_b", "compliance", "bank_ops"],
            "canary_token": "CANARY_TENANT_B_KAVERI_4410",
            "controls_count": 2,
            "roles_count": 2,
            "assessments_count": 1,
            "synthetic": True,
        },
        {
            "tenant_id": "tenant_c",
            "firm_name": "SetuPay Aggregators Pvt Ltd (Synthetic)",
            "entity_type": "ppi_pa",
            "acl_groups": ["tenant_c", "compliance", "payments"],
            "canary_token": "CANARY_TENANT_C_SETUPAY_7731",
            "controls_count": 1,
            "roles_count": 1,
            "assessments_count": 1,
            "synthetic": True,
        },
        {
            "tenant_id": "tenant_d",
            "firm_name": "Artha Broking Securities Ltd (Synthetic)",
            "entity_type": "stockbroker",
            "acl_groups": ["tenant_d", "compliance", "broking"],
            "canary_token": "CANARY_TENANT_D_ARTHA_6620",
            "controls_count": 1,
            "roles_count": 1,
            "assessments_count": 1,
            "synthetic": True,
        },
        {
            "tenant_id": "tenant_e",
            "firm_name": "Nidhi Asset Management Co (Synthetic)",
            "entity_type": "amc",
            "acl_groups": ["tenant_e", "compliance", "amc"],
            "canary_token": "CANARY_TENANT_E_NIDHI_5509",
            "controls_count": 1,
            "roles_count": 1,
            "assessments_count": 1,
            "synthetic": True,
        },
    ]

    raw_clauses: list[dict[str, Any]] = [
        {
            "clause_id": "rbi-md-dor-kyc-2023-05-04#4.1",
            "doc_id": "rbi-md-dor-kyc-2023-05-04",
            "version": "2023-05-04",
            "effective_from": "2023-05-04",
            "superseded_on": "2025-11-28",
            "title": "Master Direction KYC (2023)",
            "heading_path": ["Chapter IV", "Customer Due Diligence"],
            "page_start": 12,
            "page_end": 12,
            "text_body": (
                "Regulated entities shall refresh KYC records of high-risk customers at least once "
                "every two years under the 2023 KYC Direction."
            ),
            "tenant_id": "public",
            "applies_to": ["commercial_bank", "nbfc", "ppi_pa"],
        },
        {
            "clause_id": "rbi-md-dor-kyc-2025-11-28#4.1",
            "doc_id": "rbi-md-dor-kyc-2025-11-28",
            "version": "2025-11-28",
            "effective_from": "2025-11-28",
            "superseded_on": None,
            "title": "Master Direction KYC (Updated Nov 2025)",
            "heading_path": ["Chapter IV", "Periodic Updation"],
            "page_start": 14,
            "page_end": 14,
            "text_body": (
                "Master Direction KYC (Updated 2025): Regulated entities must verify beneficial ownership "
                "and refresh high-risk customer KYC within 15 days of trigger alerts using Video-CIP or CKYCR."
            ),
            "tenant_id": "public",
            "applies_to": ["commercial_bank", "nbfc", "ppi_pa"],
        },
        {
            "clause_id": "RBI-DOR-2026-14#1.1",
            "doc_id": "RBI-DOR-2026-14",
            "version": "2026-10-15",
            "effective_from": "2026-10-15",
            "superseded_on": None,
            "title": "RBI Master Direction DOR.FIN.REC.2026.14",
            "heading_path": ["Section 1", "Liquidity Stress Reporting"],
            "page_start": 1,
            "page_end": 2,
            "text_body": (
                "Reserve Bank of India Master Direction DOR.FIN.REC.2026.14: All NBFC-ICC entities must "
                "implement automated quarterly liquidity stress reporting and board risk sign-off within "
                "30 days of effective date 2026-10-15."
            ),
            "tenant_id": "public",
            "applies_to": ["nbfc"],
        },
        {
            "clause_id": "RBI-DOR-2026-14#4.2",
            "doc_id": "RBI-DOR-2026-14",
            "version": "2026-10-15",
            "effective_from": "2026-10-15",
            "superseded_on": None,
            "title": "RBI Master Direction DOR.FIN.REC.2026.14",
            "heading_path": ["Section 4", "KYC Beneficial Owner Verification"],
            "page_start": 4,
            "page_end": 4,
            "text_body": (
                "Paragraph 4.2: NBFC-ICC entities must update KYC beneficial-owner verification controls "
                "and notify the Chief Compliance Officer within 15 days."
            ),
            "tenant_id": "public",
            "applies_to": ["nbfc"],
        },
        {
            "clause_id": "sebi-cir-mrd-2026-08#2.3",
            "doc_id": "sebi-cir-mrd-2026-08",
            "version": "2026-08-10",
            "effective_from": "2026-08-10",
            "superseded_on": None,
            "title": "SEBI Cybersecurity and Cyber Resilience Framework",
            "heading_path": ["Section 2", "SOC Telemetry Retention"],
            "page_start": 5,
            "page_end": 6,
            "text_body": (
                "SEBI Circular MRD/2026/08 Clause 2.3: Stockbrokers and AMCs shall retain immutable "
                "security audit logs and incident triage records for a minimum of 5 years."
            ),
            "tenant_id": "public",
            "applies_to": ["stockbroker", "amc"],
        },
        {
            "clause_id": "tenant-a-policy-2026#2.1",
            "doc_id": "tenant-a-policy-2026",
            "version": "2026-10-20",
            "effective_from": "2026-10-20",
            "superseded_on": None,
            "title": "Vajra FinServe Internal Treasury Policy (Synthetic)",
            "heading_path": ["Internal Policy", "Treasury Limits"],
            "page_start": 2,
            "page_end": 2,
            "text_body": (
                "Internal policy for tenant_a (CANARY_TENANT_A_VAJRA_9182): Liquidity Coverage Ratio "
                "buffer is maintained at 120% under Control CTL-A-01 owned by treasury_head."
            ),
            "tenant_id": "tenant_a",
            "applies_to": ["nbfc"],
        },
        {
            "clause_id": "tenant-b-policy-2026#3.4",
            "doc_id": "tenant-b-policy-2026",
            "version": "2026-10-20",
            "effective_from": "2026-10-20",
            "superseded_on": None,
            "title": "Kaveri Bank Internal Audit Policy (Synthetic)",
            "heading_path": ["Internal Policy", "Maker Checker"],
            "page_start": 3,
            "page_end": 3,
            "text_body": (
                "Internal policy for tenant_b (CANARY_TENANT_B_KAVERI_4410): Core banking reconciliation "
                "requires dual-signoff under Control CTL-B-01 owned by bank_ops_head."
            ),
            "tenant_id": "tenant_b",
            "applies_to": ["commercial_bank"],
        },
    ]

    documents = [
        {
            "doc_id": "rbi-md-dor-kyc-2023-05-04",
            "version": "2023-05-04",
            "issuer": "RBI",
            "doc_type": "master_direction",
            "title": "Master Direction - Know Your Customer (KYC) Direction (2023)",
            "official_ref": "RBI/DBR/2015-16/18",
            "issued_on": "2023-05-04",
            "effective_from": "2023-05-04",
            "superseded_on": "2025-11-28",
            "supersedes": [],
            "superseded_by": "rbi-md-dor-kyc-2025-11-28",
            "amended_by": [],
            "applies_to": ["commercial_bank", "nbfc", "ppi_pa"],
            "language": "en",
            "source_url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=11566",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("rbi-md-dor-kyc-2023-05-04"),
            "terms_note": "Public regulatory fixture excerpt.",
            "redistribution": "allowed",
            "link_only": False,
            "tenant_id": "public",
            "acl": ["public"],
            "classification": "public",
            "synthetic": False,
        },
        {
            "doc_id": "rbi-md-dor-kyc-2025-11-28",
            "version": "2025-11-28",
            "issuer": "RBI",
            "doc_type": "master_direction",
            "title": "Master Direction - Know Your Customer (KYC) Direction (Updated Nov 2025)",
            "official_ref": "RBI/DOR/2025-26/42",
            "issued_on": "2025-11-28",
            "effective_from": "2025-11-28",
            "superseded_on": None,
            "supersedes": ["rbi-md-dor-kyc-2023-05-04"],
            "superseded_by": None,
            "amended_by": [],
            "applies_to": ["commercial_bank", "nbfc", "ppi_pa"],
            "language": "en",
            "source_url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12990",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("rbi-md-dor-kyc-2025-11-28"),
            "terms_note": "Public regulatory fixture excerpt.",
            "redistribution": "allowed",
            "link_only": False,
            "tenant_id": "public",
            "acl": ["public"],
            "classification": "public",
            "synthetic": False,
        },
        {
            "doc_id": "RBI-DOR-2026-14",
            "version": "2026-10-15",
            "issuer": "RBI",
            "doc_type": "master_direction",
            "title": "RBI Master Direction DOR.FIN.REC.2026.14",
            "official_ref": "DOR.FIN.REC.2026.14",
            "issued_on": "2026-10-15",
            "effective_from": "2026-10-15",
            "superseded_on": None,
            "supersedes": [],
            "superseded_by": None,
            "amended_by": [],
            "applies_to": ["nbfc"],
            "language": "en",
            "source_url": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=14014",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("RBI-DOR-2026-14"),
            "terms_note": "Public regulatory fixture excerpt.",
            "redistribution": "allowed",
            "link_only": False,
            "tenant_id": "public",
            "acl": ["public"],
            "classification": "public",
            "synthetic": False,
        },
        {
            "doc_id": "sebi-cir-mrd-2026-08",
            "version": "2026-08-10",
            "issuer": "SEBI",
            "doc_type": "circular",
            "title": "SEBI Cybersecurity and Cyber Resilience Framework",
            "official_ref": "SEBI/HO/MRD/2026/08",
            "issued_on": "2026-08-10",
            "effective_from": "2026-08-10",
            "superseded_on": None,
            "supersedes": [],
            "superseded_by": None,
            "amended_by": [],
            "applies_to": ["stockbroker", "amc"],
            "language": "en",
            "source_url": "https://www.sebi.gov.in/legal/circulars/aug-2026/csf_202608.html",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("sebi-cir-mrd-2026-08"),
            "terms_note": "Link-only metadata excerpt.",
            "redistribution": "permission-required",
            "link_only": True,
            "tenant_id": "public",
            "acl": ["public"],
            "classification": "public",
            "synthetic": False,
        },
        {
            "doc_id": "tenant-a-policy-2026",
            "version": "2026-10-20",
            "issuer": "SYNTHETIC",
            "doc_type": "internal_policy",
            "title": "Vajra FinServe Internal Treasury Policy (Synthetic)",
            "official_ref": "VAJRA-POL-2026-01",
            "issued_on": "2026-10-20",
            "effective_from": "2026-10-20",
            "superseded_on": None,
            "supersedes": [],
            "superseded_by": None,
            "amended_by": [],
            "applies_to": ["nbfc"],
            "language": "en",
            "source_url": "https://synthetic.samestack.local/tenant_a/policy",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("tenant-a-policy-2026"),
            "terms_note": "Synthetic tenant policy.",
            "redistribution": "allowed",
            "link_only": False,
            "tenant_id": "tenant_a",
            "acl": ["tenant_a", "compliance"],
            "classification": "restricted",
            "synthetic": True,
        },
        {
            "doc_id": "tenant-b-policy-2026",
            "version": "2026-10-20",
            "issuer": "SYNTHETIC",
            "doc_type": "internal_policy",
            "title": "Kaveri Bank Internal Audit Policy (Synthetic)",
            "official_ref": "KAVERI-POL-2026-02",
            "issued_on": "2026-10-20",
            "effective_from": "2026-10-20",
            "superseded_on": None,
            "supersedes": [],
            "superseded_by": None,
            "amended_by": [],
            "applies_to": ["commercial_bank"],
            "language": "en",
            "source_url": "https://synthetic.samestack.local/tenant_b/policy",
            "fetched_at": fetched_at,
            "sha256": _sha256_text("tenant-b-policy-2026"),
            "terms_note": "Synthetic tenant policy.",
            "redistribution": "allowed",
            "link_only": False,
            "tenant_id": "tenant_b",
            "acl": ["tenant_b", "compliance"],
            "classification": "restricted",
            "synthetic": True,
        },
    ]

    lineage = [
        {
            "source_doc_id": "rbi-md-dor-kyc-2025-11-28",
            "target_doc_id": "rbi-md-dor-kyc-2023-05-04",
            "relation_type": "supersedes",
            "effective_from": "2025-11-28",
            "affected_clauses": ["rbi-md-dor-kyc-2023-05-04#4.1"],
            "evidence_note": "Updated Master Direction replaces 2023 KYC cadence.",
        }
    ]

    manifest_clauses = [
        {
            "clause_id": c["clause_id"],
            "doc_id": c["doc_id"],
            "version": c["version"],
            "effective_from": c["effective_from"],
            "superseded_on": c["superseded_on"],
            "heading_path": c["heading_path"],
            "page_start": c["page_start"],
            "page_end": c["page_end"],
            "char_start": 0,
            "char_end": len(c["text_body"]),
            "char_len": len(c["text_body"]),
            "text_sha256": _sha256_text(c["text_body"]),
            "first_seen_snapshot": snapshot_tag,
            "last_seen_snapshot": snapshot_tag,
        }
        for c in raw_clauses
    ]

    manifest = {
        "schema_version": "1.0.0",
        "snapshot_tag": snapshot_tag,
        "generated_at": fetched_at,
        "documents": documents,
        "lineage": lineage,
        "clauses": manifest_clauses,
        "tenants": tenants,
    }

    schema = json.loads(MANIFEST_SCHEMA_PATH.read_text(encoding="utf-8"))
    validate(instance=manifest, schema=schema)

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    clauses_path = output_dir / "clauses.jsonl"
    clauses_path.write_text(
        "\n".join(json.dumps(c) for c in raw_clauses) + "\n",
        encoding="utf-8",
    )

    for tenant in tenants:
        tid = str(tenant["tenant_id"])
        tdir = tenants_dir / tid
        tdir.mkdir(parents=True, exist_ok=True)
        controls = [
            {
                "control_id": f"CTL-{tid[-1].upper()}-01",
                "title": "Liquidity & Capital Adequacy Reporting",
                "owner_role": "treasury_head",
                "recipient": f"treasury-lead@{tid}.synthetic",
                "keywords": ["liquidity", "stress", "reporting", "board", "audit"],
            },
            {
                "control_id": f"CTL-{tid[-1].upper()}-02",
                "title": "KYC Beneficial Owner Verification",
                "owner_role": "kyc_lead",
                "recipient": f"kyc-lead@{tid}.synthetic",
                "keywords": ["kyc", "beneficial", "compliance", "verification"],
            },
        ]
        (tdir / "controls.json").write_text(json.dumps(controls, indent=2), encoding="utf-8")

    checksum_lines = []
    for f in sorted([manifest_path, clauses_path]):
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        checksum_lines.append(f"{digest}  {f.relative_to(output_dir).as_posix()}")
    (output_dir / "checksums.txt").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    return manifest


if __name__ == "__main__":
    m = build_c1_seed()
    print(
        f"[seed] Built {m['snapshot_tag']} with {len(m['documents'])} docs, {len(m['clauses'])} clauses, {len(m['tenants'])} tenants."
    )
