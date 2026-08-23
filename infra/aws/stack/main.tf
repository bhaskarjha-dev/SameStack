terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project  = "samestack"
      load_run = var.load_run
      managed  = "opentofu"
    }
  }
}

data "aws_caller_identity" "current" {}

resource "random_password" "db_admin" {
  length  = 24
  special = false
}

resource "random_password" "db_app" {
  length  = 24
  special = false
}

# Isolated VPC with public ALB subnets and NAT-egress private ECS/RDS subnets
resource "aws_vpc" "main" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = { Name = "samestack-vpc-${var.load_run}" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "samestack-igw-${var.load_run}" }
}

resource "aws_subnet" "public_a" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.42.1.0/24"
  availability_zone       = "${var.region}a"
  map_public_ip_on_launch = true
  tags                    = { Name = "samestack-pub-a-${var.load_run}" }
}

resource "aws_subnet" "public_b" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.42.2.0/24"
  availability_zone       = "${var.region}b"
  map_public_ip_on_launch = true
  tags                    = { Name = "samestack-pub-b-${var.load_run}" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.42.11.0/24"
  availability_zone = "${var.region}a"
  tags              = { Name = "samestack-priv-a-${var.load_run}" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.42.12.0/24"
  availability_zone = "${var.region}b"
  tags              = { Name = "samestack-priv-b-${var.load_run}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "samestack-pub-rt-${var.load_run}" }
}

resource "aws_route_table_association" "pub_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "pub_b" {
  subnet_id      = aws_subnet.public_b.id
  route_table_id = aws_route_table.public.id
}

resource "aws_eip" "nat" {
  domain = "vpc"
  tags   = { Name = "samestack-nat-eip-${var.load_run}" }
}

resource "aws_nat_gateway" "main" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public_a.id
  depends_on    = [aws_internet_gateway.main]
  tags          = { Name = "samestack-nat-${var.load_run}" }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main.id
  }
  tags = { Name = "samestack-priv-rt-${var.load_run}" }
}

resource "aws_route_table_association" "priv_a" {
  subnet_id      = aws_subnet.private_a.id
  route_table_id = aws_route_table.private.id
}

resource "aws_route_table_association" "priv_b" {
  subnet_id      = aws_subnet.private_b.id
  route_table_id = aws_route_table.private.id
}

# Security Groups (least-privilege ingress; RDS TCP 5432 restricted strictly to ECS SG)
resource "aws_security_group" "alb" {
  name        = "samestack-alb-sg-${var.load_run}"
  description = "ALB ingress from edge callers"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "ecs" {
  name        = "samestack-ecs-sg-${var.load_run}"
  description = "ECS Fargate tasks accepting traffic solely from ALB and VPC peers"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port       = 3000
    to_port         = 8002
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
    self            = true
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "rds" {
  name        = "samestack-rds-sg-${var.load_run}"
  description = "RDS PostgreSQL 17 private ingress strictly from ECS Fargate SG"
  vpc_id      = aws_vpc.main.id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.ecs.id]
  }
}

# RDS PostgreSQL 17+ (owner samestack_admin separated from FORCE RLS non-owner samestack_app)
resource "aws_db_subnet_group" "pg17" {
  name       = "samestack-dbsub-${var.load_run}"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

resource "aws_db_instance" "pg17" {
  identifier             = "samestack-pg17-${var.load_run}"
  engine                 = "postgres"
  engine_version         = "17"
  instance_class         = var.db_instance_class
  allocated_storage      = 20
  storage_type           = "gp3"
  storage_encrypted      = true
  db_name                = "samestack"
  username               = "samestack_admin"
  password               = random_password.db_admin.result
  db_subnet_group_name   = aws_db_subnet_group.pg17.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = false
  skip_final_snapshot    = true
  deletion_protection    = false
}

# AWS KMS Asymmetric ECC P-256 Key for Dutybound Approval Receipts
resource "aws_kms_key" "approval_signing" {
  description              = "Dutybound asymmetric approval signing key (${var.load_run})"
  key_usage                = "SIGN_VERIFY"
  customer_master_key_spec = "ECC_NIST_P256"
  deletion_window_in_days  = 7
}

# Secrets Manager secrets (runtime non-owner DSN vs jobs-only admin DSN)
resource "aws_secretsmanager_secret" "db_url" {
  name                    = "samestack-db-url-${var.load_run}"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "db_url" {
  secret_id     = aws_secretsmanager_secret.db_url.id
  secret_string = "postgresql://samestack_app:${random_password.db_app.result}@${aws_db_instance.pg17.endpoint}/${aws_db_instance.pg17.db_name}?sslmode=require"
}

resource "aws_secretsmanager_secret" "db_admin_url" {
  name                    = "samestack-db-admin-${var.load_run}"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "db_admin_url" {
  secret_id     = aws_secretsmanager_secret.db_admin_url.id
  secret_string = "postgresql://samestack_admin:${random_password.db_admin.result}@${aws_db_instance.pg17.endpoint}/${aws_db_instance.pg17.db_name}?sslmode=require"
}

resource "aws_secretsmanager_secret" "db_app_pwd" {
  name                    = "samestack-db-app-pwd-${var.load_run}"
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "db_app_pwd" {
  secret_id     = aws_secretsmanager_secret.db_app_pwd.id
  secret_string = random_password.db_app.result
}

# Tagged Bedrock Application Inference Profile (with cost-allocation load_run tag)
resource "aws_bedrock_inference_profile" "samestack_chat" {
  name = "samestack-chat-${var.load_run}"

  model_source {
    copy_from = var.bedrock_foundation_model_arn
  }
}

# Least-privilege ECS Execution Roles & Isolated Task Roles
resource "aws_iam_role" "ecs_execution" {
  name = "samestack-ecs-exec-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ecs_execution" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "ecs_exec_secrets" {
  name = "samestack-exec-secrets"
  role = aws_iam_role.ecs_execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = [aws_secretsmanager_secret.db_url.arn]
    }]
  })
}

resource "aws_iam_role" "jobs_execution" {
  name = "samestack-jobs-exec-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "jobs_execution" {
  role       = aws_iam_role.jobs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "jobs_exec_secrets" {
  name = "samestack-jobs-secrets"
  role = aws_iam_role.jobs_execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["secretsmanager:GetSecretValue"]
      Resource = [
        aws_secretsmanager_secret.db_admin_url.arn,
        aws_secretsmanager_secret.db_app_pwd.arn,
      ]
    }]
  })
}

