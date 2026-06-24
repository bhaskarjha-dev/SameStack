variable "project_id" {
  type        = string
  description = "Google Cloud project ID for SameStack foundation resources."
}

variable "project_number" {
  type        = string
  default     = "000000000000"
  description = "Numeric Google Cloud project number used for budget scoping."
}

variable "region" {
  type        = string
  default     = "asia-south1"
  description = "Primary GCP region (Mumbai) with fallback capability to us-central1."
}

variable "github_repository" {
  type        = string
  default     = "bhaskarjha-dev/samestack"
  description = "GitHub owner/repo allowed to assume WIF OIDC credentials."
}

variable "billing_account_id" {
  type        = string
  default     = ""
  description = "Optional GCP billing account ID for budget alerts."
}

variable "budget_limit_usd" {
  type        = number
  default     = 15
  description = "Hard budget threshold in USD for trial spend protection."
}

variable "enable_cloud_build_trigger" {
  type        = bool
  default     = false
  description = "Enable GitHub-connected Cloud Build trigger when repo connection exists."
}
