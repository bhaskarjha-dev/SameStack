output "citeright_uri" {
  value = google_cloud_run_v2_service.citeright.uri
}

output "dutybound_uri" {
  value = google_cloud_run_v2_service.dutybound.uri
}

output "dutybound_tools_uri" {
  value = google_cloud_run_v2_service.dutybound_tools.uri
}

output "controlroom_uri" {
  value = google_cloud_run_v2_service.controlroom.uri
}

output "cloud_sql_connection" {
  value = google_sql_database_instance.pg17.connection_name
}

output "kms_key_id" {
  value = google_kms_crypto_key.approval_signing.id
}

output "model_armor_template_id" {
  value = google_model_armor_template.guardrail.template_id
}

output "migrate_job_name" {
  value = google_cloud_run_v2_job.migrate.name
}

output "seed_job_name" {
  value = google_cloud_run_v2_job.seed.name
}