resource "aws_iam_role" "citeright_task" {
  name = "samestack-citeright-task-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role" "dutybound_task" {
  name = "samestack-dutybound-task-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Isolated no-role tool sandbox task role intentionally has zero attached or inline policies
resource "aws_iam_role" "tools_task" {
  name = "samestack-tools-norole-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role" "controlroom_task" {
  name = "samestack-controlroom-task-${var.load_run}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "citeright_bedrock" {
  name = "citeright-bedrock"
  role = aws_iam_role.citeright_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = [aws_bedrock_inference_profile.samestack_chat.arn]
    }]
  })
}

resource "aws_iam_role_policy" "dutybound_bedrock_kms" {
  name = "dutybound-bedrock-kms"
  role = aws_iam_role.dutybound_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        Resource = [aws_bedrock_inference_profile.samestack_chat.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Sign", "kms:GetPublicKey"]
        Resource = [aws_kms_key.approval_signing.arn]
      }
    ]
  })
}

# Private AWS Cloud Map DNS for S2S discovery (citeright, dutybound, tools)
resource "aws_service_discovery_private_dns_namespace" "main" {
  name        = "samestack.local"
  description = "Private service discovery for SameStack ECS Fargate services (${var.load_run})"
  vpc         = aws_vpc.main.id
}

resource "aws_service_discovery_service" "citeright" {
  name = "citeright"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      ttl  = 10
      type = "A"
    }
    routing_policy = "MULTIVALUE"
  }
}

resource "aws_service_discovery_service" "dutybound" {
  name = "dutybound"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      ttl  = 10
      type = "A"
    }
    routing_policy = "MULTIVALUE"
  }
}

resource "aws_service_discovery_service" "tools" {
  name = "tools"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      ttl  = 10
      type = "A"
    }
    routing_policy = "MULTIVALUE"
  }
}

# Cognito + HTTPS Application Load Balancer OIDC Edge Auth
resource "aws_cognito_user_pool" "main" {
  name = "samestack-pool-${var.load_run}"
}

resource "aws_cognito_user_pool_domain" "main" {
  domain       = "samestack-${var.load_run}-${data.aws_caller_identity.current.account_id}"
  user_pool_id = aws_cognito_user_pool.main.id
}

resource "aws_cognito_user_pool_client" "alb" {
  name                                 = "samestack-alb-client"
  user_pool_id                         = aws_cognito_user_pool.main.id
  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["https://${aws_lb.edge.dns_name}/oauth2/idpresponse"]
}

resource "aws_lb" "edge" {
  name               = "samestack-alb-${var.load_run}"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = [aws_subnet.public_a.id, aws_subnet.public_b.id]
}

resource "aws_lb_target_group" "citeright" {
  name        = "cr-tg-${var.load_run}"
  port        = 8000
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"
  health_check {
    path = "/healthz"
  }
}

resource "aws_lb_target_group" "dutybound" {
  name        = "db-tg-${var.load_run}"
  port        = 8001
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"
  health_check {
    path = "/healthz"
  }
}

