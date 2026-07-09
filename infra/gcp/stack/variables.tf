variable "project_id" {
  type        = string
  description = "Google Cloud project ID for timed SameStack deployment."
}

variable "region" {
  type        = string
  default     = "asia-south1"
  description = "Primary GCP region (Mumbai) or fallback us-central1."
}

variable "model_armor_location" {
  type        = string
  default     = "us-central1"
  description = "Model Armor v4 regional endpoint."
}

variable "load_run" {
  type        = string
  default     = "dev01"
  description = "Per-run identifier applied as GCP labels for BigQuery cost reconciliation."
}

variable "citeright_image" {
  type        = string
  description = "Pinned C7 OCI image digest for CiteRight."
}

variable "dutybound_image" {
  type        = string
  description = "Pinned C7 OCI image digest for Dutybound."
}

variable "controlroom_image" {
  type        = string
  description = "Pinned C7 OCI image digest for ControlRoom."
}

variable "db_tier" {
  type        = string
  default     = "db-f1-micro"
  description = "Cost-optimized Cloud SQL PostgreSQL 17 machine tier."
}

variable "lexical_backend" {
  type        = string
  default     = "ts_rank_cd"
  description = "Lexical SQL leg behind lexical(q, k): ts_rank_cd or pg_textsearch."
}

variable "iap_audience" {
  type        = string
  default     = ""
  description = "Expected Cloud Run Direct IAP JWT audience."
}

variable "iap_accessor_members" {
  type        = list(string)
  default     = []
  description = "Optional IAM principals (e.g. user:you@example.com) granted roles/iap.httpsResourceAccessor on edge Cloud Run services."
}
