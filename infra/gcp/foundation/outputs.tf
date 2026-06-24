output "state_bucket_name" {
  value = google_storage_bucket.tf_state.name
}

output "artifact_registry_url" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.containers.repository_id}"
}

output "workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}

output "ci_service_account_email" {
  value = google_service_account.ci_deployer.email
}

output "billing_export_dataset" {
  value = google_bigquery_dataset.billing_export.dataset_id
}
