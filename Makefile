.PHONY: setup check test demo data eval forecast up load accept down residue reconcile drift run evidence clean

CLOUD ?= gcp
PROFILE ?= standard
RUN ?= latest
TOFU ?= tofu

setup:
	uv sync --locked --python 3.13
	pnpm --dir workloads/controlroom_ref install --frozen-lockfile

check:
	uv run ruff check src workloads tests scripts
	uv run ruff format --check src workloads tests scripts
	uv run pyrefly check
	uv lock --check
	uv run python scripts/check_hygiene.py
	$(TOFU) fmt -check -recursive infra/
	$(TOFU) -chdir=infra/gcp/foundation init -backend=false && $(TOFU) -chdir=infra/gcp/foundation validate && $(TOFU) -chdir=infra/gcp/foundation test
	$(TOFU) -chdir=infra/gcp/stack init -backend=false && $(TOFU) -chdir=infra/gcp/stack validate && $(TOFU) -chdir=infra/gcp/stack test
	$(TOFU) -chdir=infra/aws/foundation init -backend=false && $(TOFU) -chdir=infra/aws/foundation validate && $(TOFU) -chdir=infra/aws/foundation test
	$(TOFU) -chdir=infra/aws/stack init -backend=false && $(TOFU) -chdir=infra/aws/stack validate && $(TOFU) -chdir=infra/aws/stack test
	pnpm --dir workloads/controlroom_ref run check
	uv run pytest tests/unit tests/contract tests/workload -v

test:
	uv run pytest tests/unit tests/contract tests/workload tests/e2e_assembly -v

demo:
	uv run samestack demo

data:
	uv run samestack data

eval:
	uv run samestack eval --profile $(PROFILE)

forecast:
	uv run samestack forecast --cloud $(CLOUD) --profile $(PROFILE)

up:
	uv run samestack up --cloud $(CLOUD)

load:
	uv run samestack load --cloud $(CLOUD)

accept:
	uv run samestack accept --cloud $(CLOUD)

down:
	uv run samestack down --cloud $(CLOUD)

residue:
	uv run samestack residue --cloud $(CLOUD)

reconcile:
	uv run samestack reconcile --run $(RUN)

drift:
	uv run samestack drift --cloud $(CLOUD)

run:
	uv run samestack run --cloud $(CLOUD)

evidence:
	uv run samestack evidence

clean:
	rm -rf .pytest_cache .ruff_cache htmlcov .coverage workloads/controlroom_ref/.next infra/*/*/.terraform-tf infra/*/*/.terraform.lock.hcl