resource "aws_lb_target_group" "controlroom" {
  name        = "ui-tg-${var.load_run}"
  port        = 3000
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"
  health_check {
    path = "/api/healthz"
  }
}

resource "aws_lb_listener" "https" {
  count             = var.acm_certificate_arn != "" ? 1 : 0
  load_balancer_arn = aws_lb.edge.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.acm_certificate_arn

  default_action {
    type = "authenticate-cognito"
    authenticate_cognito {
      user_pool_arn       = aws_cognito_user_pool.main.arn
      user_pool_client_id = aws_cognito_user_pool_client.alb.id
      user_pool_domain    = aws_cognito_user_pool_domain.main.domain
    }
  }

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.controlroom.arn
  }
}

resource "aws_lb_listener_rule" "citeright_api" {
  count        = var.acm_certificate_arn != "" ? 1 : 0
  listener_arn = aws_lb_listener.https[0].arn
  priority     = 10

  condition {
    path_pattern {
      values = ["/v1/search*", "/v1/answer*", "/v1/changes*", "/mcp*"]
    }
  }

  action {
    type  = "authenticate-cognito"
    order = 1
    authenticate_cognito {
      user_pool_arn       = aws_cognito_user_pool.main.arn
      user_pool_client_id = aws_cognito_user_pool_client.alb.id
      user_pool_domain    = aws_cognito_user_pool_domain.main.domain
    }
  }

  action {
    type             = "forward"
    order            = 2
    target_group_arn = aws_lb_target_group.citeright.arn
  }
}

resource "aws_lb_listener_rule" "dutybound_api" {
  count        = var.acm_certificate_arn != "" ? 1 : 0
  listener_arn = aws_lb_listener.https[0].arn
  priority     = 20

  condition {
    path_pattern {
      values = ["/v1/runs*", "/v1/approvals*", "/a2a*", "/.well-known/agent-card.json"]
    }
  }

  action {
    type  = "authenticate-cognito"
    order = 1
    authenticate_cognito {
      user_pool_arn       = aws_cognito_user_pool.main.arn
      user_pool_client_id = aws_cognito_user_pool_client.alb.id
      user_pool_domain    = aws_cognito_user_pool_domain.main.domain
    }
  }

  action {
    type             = "forward"
    order            = 2
    target_group_arn = aws_lb_target_group.dutybound.arn
  }
}

# ECS Fargate Cluster, Task Definitions, and Services
resource "aws_ecs_cluster" "main" {
  name = "samestack-ecs-${var.load_run}"
}

resource "aws_cloudwatch_log_group" "ecs" {
  name              = "/ecs/samestack-${var.load_run}"
  retention_in_days = 7
}

