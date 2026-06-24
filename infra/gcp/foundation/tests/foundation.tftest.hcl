mock_provider "google" {
  mock_resource "google_service_account" {
    defaults = {
      name  = "projects/demo-project-id/serviceAccounts/samestack-ci-deployer@demo-project-id.iam.gserviceaccount.com"
      email = "samestack-ci-deployer@demo-project-id.iam.gserviceaccount.com"
    }
  }
  mock_resource "google_iam_workload_identity_pool" {
    defaults = {
      name = "projects/123456/locations/global/workloadIdentityPools/samestack-github-pool"
    }
  }
}

run "verify_gcp_foundation" {
  command = plan

  variables {
    project_id = "demo-project-id"
    region     = "asia-south1"
  }

  assert {
    condition     = google_storage_bucket.tf_state.uniform_bucket_level_access == true
    error_message = "GCP state bucket must enforce uniform bucket-level access."
  }

  assert {
    condition     = google_artifact_registry_repository.containers.format == "DOCKER"
    error_message = "Artifact Registry must use DOCKER format."
  }
}
