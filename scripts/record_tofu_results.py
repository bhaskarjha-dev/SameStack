"""Execute OpenTofu (and Terraform when available) validate + mock-provider tests and record results/opentofu/."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime

from samestack.config import REPO_ROOT, git_commit_sha
from samestack.runner.drift import resolve_iac_tool

ROOTS = [
    "infra/gcp/foundation",
    "infra/gcp/stack",
    "infra/aws/foundation",
    "infra/aws/stack",
]


def _tool_version(exe: str) -> str:
    proc = subprocess.run([exe, "version"], capture_output=True, text=True, check=False)
    m = re.search(r"v?(\d+\.\d+\.\d+)", proc.stdout)
    return m.group(1) if m else "unknown"


def _eval_tool(tool_exe: str, *, extra_env: dict[str, str] | None = None) -> tuple[bool, list[dict[str, object]]]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    fmt_p = subprocess.run(
        [tool_exe, "fmt", "-check", "-recursive", "infra/"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    rows: list[dict[str, object]] = []
    for root in ROOTS:
        root_dir = REPO_ROOT / root
        (root_dir / ".terraform.lock.hcl").unlink(missing_ok=True)
        init_p = subprocess.run(
            [tool_exe, f"-chdir={root_dir}", "init", "-backend=false", "-input=false"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        val_p = subprocess.run(
            [tool_exe, f"-chdir={root_dir}", "validate", "-json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        test_p = subprocess.run(
            [tool_exe, f"-chdir={root_dir}", "test"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        (root_dir / ".terraform.lock.hcl").unlink(missing_ok=True)
        rows.append(
            {
                "root": root,
                "validate_ok": init_p.returncode == 0 and val_p.returncode == 0,
                "test_ok": init_p.returncode == 0 and test_p.returncode == 0,
            }
        )
    return fmt_p.returncode == 0, rows


def main() -> int:
    tool_name, tofu_exe = resolve_iac_tool("tofu")
    tofu_version = _tool_version(tofu_exe) if tool_name else "unknown"
    tofu_fmt_ok, tofu_rows = _eval_tool(tofu_exe)
    passed_stacks = sum(1 for r in tofu_rows if r["validate_ok"] and r["test_ok"])
    all_passed = tofu_fmt_ok and passed_stacks == len(ROOTS)

    tf_version: str | None = None
    tf_rows: list[dict[str, object]] | None = None
    tf_passed = False
    try:
        tf_name, tf_exe = resolve_iac_tool("terraform")
        if tf_name == "terraform":
            tf_version = _tool_version(tf_exe)
            _, tf_rows = _eval_tool(tf_exe, extra_env={"TF_DATA_DIR": ".terraform-tf"})
            tf_passed = sum(1 for r in tf_rows if r["validate_ok"] and r["test_ok"]) == len(ROOTS)
            all_passed = all_passed and tf_passed
    except FileNotFoundError:
        pass

    short_sha = git_commit_sha()[:7]
    day_tag = f"{datetime.now(UTC).date().isoformat()}-{short_sha}"
    out_dir = REPO_ROOT / "results/opentofu" / day_tag
    out_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "schema_version": "1.0.0",
        "tofu_version": tofu_version,
        "terraform_version": tf_version,
        "fmt_ok": tofu_fmt_ok,
        "total_stacks": len(ROOTS),
        "passed_stacks": passed_stacks,
        "terraform_all_passed": tf_passed if tf_rows is not None else None,
        "all_passed": all_passed,
        "roots": tofu_rows,
        "terraform_roots": tf_rows,
        "timestamp": datetime.now(UTC).isoformat(),
        "commit": short_sha,
    }
    (out_dir / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tf_msg = f" + Terraform {tf_version}" if tf_version else ""
    print(
        f"[opentofu] {passed_stacks}/{len(ROOTS)} roots validated and tested under OpenTofu {tofu_version}{tf_msg}."
    )
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