resource "aws_ecs_task_definition" "citeright" {
  family                   = "samestack-citeright-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.citeright_task.arn

  container_definitions = jsonencode([
    {
      name      = "citeright"
      image     = var.citeright_image
      essential = true
      user      = "10001:10001"
      portMappings = [{
        containerPort = 8000
        protocol      = "tcp"
      }]
      environment = [
        { name = "SAMESTACK_SERVICE", value = "citeright" },
        { name = "SAMESTACK_CLOUD", value = "aws" },
        { name = "SAMESTACK_AUTH_MODE", value = "alb" },
        { name = "SAMESTACK_LEXICAL_BACKEND", value = "ts_rank_cd" },
        { name = "ALB_EXPECTED_ARN", value = aws_lb.edge.arn },
        { name = "BEDROCK_PROFILE_ID", value = aws_bedrock_inference_profile.samestack_chat.arn },
        { name = "AWS_REGION", value = var.region },
        { name = "LOAD_RUN_ID", value = var.load_run },
      ]
      secrets = [
        { name = "DATABASE_URL", valueFrom = aws_secretsmanager_secret.db_url.arn }
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "citeright"
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "dutybound" {
  family                   = "samestack-dutybound-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.dutybound_task.arn

  container_definitions = jsonencode([
    {
      name      = "dutybound"
      image     = var.dutybound_image
      essential = true
      user      = "10001:10001"
      portMappings = [{
        containerPort = 8001
        protocol      = "tcp"
      }]
      environment = [
        { name = "SAMESTACK_SERVICE", value = "dutybound" },
        { name = "SAMESTACK_CLOUD", value = "aws" },
        { name = "SAMESTACK_AUTH_MODE", value = "alb" },
        { name = "ALB_EXPECTED_ARN", value = aws_lb.edge.arn },
        { name = "KMS_KEY_RESOURCE", value = aws_kms_key.approval_signing.arn },
        { name = "BEDROCK_PROFILE_ID", value = aws_bedrock_inference_profile.samestack_chat.arn },
        { name = "CITERIGHT_URL", value = "http://citeright.samestack.local:8000" },
        { name = "TOOL_SANDBOX_URL", value = "http://tools.samestack.local:8002" },
        { name = "AWS_REGION", value = var.region },
        { name = "LOAD_RUN_ID", value = var.load_run },
      ]
      secrets = [
        { name = "DATABASE_URL", valueFrom = aws_secretsmanager_secret.db_url.arn }
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "dutybound"
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "dutybound_tools" {
  family                   = "samestack-tools-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.tools_task.arn

  container_definitions = jsonencode([
    {
      name      = "dutybound-tools"
      image     = var.dutybound_image
      essential = true
      user      = "10001:10001"
      command   = ["python", "-m", "workloads.dutybound_ref.cli", "tools"]
      portMappings = [{
        containerPort = 8002
        protocol      = "tcp"
      }]
      environment = [
        { name = "SAMESTACK_SERVICE", value = "dutybound-tools" },
        { name = "PORT", value = "8002" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "dutybound-tools"
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "controlroom" {
  family                   = "samestack-controlroom-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.controlroom_task.arn

  container_definitions = jsonencode([
    {
      name      = "controlroom"
      image     = var.controlroom_image
      essential = true
      user      = "10001:10001"
      portMappings = [{
        containerPort = 3000
        protocol      = "tcp"
      }]
      environment = [
        { name = "PORT", value = "3000" },
        { name = "SAMESTACK_CLOUD", value = "aws" },
        { name = "SAMESTACK_AUTH_MODE", value = "alb" },
        { name = "CITERIGHT_URL", value = "http://citeright.samestack.local:8000" },
        { name = "DUTYBOUND_URL", value = "http://dutybound.samestack.local:8001" },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "controlroom"
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "migrate" {
  family                   = "samestack-migrate-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.jobs_execution.arn
  task_role_arn            = aws_iam_role.citeright_task.arn

  container_definitions = jsonencode([
    {
      name      = "migrate"
      image     = var.citeright_image
      essential = true
      user      = "10001:10001"
      command   = ["python", "-m", "workloads.citeright_ref.cli", "migrate"]
      secrets = [
        { name = "DATABASE_ADMIN_URL", valueFrom = aws_secretsmanager_secret.db_admin_url.arn },
        { name = "SAMESTACK_APP_PASSWORD", valueFrom = aws_secretsmanager_secret.db_app_pwd.arn },
      ]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "migrate"
        }
      }
    }
  ])
}

resource "aws_ecs_task_definition" "seed" {
  family                   = "samestack-seed-${var.load_run}"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.jobs_execution.arn
  task_role_arn            = aws_iam_role.citeright_task.arn

  container_definitions = jsonencode([
    {
      name        = "seed"
      image       = var.citeright_image
      essential   = true
      user        = "10001:10001"
      command     = ["python", "-m", "workloads.citeright_ref.cli", "seed"]
      environment = [{ name = "SAMESTACK_SEED_PG", value = "1" }]
      secrets     = [{ name = "DATABASE_ADMIN_URL", valueFrom = aws_secretsmanager_secret.db_admin_url.arn }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.ecs.name
          awslogs-region        = var.region
          awslogs-stream-prefix = "seed"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "citeright" {
  name            = "citeright"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.citeright.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets         = [aws_subnet.private_a.id, aws_subnet.private_b.id]
    security_groups = [aws_security_group.ecs.id]
  }

  service_registries {
    registry_arn = aws_service_discovery_service.citeright.arn
  }

  dynamic "load_balancer" {
    for_each = var.acm_certificate_arn != "" ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.citeright.arn
      container_name   = "citeright"
      container_port   = 8000
    }
  }
}

resource "aws_ecs_service" "dutybound" {
  name            = "dutybound"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.dutybound.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets         = [aws_subnet.private_a.id, aws_subnet.private_b.id]
    security_groups = [aws_security_group.ecs.id]
  }

  service_registries {
    registry_arn = aws_service_discovery_service.dutybound.arn
  }

  dynamic "load_balancer" {
    for_each = var.acm_certificate_arn != "" ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.dutybound.arn
      container_name   = "dutybound"
      container_port   = 8001
    }
  }
}

resource "aws_ecs_service" "dutybound_tools" {
  name            = "dutybound-tools"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.dutybound_tools.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets         = [aws_subnet.private_a.id, aws_subnet.private_b.id]
    security_groups = [aws_security_group.ecs.id]
  }

  service_registries {
    registry_arn = aws_service_discovery_service.tools.arn
  }
}

resource "aws_ecs_service" "controlroom" {
  name            = "controlroom"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.controlroom.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets         = [aws_subnet.private_a.id, aws_subnet.private_b.id]
    security_groups = [aws_security_group.ecs.id]
  }

  dynamic "load_balancer" {
    for_each = var.acm_certificate_arn != "" ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.controlroom.arn
      container_name   = "controlroom"
      container_port   = 3000
    }
  }
}
