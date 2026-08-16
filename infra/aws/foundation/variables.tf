variable "region" {
  type        = string
  default     = "ap-south-1"
  description = "Primary AWS region (Mumbai) with fallback capability to us-east-1."
}

variable "name_prefix" {
  type        = string
  default     = "samestack"
  description = "Naming prefix for foundation buckets, ECR repos, and IAM roles."
}

variable "github_repository" {
  type        = string
  default     = "bhaskarjha-dev/samestack"
  description = "GitHub owner/repo permitted to assume CI OIDC role."
}

variable "budget_limit_usd" {
  type        = number
  default     = 15
  description = "Monthly gross spend alert cap in USD."
}

variable "alert_emails" {
  type        = list(string)
  default     = ["alerts@synthetic.samestack.local"]
  description = "Budget notification email recipients."
}
