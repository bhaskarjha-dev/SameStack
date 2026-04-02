param(
    [Parameter(Position = 0)]
    [ValidateSet("setup", "check", "test", "demo", "data", "eval", "forecast", "up", "load", "accept", "down", "residue", "reconcile", "drift", "run", "evidence", "clean")]
    [string]$Task = "check",
    [string]$Cloud = "gcp",
    [string]$Profile = "standard",
    [string]$Run = "latest"
)

$ErrorActionPreference = "Stop"

function Resolve-Tofu {
    $cmd = Get-Command tofu -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $localTofu = Join-Path $env:LOCALAPPDATA "Programs\OpenTofu\tofu.exe"
    if (Test-Path $localTofu) { return $localTofu }
    throw "OpenTofu (tofu) binary not found on PATH or at $localTofu"
}

function Invoke-Checked {
    param([scriptblock]$Block)
    & $Block
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

$tofu = Resolve-Tofu

switch ($Task) {
    "setup" {
        Invoke-Checked { uv sync --python 3.13 }
        Invoke-Checked { pnpm --dir workloads/controlroom_ref install }
    }
    "check" {
        Invoke-Checked { uv run ruff check src workloads tests scripts }
        Invoke-Checked { uv run ruff format --check src workloads tests scripts }
        Invoke-Checked { uv run pyrefly check }
        Invoke-Checked { uv lock --check }
        Invoke-Checked { uv run python scripts/check_hygiene.py }
        Invoke-Checked { & $tofu fmt -check -recursive infra/ }
        foreach ($dir in @("infra/gcp/foundation", "infra/gcp/stack", "infra/aws/foundation", "infra/aws/stack")) {
            Invoke-Checked { & $tofu "-chdir=$dir" init -backend=false }
            Invoke-Checked { & $tofu "-chdir=$dir" validate }
            Invoke-Checked { & $tofu "-chdir=$dir" test }
        }
        Invoke-Checked { pnpm --dir workloads/controlroom_ref run check }
        Invoke-Checked { uv run pytest tests/unit tests/contract tests/workload -v }
    }
    "test" {
        Invoke-Checked { uv run pytest tests/unit tests/contract tests/workload tests/e2e_assembly -v }
    }
    "demo" { Invoke-Checked { uv run samestack demo } }
    "data" { Invoke-Checked { uv run samestack data } }
    "eval" { Invoke-Checked { uv run samestack eval --profile $Profile } }
    "forecast" { Invoke-Checked { uv run samestack forecast --cloud $Cloud --profile $Profile } }
    "up" { Invoke-Checked { uv run samestack up --cloud $Cloud } }
    "load" { Invoke-Checked { uv run samestack load --cloud $Cloud } }
    "accept" { Invoke-Checked { uv run samestack accept --cloud $Cloud } }
    "down" { Invoke-Checked { uv run samestack down --cloud $Cloud } }
    "residue" { Invoke-Checked { uv run samestack residue --cloud $Cloud } }
    "reconcile" { Invoke-Checked { uv run samestack reconcile --run $Run } }
    "drift" { Invoke-Checked { uv run samestack drift --cloud $Cloud } }
    "run" { Invoke-Checked { uv run samestack run --cloud $Cloud } }
    "evidence" { Invoke-Checked { uv run samestack evidence } }
    "clean" {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue .pytest_cache, .ruff_cache, htmlcov, .coverage, workloads/controlroom_ref/.next
        Get-ChildItem -Path infra -Recurse -Force -Include ".terraform-tf", ".terraform.lock.hcl" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }
}
