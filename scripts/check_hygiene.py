"""Repository hygiene, privacy, dependency policy, and ADR/STRIDE link checks."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BANNED_DEPS = (
    "litellm",
    "langfuse",
    "locust",
    "llamaguard",
    "llama-guard",
    "modal",
    "kramak",
)

FORBIDDEN_STRINGS = (
    "my-career",
    "alphabet-ai-solutions",
    "gci-cmi-avd",
    "CONTRACT.md",
)

REQUIRED_ADRS = [f"{i:04d}-" for i in range(1, 11)]


def _check_git_exclusions() -> list[str]:
    errors: list[str] = []
    # .git/info/exclude is untracked and absent/empty in fresh CI checkouts; enforce it when local private specs exist.
    exclusion_files = [ROOT / ".gitignore"]
    if (ROOT / ".spec").exists() or (ROOT / "CONTRACT.md").exists():
        exclusion_files.append(ROOT / ".git/info/exclude")
    for path in exclusion_files:
        if not path.exists():
            errors.append(f"Missing exclusion file: {path.relative_to(ROOT)}")
            continue
        text = path.read_text(encoding="utf-8")
        if ".spec/" not in text:
            errors.append(f"{path.relative_to(ROOT)} must exclude .spec/")
        if "CONTRACT.md" not in text:
            errors.append(f"{path.relative_to(ROOT)} must exclude CONTRACT.md")

    git_exe = shutil.which("git") or "git"
    proc = subprocess.run(
        [git_exe, "ls-files"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        for tracked in proc.stdout.splitlines():
            norm = tracked.strip().replace("\\", "/")
            if (
                norm.startswith(".spec/")
                or norm == "CONTRACT.md"
                or norm.endswith(".tfstate")
                or ".tfstate." in norm
                or norm == ".env"
            ):
                errors.append(f"Forbidden file tracked by git: {norm}")
    return errors


def _check_dependencies() -> list[str]:
    errors: list[str] = []
    dep_files = [
        ROOT / "pyproject.toml",
        ROOT / "workloads/controlroom_ref/package.json",
    ]
    for path in dep_files:
        if not path.exists():
            continue
        low = path.read_text(encoding="utf-8").lower()
        for banned in BANNED_DEPS:
            if banned in low:
                errors.append(f"Banned dependency '{banned}' referenced in {path.relative_to(ROOT)}")

    for tf_file in ROOT.glob("infra/**/*.tf"):
        text = tf_file.read_text(encoding="utf-8")
        if "aws_dynamodb_table" in text and "lock" in text.lower():
            errors.append(f"DynamoDB lock table disallowed (use S3 use_lockfile=true): {tf_file}")

    for py_file in list(ROOT.glob("src/**/*.py")) + list(ROOT.glob("workloads/**/*.py")):
        text = py_file.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("import ", "from ")):
                low = stripped.lower()
                for banned in BANNED_DEPS:
                    if banned.replace("-", "_") in low or banned in low:
                        errors.append(f"Banned import '{banned}' in {py_file.relative_to(ROOT)}: {stripped}")
    return errors


def _check_privacy_and_prose() -> list[str]:
    errors: list[str] = []
    scan_roots = ["src", "workloads", "infra", "docs", "scripts", "profiles", "contracts", "configs"]
    files: list[Path] = []
    for root_name in scan_roots:
        p = ROOT / root_name
        if p.exists():
            files.extend(
                [
                    f
                    for f in p.rglob("*")
                    if f.is_file()
                    and f.suffix in {".py", ".ts", ".tsx", ".md", ".tf", ".yaml", ".yml", ".json", ".sql"}
                    and "node_modules" not in f.parts
                    and ".terraform" not in f.parts
                    and ".next" not in f.parts
                ]
            )
    for top in ("README.md", "Makefile", "compose.yaml", "pyproject.toml"):
        tp = ROOT / top
        if tp.exists():
            files.append(tp)

    for f in files:
        if f.name == "check_hygiene.py":
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for forbidden in FORBIDDEN_STRINGS:
            if forbidden in text:
                errors.append(f"Forbidden private string '{forbidden}' found in {f.relative_to(ROOT)}")
        if ".spec/" in text and f.name != "AGENTS.md":
            errors.append(f"Private '.spec/' reference found in {f.relative_to(ROOT)}")

    readme = ROOT / "README.md"
    if readme.exists():
        in_code_block = False
        for idx, line in enumerate(readme.read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip().startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block:
                continue
            if "\u2014" in line:
                errors.append(f"README.md line {idx} contains an em-dash")
            if "->" in line and "<!--" not in line:
                errors.append(f"README.md line {idx} contains prose arrow '->'")
    return errors


def _check_adrs_and_stride() -> list[str]:
    errors: list[str] = []
    adr_dir = ROOT / "docs/adr"
    if adr_dir.exists():
        adrs = sorted(adr_dir.glob("*.md"))
        for prefix in REQUIRED_ADRS:
            matches = [a for a in adrs if a.name.startswith(prefix)]
            if not matches:
                errors.append(f"Missing required ADR starting with {prefix} in docs/adr/")
                continue
            body = matches[0].read_text(encoding="utf-8")
            if "Rejected Alternatives" not in body:
                errors.append(f"{matches[0].name} missing 'Rejected Alternatives' section")
            if "Revisit Trigger" not in body:
                errors.append(f"{matches[0].name} missing 'Revisit Trigger' section")

    stride_files = [ROOT / "docs/threat-model/gcp.md", ROOT / "docs/threat-model/aws.md"]
    test_corpus = ""
    for p in list((ROOT / "tests").rglob("*.py")) + [ROOT / "src/samestack/runner/accept.py"]:
        if p.exists():
            test_corpus += p.read_text(encoding="utf-8", errors="ignore") + "\n"
    tf_test_corpus = ""
    for p in (ROOT / "infra").rglob("*.tftest.hcl"):
        tf_test_corpus += p.read_text(encoding="utf-8", errors="ignore") + "\n"
    combined_tests = test_corpus + "\n" + tf_test_corpus

    for sf in stride_files:
        if not sf.exists():
            continue
        text = sf.read_text(encoding="utf-8")
        # Every table row linking a test identifier like `ID1` or `test_foo` must exist in tests/accept/tftest.
        refs = set(
            re.findall(r"`((?:test_[a-zA-Z0-9_]+)|(?:(?:LC|ID|DN|CM|WL)[1-7])|(?:verify_[a-zA-Z0-9_]+))`", text)
        )
        if not refs:
            errors.append(f"{sf.relative_to(ROOT)} has zero linked automated test IDs")
        for ref in sorted(refs):
            if ref not in combined_tests:
                errors.append(f"{sf.relative_to(ROOT)} references missing test/check '{ref}'")
    return errors


def main() -> int:
    errors: list[str] = []
    errors.extend(_check_git_exclusions())
    errors.extend(_check_dependencies())
    errors.extend(_check_privacy_and_prose())
    errors.extend(_check_adrs_and_stride())
    if errors:
        print("[hygiene] FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("[hygiene] PASSED (exclusions, dependencies, privacy, prose, ADR/STRIDE links).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
