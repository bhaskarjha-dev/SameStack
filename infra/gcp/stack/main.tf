terraform {
  required_version = ">= 1.10.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.31"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.31"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
  project = var.project_id
  region  = var.region
}

data "google_project" "current" {}

locals {
  common_labels = {
    project  = "samestack"
    load_run = var.load_run
    managed  = "opentofu"
  }
  iap_agent_member = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-iap.iam.gserviceaccount.com"
}

resource "random_password" "db_admin" {
  length  = 24
  special = false
}

resource "random_password" "db_app" {
  length  = 24
  special = false
}

# Service Accounts (least-privilege; tools SA intentionally carries zero IAM roles)
resource "google_service_account" "citeright" {
  account_id   = "cr-sa-${var.load_run}"
  display_name = "CiteRight Runtime (${var.load_run})"
}

resource "google_service_account" "dutybound" {
  account_id   = "db-sa-${var.load_run}"
  display_name = "Dutybound Runtime (${var.load_run})"
}

resource "google_service_account" "tools" {
  account_id   = "tools-sa-${var.load_run}"
  display_name = "Dutybound Isolated No-Role Tool Sandbox (${var.load_run})"
}

resource "google_service_account" "controlroom" {
  account_id   = "ui-sa-${var.load_run}"
  display_name = "ControlRoom UI Runtime (${var.load_run})"
}

resource "google_service_account" "jobs" {
  account_id   = "jobs-sa-${var.load_run}"
  display_name = "Migration & Seed Jobs (${var.load_run})"
}

# Cloud KMS asymmetric key for Dutybound approval receipts (zero private key in app)
resource "google_kms_key_ring" "samestack" {
  name     = "samestack-kr-${var.load_run}"
  location = var.region
}

resource "google_kms_crypto_key" "approval_signing" {
  name                       = "approval-receipt-${var.load_run}"
  key_ring                   = google_kms_key_ring.samestack.id
  purpose                    = "ASYMMETRIC_SIGN"
  destroy_scheduled_duration = "86400s"
  labels                     = local.common_labels

  version_template {
    algorithm        = "EC_SIGN_P256_SHA256"
    protection_level = "SOFTWARE"
  }
}

resource "google_kms_crypto_key_iam_member" "dutybound_signer" {
  crypto_key_id = google_kms_crypto_key.approval_signing.id
  role          = "roles/cloudkms.signerVerifier"
  member        = "serviceAccount:${google_service_account.dutybound.email}"
}

# Secret Manager references (runtime non-owner DSN vs jobs-only admin DSN)
resource "google_secret_manager_secret" "db_url" {
  secret_id = "samestack-db-url-${var.load_run}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "db_admin_url" {
  secret_id = "samestack-db-admin-${var.load_run}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "db_app_pwd" {
  secret_id = "samestack-db-app-pwd-${var.load_run}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "samestack-gemini-key-${var.load_run}"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "db_url" {
  secret      = google_secret_manager_secret.db_url.id
  secret_data = "postgresql://samestack_app:${random_password.db_app.result}@/${google_sql_database.samestack.name}?host=/cloudsql/${google_sql_database_instance.pg17.connection_name}"
}

resource "google_secret_manager_secret_version" "db_admin_url" {
  secret      = google_secret_manager_secret.db_admin_url.id
  secret_data = "postgresql://samestack_admin:${random_password.db_admin.result}@/${google_sql_database.samestack.name}?host=/cloudsql/${google_sql_database_instance.pg17.connection_name}"
}

resource "google_secret_manager_secret_version" "db_app_pwd" {
  secret      = google_secret_manager_secret.db_app_pwd.id
  secret_data = random_password.db_app.result
}

resource "google_secret_manager_secret_iam_member" "citeright_db_secret" {
  secret_id = google_secret_manager_secret.db_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.citeright.email}"
}

resource "google_secret_manager_secret_iam_member" "dutybound_db_secret" {
  secret_id = google_secret_manager_secret.db_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.dutybound.email}"
}

resource "google_secret_manager_secret_iam_member" "jobs_db_admin_secret" {
  secret_id = google_secret_manager_secret.db_admin_url.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_secret_manager_secret_iam_member" "jobs_db_app_pwd_secret" {
  secret_id = google_secret_manager_secret.db_app_pwd.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_secret_manager_secret_iam_member" "citeright_gemini_secret" {
  secret_id = google_secret_manager_secret.gemini_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.citeright.email}"
}

resource "google_secret_manager_secret_iam_member" "dutybound_gemini_secret" {
  secret_id = google_secret_manager_secret.gemini_api_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.dutybound.email}"
}

# Project-scoped roles for Agent Platform, Model Armor v4, and Cloud SQL client
resource "google_project_iam_member" "citeright_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.citeright.email}"
}

resource "google_project_iam_member" "dutybound_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.dutybound.email}"
}

resource "google_project_iam_member" "jobs_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.jobs.email}"
}

