"""IaC Drift detector implementing SameStack C5 IaC-Drift Contract."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import validate

from samestack.config import REPO_ROOT, git_commit_sha

DRIFT_SCHEMA_PATH = REPO_ROOT / "contracts/c5/iac-drift.schema.json"


def resolve_iac_tool(preferred: str = "tofu") -> tuple[str, str]:
    """Locate OpenTofu or Terraform executable cleanly across Linux/CI and Windows."""
    if preferred == "tofu":
        found = shutil.which("tofu")
        if found:
            return "tofu", found
        win_local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/OpenTofu/tofu.exe"
        if win_local.exists():
            return "tofu", str(win_local)
    found_tf = shutil.which("terraform")
    if found_tf:
        return "terraform", found_tf
    win_winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Packages"
    if win_winget.exists():
        matches = list(win_winget.glob("Hashicorp.Terraform_*/terraform.exe"))
        if matches:
            return "terraform", str(matches[0])
    found_tofu = shutil.which("tofu")
    if found_tofu:
        return "tofu", found_tofu
    raise FileNotFoundError("Neither 'tofu' nor 'terraform' binary is available on PATH.")


def parse_plan_json_changes(plan_stdout: str) -> list[dict[str, Any]]:
    """Parse OpenTofu/Terraform -json plan output lines for resource_drift or resource_change."""
    drifted: list[dict[str, Any]] = []
    for line in plan_stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") in {"resource_drift", "planned_change"}:
            change = ev.get("change", {})
            addr = change.get("resource", {}).get("addr") or ev.get("address")
            action = change.get("action")
            actions = change.get("actions") or ([action] if action else [])
            if addr and actions and actions != ["no-op"]:
                drifted.append({"address": str(addr), "actions": [str(a) for a in actions]})
    return drifted


def check_iac_drift(
    *,
    cloud: str,
    root_rel: str | None = None,
    var_file: Path | None = None,
    preferred_tool: str = "tofu",
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Run `<tool> plan -detailed-exitcode` and emit schema-valid C5 drift JSON."""
    target_rel = root_rel or f"infra/{cloud}/stack"
    target_dir = REPO_ROOT / target_rel
    tool_name, tool_exe = resolve_iac_tool(preferred_tool)

    cmd = [tool_exe, f"-chdir={target_dir}", "plan", "-detailed-exitcode", "-input=false", "-no-color", "-json"]
    if var_file is not None:
        cmd.append(f"-var-file={var_file}")

    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    drifted = parse_plan_json_changes(proc.stdout)

    add_cnt = sum(1 for d in drifted if "create" in d["actions"])
    chg_cnt = sum(1 for d in drifted if "update" in d["actions"] or "replace" in d["actions"])
    del_cnt = sum(1 for d in drifted if "delete" in d["actions"])

    if proc.returncode == 0:
        status = "clean"
        exit_code = 0
        notes = None
    elif proc.returncode == 2:
        status = "drift_detected"
        exit_code = 2
        notes = f"Detected {len(drifted)} drifted resource change(s)."
    else:
        combined = (proc.stdout + "\n" + proc.stderr).lower()
        if any(
            hint in combined
            for hint in (
                "no default",
                "credentials",
                "default credentials",
                "metadata",
                "required variable",
                "no value for required",
            )
        ):
            status = "plan_skipped_no_creds"
            exit_code = 1
            notes = "Skipped live plan: cloud credentials or required stack variables not configured."
        else:
            status = "error"
            exit_code = 1
            notes = (proc.stderr or proc.stdout).strip()[:400]

    report: dict[str, Any] = {
        "schema_version": "1.0.0",
        "cloud": cloud,
        "root": target_rel,
        "tool": tool_name,
        "status": status,
        "exit_code": exit_code,
        "drifted_resources": drifted,
        "add_count": add_cnt,
        "change_count": chg_cnt,
        "destroy_count": del_cnt,
        "checked_at": datetime.now(UTC).isoformat(),
        "commit_sha": git_commit_sha(),
        "notes": notes,
    }
    schema = json.loads(DRIFT_SCHEMA_PATH.read_text(encoding="utf-8"))
    validate(instance=report, schema=schema)

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
