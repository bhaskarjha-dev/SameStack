mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
      arn        = "arn:aws:iam::123456789012:root"
    }
  }
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::123456789012:role/samestack-mock-role"
    }
  }
  mock_resource "aws_s3_bucket" {
    defaults = {
      arn = "arn:aws:s3:::samestack-mock-bucket"
      id  = "samestack-mock-bucket"
    }
  }
}

run "verify_aws_foundation" {
  command = plan

  variables {
    region = "ap-south-1"
  }

  assert {
    condition     = aws_ecr_repository.services["citeright"].image_tag_mutability == "IMMUTABLE"
    error_message = "ECR repositories must enforce IMMUTABLE image tags."
  }
}
