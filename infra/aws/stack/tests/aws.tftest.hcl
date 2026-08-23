mock_provider "aws" {
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::123456789012:role/samestack-mock-role"
    }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = {
      arn = "arn:aws:ecs:ap-south-1:123456789012:task-definition/samestack-mock:1"
    }
  }
  mock_resource "aws_bedrock_inference_profile" {
    defaults = {
      arn = "arn:aws:bedrock:ap-south-1:123456789012:application-inference-profile/mock01"
    }
  }
  mock_resource "aws_kms_key" {
    defaults = {
      arn = "arn:aws:kms:ap-south-1:123456789012:key/11111111-1111-1111-1111-111111111111"
    }
  }
  mock_resource "aws_lb" {
    defaults = {
      arn      = "arn:aws:elasticloadbalancing:ap-south-1:123456789012:loadbalancer/app/samestack-alb/abc123"
      dns_name = "samestack-alb-mock.ap-south-1.elb.amazonaws.com"
    }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = {
      arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:samestack-db-url-AbCdEf"
    }
  }
  mock_resource "aws_service_discovery_service" {
    defaults = {
      arn = "arn:aws:servicediscovery:ap-south-1:123456789012:service/srv-mock01"
    }
  }
  mock_resource "aws_nat_gateway" {
    defaults = {
      id = "nat-mock01"
    }
  }
  mock_resource "aws_cognito_user_pool" {
    defaults = {
      arn = "arn:aws:cognito-idp:ap-south-1:123456789012:userpool/ap-south-1_MockPool"
    }
  }
  mock_resource "aws_lb_target_group" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:ap-south-1:123456789012:targetgroup/samestack-mock-tg/1234567890abcdef"
    }
  }
  mock_resource "aws_lb_listener" {
    defaults = {
      arn = "arn:aws:elasticloadbalancing:ap-south-1:123456789012:listener/app/samestack-alb/abc123/def456"
    }
  }
}

mock_provider "random" {}

run "verify_aws_stack_contract" {
  command = plan

  variables {
    region            = "ap-south-1"
    load_run          = "test01"
    citeright_image   = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/citeright@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    dutybound_image   = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/dutybound@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    controlroom_image = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/controlroom@sha256:3333333333333333333333333333333333333333333333333333333333333333"
  }

  assert {
    condition     = aws_db_instance.pg17.engine == "postgres" && aws_db_instance.pg17.engine_version == "17"
    error_message = "RDS must target PostgreSQL 17."
  }

  assert {
    condition     = aws_db_instance.pg17.username == "samestack_admin" && aws_db_instance.pg17.publicly_accessible == false && aws_db_instance.pg17.storage_encrypted == true
    error_message = "RDS must use separated owner samestack_admin and stay private & encrypted."
  }

  assert {
    condition     = aws_kms_key.approval_signing.customer_master_key_spec == "ECC_NIST_P256" && aws_kms_key.approval_signing.key_usage == "SIGN_VERIFY"
    error_message = "AWS KMS key must be asymmetric ECC_NIST_P256 for approval receipts."
  }

  assert {
    condition     = aws_ecs_service.citeright.launch_type == "FARGATE" && aws_ecs_service.dutybound.launch_type == "FARGATE" && aws_ecs_service.dutybound_tools.launch_type == "FARGATE" && aws_ecs_service.controlroom.launch_type == "FARGATE"
    error_message = "All four workloads including isolated dutybound_tools must run on ECS Fargate."
  }

  assert {
    condition     = aws_service_discovery_private_dns_namespace.main.name == "samestack.local"
    error_message = "Private Cloud Map DNS namespace must be samestack.local for S2S calls."
  }

  assert {
    condition     = aws_bedrock_inference_profile.samestack_chat.name == "samestack-chat-test01"
    error_message = "Bedrock Application Inference Profile must carry load_run suffix."
  }
}

run "verify_aws_https_alb_listeners" {
  command = plan

  variables {
    region              = "ap-south-1"
    load_run            = "test02"
    acm_certificate_arn = "arn:aws:acm:ap-south-1:123456789012:certificate/mock-0001"
    citeright_image     = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/citeright@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    dutybound_image     = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/dutybound@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    controlroom_image   = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/samestack/controlroom@sha256:3333333333333333333333333333333333333333333333333333333333333333"
  }

  assert {
    condition     = length(aws_lb_listener.https) == 1 && length(aws_lb_listener_rule.citeright_api) == 1 && length(aws_lb_listener_rule.dutybound_api) == 1
    error_message = "HTTPS ALB listener and path rules must be provisioned when ACM certificate ARN is provided."
  }

  assert {
    condition     = length(aws_ecs_service.citeright.load_balancer) == 1 && length(aws_ecs_service.dutybound.load_balancer) == 1 && length(aws_ecs_service.controlroom.load_balancer) == 1
    error_message = "Edge ECS services must attach ALB target groups when HTTPS listener is active."
  }
}
