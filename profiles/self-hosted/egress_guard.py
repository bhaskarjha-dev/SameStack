"""Standalone entrypoint re-exporting self-hosted egress verification for profiles/self-hosted/."""

from __future__ import annotations

import sys

from samestack.runner.egress_guard import EgressAuditResult, is_local_or_private_host, verify_selfhosted_config

__all__ = ["EgressAuditResult", "is_local_or_private_host", "verify_selfhosted_config"]

if __name__ == "__main__":
    res = verify_selfhosted_config()
    print(f"[self-hosted] passed={res.passed} external={res.external_destinations}")
    sys.exit(0 if res.passed else 1)
