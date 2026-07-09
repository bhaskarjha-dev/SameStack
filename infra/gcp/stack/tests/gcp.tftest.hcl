mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "123456"
    }
  }
}

mock_provider "google-beta" {}
mock_provider "random" {}

run "verify_gcp_stack_contract" {
  command = plan

  variables {
    project_id           = "demo-project-id"
    region               = "asia-south1"
    load_run             = "test01"
    citeright_image      = "asia-south1-docker.pkg.dev/demo-project-id/samestack/citeright@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    dutybound_image      = "asia-south1-docker.pkg.dev/demo-project-id/samestack/dutybound@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    controlroom_image    = "asia-south1-docker.pkg.dev/demo-project-id/samestack/controlroom@sha256:3333333333333333333333333333333333333333333333333333333333333333"
    iap_audience         = "/projects/123456/locations/asia-south1/services/samestack"
    iap_accessor_members = ["user:reviewer@synthetic.local"]
  }

  assert {
    condition     = google_sql_database_instance.pg17.database_version == "POSTGRES_17"
    error_message = "Cloud SQL must target PostgreSQL 17."
  }

  assert {
    condition     = google_sql_user.admin.name == "samestack_admin" && google_sql_user.app.name == "samestack_app"
    error_message = "DB migration admin user must stay separate from non-owner samestack_app."
  }

  assert {
    condition     = google_cloud_run_v2_service.citeright.iap_enabled == true && google_cloud_run_v2_service.dutybound.iap_enabled == true && google_cloud_run_v2_service.controlroom.iap_enabled == true
    error_message = "Direct IAP must be enabled on all edge Cloud Run services."
  }

  assert {
    condition     = google_cloud_run_v2_service_iam_member.citeright_iap_agent.role == "roles/run.invoker" && google_cloud_run_v2_service_iam_member.tools_invoked_by_dutybound.role == "roles/run.invoker"
    error_message = "IAP service agent and Dutybound tool invoker bindings must be provisioned."
  }

  assert {
    condition     = google_iap_web_cloud_run_service_iam_member.dutybound_to_citeright.role == "roles/iap.httpsResourceAccessor" && google_iap_web_cloud_run_service_iam_member.controlroom_to_dutybound.role == "roles/iap.httpsResourceAccessor"
    error_message = "S2S IAP accessor bindings must connect ControlRoom -> Dutybound -> CiteRight."
  }

  assert {
    condition     = google_cloud_run_v2_service.citeright.template[0].scaling[0].min_instance_count == 0
    error_message = "min_instance_count must stay 0 to avoid idle charges."
  }

  assert {
    condition     = google_kms_crypto_key.approval_signing.purpose == "ASYMMETRIC_SIGN"
    error_message = "Cloud KMS must provision an asymmetric signing key for Dutybound receipts."
  }

  assert {
    condition     = google_model_armor_template.guardrail.template_id == "samestack-guard-test01"
    error_message = "Model Armor v4 template must carry load_run suffix."
  }

  assert {
    condition     = contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "DATABASE_ADMIN_URL") && contains([for e in google_cloud_run_v2_job.migrate.template[0].template[0].containers[0].env : e.name], "SAMESTACK_APP_PASSWORD") && contains([for e in google_cloud_run_v2_job.seed.template[0].template[0].containers[0].env : e.name], "SAMESTACK_SEED_PG")
    error_message = "Cloud Run migration/seed jobs must inject admin DSN, app password sync, and seed trigger."
  }

  assert {
    condition     = google_cloud_run_v2_service.citeright.labels["load_run"] == "test01" && google_sql_database_instance.pg17.settings[0].user_labels["load_run"] == "test01"
    error_message = "All billable GCP resources must carry load_run labels for billing export reconciliation."
  }
}
