terraform {
  required_version = ">= 1.12.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.31"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  apis = toset([
    "run.googleapis.com",
    "sqladmin.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudkms.googleapis.com",
    "aiplatform.googleapis.com",
    "modelarmor.googleapis.com",
    "iap.googleapis.com",
    "cloudbuild.googleapis.com",
    "artifactregistry.googleapis.com",
    "bigquery.googleapis.com",
    "cloudasset.googleapis.com",
  ])
}

resource "google_project_service" "enabled" {
  for_each           = local.apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_storage_bucket" "tf_state" {
  name                        = "${var.project_id}-samestack-tfstate"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  labels = {
    project = "samestack"
    managed = "opentofu"
  }
}

resource "google_artifact_registry_repository" "containers" {
  location      = var.region
  repository_id = "samestack"
  description   = "Pinned non-root C7 container images for CiteRight, Dutybound, and ControlRoom"
  format        = "DOCKER"

  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  depends_on = [google_project_service.enabled]
}

resource "google_bigquery_dataset" "billing_export" {
  dataset_id                  = "samestack_billing_export"
  friendly_name               = "SameStack Billing Export"
  description                 = "Sink for Google Cloud gross billing export queried by DuckDB reconciliation"
  location                    = var.region
  delete_contents_on_destroy  = false
  default_table_expiration_ms = null

  labels = {
    project = "samestack"
    managed = "opentofu"
  }

  depends_on = [google_project_service.enabled]
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "samestack-github-pool"
  display_name              = "SameStack GitHub Actions OIDC"
  description               = "Keyless OIDC federation for GitHub Actions CI and drift checks"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub Actions OIDC Provider"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  attribute_condition = "assertion.repository == '${var.github_repository}'"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "ci_deployer" {
  account_id   = "samestack-ci-deployer"
  display_name = "SameStack CI OIDC Deployer"
}

resource "google_service_account_iam_member" "ci_wif" {
  service_account_id = google_service_account.ci_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

resource "google_cloudbuild_trigger" "containers" {
  count       = var.enable_cloud_build_trigger ? 1 : 0
  name        = "samestack-c7-build"
  location    = var.region
  description = "Build and push non-root C7 images to Artifact Registry"
  filename    = "infra/gcp/foundation/cloudbuild.yaml"

  github {
    owner = split("/", var.github_repository)[0]
    name  = split("/", var.github_repository)[1]
    push {
      branch = "^main$"
    }
  }

  substitutions = {
    _REGION = var.region
    _REPO   = google_artifact_registry_repository.containers.repository_id
  }

  depends_on = [google_project_service.enabled]
}

resource "google_billing_budget" "trial_cap" {
  count           = var.billing_account_id != "" ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = "SameStack Ephemeral Budget Guard"

  budget_filter {
    projects = ["projects/${var.project_number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.budget_limit_usd)
    }
  }

  threshold_rules {
    threshold_percent = 0.33
  }

  threshold_rules {
    threshold_percent = 1.0
  }
}
