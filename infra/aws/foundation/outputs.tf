output "state_bucket_name" {
  value = aws_s3_bucket.tf_state.id
}

output "ecr_repository_urls" {
  value = { for k, r in aws_ecr_repository.services : k => r.repository_url }
}

output "ci_role_arn" {
  value = aws_iam_role.ci_deployer.arn
}

output "billing_exports_bucket" {
  value = aws_s3_bucket.billing_exports.id
}
