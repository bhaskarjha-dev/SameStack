output "alb_arn" {
  value = aws_lb.edge.arn
}

output "alb_dns_name" {
  value = aws_lb.edge.dns_name
}

output "rds_endpoint" {
  value = aws_db_instance.pg17.endpoint
}

output "kms_key_arn" {
  value = aws_kms_key.approval_signing.arn
}

output "bedrock_profile_arn" {
  value = aws_bedrock_inference_profile.samestack_chat.arn
}

output "cognito_user_pool_id" {
  value = aws_cognito_user_pool.main.id
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "private_subnet_ids" {
  value = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

output "ecs_security_group_id" {
  value = aws_security_group.ecs.id
}

output "migrate_task_definition" {
  value = aws_ecs_task_definition.migrate.family
}

output "seed_task_definition" {
  value = aws_ecs_task_definition.seed.family
}