resource "google_project_iam_member" "citeright_aiplatform" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.citeright.email}"
}

resource "google_project_iam_member" "dutybound_aiplatform" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.dutybound.email}"
}

resource "google_project_iam_member" "dutybound_modelarmor" {
  project = var.project_id
  role    = "roles/modelarmor.user"
  member  = "serviceAccount:${google_service_account.dutybound.email}"
}

# Cloud SQL PostgreSQL 17+ (owner user separated from FORCE RLS app role)
resource "google_sql_database_instance" "pg17" {
  name                = "samestack-pg17-${var.load_run}"
  database_version    = "POSTGRES_17"
  region              = var.region
  deletion_protection = false

  settings {
    tier        = var.db_tier
    user_labels = local.common_labels
    ip_configuration {
      ipv4_enabled = true
    }
  }
}

resource "google_sql_database" "samestack" {
  name     = "samestack"
  instance = google_sql_database_instance.pg17.name
}

resource "google_sql_user" "admin" {
  name     = "samestack_admin"
  instance = google_sql_database_instance.pg17.name
  password = random_password.db_admin.result
}

resource "google_sql_user" "app" {
  name     = "samestack_app"
  instance = google_sql_database_instance.pg17.name
  password = random_password.db_app.result
}

# Google Cloud Model Armor v4 Template
resource "google_model_armor_template" "guardrail" {
  location    = var.model_armor_location
  template_id = "samestack-guard-${var.load_run}"
  labels      = local.common_labels

  filter_config {
    pi_and_jailbreak_filter_settings {
      filter_enforcement = "ENABLED"
      confidence_level   = "MEDIUM_AND_ABOVE"
    }
    malicious_uri_filter_settings {
      filter_enforcement = "ENABLED"
    }
  }
}

# Cloud Run v2 Services with Direct IAP (zero idle instances, non-root C7 images)
resource "google_cloud_run_v2_service" "citeright" {
  provider            = google-beta
  name                = "citeright-${var.load_run}"
  location            = var.region
  deletion_protection = false
  iap_enabled         = true
  labels              = local.common_labels

  template {
    service_account = google_service_account.citeright.email
    labels          = local.common_labels

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.pg17.connection_name]
      }
    }

    containers {
      image = var.citeright_image
      ports {
        container_port = 8000
      }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
      env {
        name  = "SAMESTACK_SERVICE"
        value = "citeright"
      }
      env {
        name  = "SAMESTACK_CLOUD"
        value = "gcp"
      }
      env {
        name  = "SAMESTACK_AUTH_MODE"
        value = "iap"
      }
      env {
        name  = "SAMESTACK_LEXICAL_BACKEND"
        value = var.lexical_backend
      }
      env {
        name  = "OAUTH_AUDIENCE"
        value = var.iap_audience
      }
      env {
        name  = "LOAD_RUN_ID"
        value = var.load_run
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_url.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "GEMINI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_api_key.secret_id
            version = "latest"
          }
        }
      }
      startup_probe {
        http_get {
          path = "/healthz"
          port = 8000
        }
      }
      liveness_probe {
        http_get {
          path = "/healthz"
          port = 8000
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service" "dutybound_tools" {
  provider            = google-beta
  name                = "dutybound-tools-${var.load_run}"
  location            = var.region
  deletion_protection = false
  ingress             = "INGRESS_TRAFFIC_ALL"
  labels              = local.common_labels

  template {
    service_account = google_service_account.tools.email
    labels          = local.common_labels

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image   = var.dutybound_image
      command = ["python", "-m", "workloads.dutybound_ref.cli", "tools"]
      ports {
        container_port = 8002
      }
      env {
        name  = "SAMESTACK_SERVICE"
        value = "dutybound-tools"
      }
      env {
        name  = "PORT"
        value = "8002"
      }
      startup_probe {
        http_get {
          path = "/healthz"
          port = 8002
        }
      }
      liveness_probe {
        http_get {
          path = "/healthz"
          port = 8002
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service" "dutybound" {
  provider            = google-beta
  name                = "dutybound-${var.load_run}"
  location            = var.region
  deletion_protection = false
  iap_enabled         = true
  labels              = local.common_labels

  template {
    service_account = google_service_account.dutybound.email
    labels          = local.common_labels

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.pg17.connection_name]
      }
    }

    containers {
      image = var.dutybound_image
      ports {
        container_port = 8001
      }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
      env {
        name  = "SAMESTACK_SERVICE"
        value = "dutybound"
      }
      env {
        name  = "SAMESTACK_CLOUD"
        value = "gcp"
      }
      env {
        name  = "SAMESTACK_AUTH_MODE"
        value = "iap"
      }
      env {
        name  = "OAUTH_AUDIENCE"
        value = var.iap_audience
      }
      env {
        name  = "CITERIGHT_IAP_AUDIENCE"
        value = var.iap_audience
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "MODEL_ARMOR_LOCATION"
        value = var.model_armor_location
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE"
        value = google_model_armor_template.guardrail.template_id
      }
      env {
        name  = "KMS_KEY_RESOURCE"
        value = google_kms_crypto_key.approval_signing.id
      }
      env {
        name  = "CITERIGHT_URL"
        value = google_cloud_run_v2_service.citeright.uri
      }
      env {
        name  = "TOOL_SANDBOX_URL"
        value = google_cloud_run_v2_service.dutybound_tools.uri
      }
      env {
        name  = "TOOL_SANDBOX_AUDIENCE"
        value = google_cloud_run_v2_service.dutybound_tools.uri
      }
      env {
        name  = "LOAD_RUN_ID"
        value = var.load_run
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_url.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "GEMINI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_api_key.secret_id
            version = "latest"
          }
        }
      }
      startup_probe {
        http_get {
          path = "/healthz"
          port = 8001
        }
      }
      liveness_probe {
        http_get {
          path = "/healthz"
          port = 8001
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service" "controlroom" {
  provider            = google-beta
  name                = "controlroom-${var.load_run}"
  location            = var.region
  deletion_protection = false
  iap_enabled         = true
  labels              = local.common_labels

  template {
    service_account = google_service_account.controlroom.email
    labels          = local.common_labels

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image = var.controlroom_image
      ports {
        container_port = 3000
      }
      env {
        name  = "SAMESTACK_CLOUD"
        value = "gcp"
      }
      env {
        name  = "CITERIGHT_URL"
        value = google_cloud_run_v2_service.citeright.uri
      }
      env {
        name  = "DUTYBOUND_URL"
        value = google_cloud_run_v2_service.dutybound.uri
      }
      env {
        name  = "SAMESTACK_AUTH_MODE"
        value = "iap"
      }
      env {
        name  = "CITERIGHT_IAP_AUDIENCE"
        value = var.iap_audience
      }
      env {
        name  = "DUTYBOUND_IAP_AUDIENCE"
        value = var.iap_audience
      }
      startup_probe {
        http_get {
          path = "/api/healthz"
          port = 3000
        }
      }
      liveness_probe {
        http_get {
          path = "/api/healthz"
          port = 3000
        }
      }
    }
  }
}

# Cloud Run Direct IAP Invoker (strictly the Google IAP service agent) & S2S IAP access bindings
resource "google_cloud_run_v2_service_iam_member" "citeright_iap_agent" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.citeright.name
  role     = "roles/run.invoker"
  member   = local.iap_agent_member
}

resource "google_cloud_run_v2_service_iam_member" "dutybound_iap_agent" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.dutybound.name
  role     = "roles/run.invoker"
  member   = local.iap_agent_member
}

