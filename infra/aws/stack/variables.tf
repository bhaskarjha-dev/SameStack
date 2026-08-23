variable "region" {
  type        = string
  default     = "ap-south-1"
  description = "Primary AWS region (Mumbai) with fallback capability to us-east-1."
}

variable "load_run" {
  type        = string
  default     = "dev01"
  description = "Per-run identifier applied via default_tags for CUR 2.0/FOCUS reconciliation."
}

variable "citeright_image" {
  type        = string
  description = "Pinned C7 ECR image digest for CiteRight."
}

variable "dutybound_image" {
  type        = string
  description = "Pinned C7 ECR image digest for Dutybound."
}

variable "controlroom_image" {
  type        = string
  description = "Pinned C7 ECR image digest for ControlRoom."
}

variable "db_instance_class" {
  type        = string
  default     = "db.t4g.micro"
  description = "Cost-optimized RDS PostgreSQL 17 instance class."
}

variable "bedrock_foundation_model_arn" {
  type        = string
  default     = "arn:aws:bedrock:ap-south-1::foundation-model/anthropic.claude-3-5-haiku-20241022-v1:0"
  description = "Foundation model ARN copied into tagged Bedrock Application Inference Profile."
}

variable "acm_certificate_arn" {
  type        = string
  default     = ""
  description = "Optional ACM certificate ARN enabling HTTPS ALB + Cognito OIDC listener."
}