resource "google_cloud_run_v2_service_iam_member" "controlroom_iap_agent" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.controlroom.name
  role     = "roles/run.invoker"
  member   = local.iap_agent_member
}

resource "google_cloud_run_v2_service_iam_member" "tools_invoked_by_dutybound" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.dutybound_tools.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.dutybound.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "dutybound_to_citeright" {
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.citeright.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "serviceAccount:${google_service_account.dutybound.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "controlroom_to_citeright" {
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.citeright.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "serviceAccount:${google_service_account.controlroom.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "controlroom_to_dutybound" {
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.dutybound.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "serviceAccount:${google_service_account.controlroom.email}"
}

resource "google_iap_web_cloud_run_service_iam_member" "human_controlroom" {
  for_each               = toset(var.iap_accessor_members)
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.controlroom.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

resource "google_iap_web_cloud_run_service_iam_member" "human_citeright" {
  for_each               = toset(var.iap_accessor_members)
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.citeright.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

resource "google_iap_web_cloud_run_service_iam_member" "human_dutybound" {
  for_each               = toset(var.iap_accessor_members)
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.dutybound.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

# Cloud Run v2 Jobs for idempotent schema migration and C1 seed
resource "google_cloud_run_v2_job" "migrate" {
  name                = "samestack-migrate-${var.load_run}"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    template {
      service_account = google_service_account.jobs.email
      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.pg17.connection_name]
        }
      }
      containers {
        image   = var.citeright_image
        command = ["python", "-m", "workloads.citeright_ref.cli", "migrate"]
        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
        env {
          name = "DATABASE_ADMIN_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_admin_url.secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "SAMESTACK_APP_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_app_pwd.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job" "seed" {
  name                = "samestack-seed-${var.load_run}"
  location            = var.region
  deletion_protection = false
  labels              = local.common_labels

  template {
    template {
      service_account = google_service_account.jobs.email
      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.pg17.connection_name]
        }
      }
      containers {
        image   = var.citeright_image
        command = ["python", "-m", "workloads.citeright_ref.cli", "seed"]
        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
        env {
          name  = "SAMESTACK_SEED_PG"
          value = "1"
        }
        env {
          name = "DATABASE_ADMIN_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_admin_url.secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
}
