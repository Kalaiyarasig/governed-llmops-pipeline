# Shared, account-level resources. Apply once (by an engineer, not CI):
#   - GitHub OIDC provider + deploy role (CI gets short-lived credentials, no AWS keys in GitHub)
#   - Release registry (DynamoDB) and audit bucket (S3) for the audit trail

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.80" }
  }
  backend "s3" {} # see envs/*.backend.hcl and README "Bootstrap"
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = { Project = "governed-llmops-pipeline", ManagedBy = "terraform" }
  }
}

variable "aws_region" {
  type    = string
  default = "eu-west-1"
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to assume the deploy role, e.g. Kalaiyarasig/governed-llmops-pipeline"
}

variable "github_owner_id" {
  type        = string
  default     = ""
  description = "Numeric owner id. Repos created after 15 July 2026 get OIDC subjects like repo:owner@<id>/repo@<id>:..."
}

variable "github_repo_id" {
  type    = string
  default = ""
}

variable "function_name_prefix" {
  type    = string
  default = "policy-assistant"
}

variable "enable_object_lock" {
  type        = bool
  default     = false
  description = "WORM audit bucket. Good for real audit; leave off for a demo so the bucket can be deleted."
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id  = data.aws_caller_identity.current.account_id
  bucket_name = "${var.function_name_prefix}-audit-${local.account_id}"

  repo_parts = split("/", var.github_repo)
  # Accept the classic subject and GitHub's immutable subject (owner and repo
  # ids pinned, so a deleted-and-recreated repo with the same name can't get in).
  github_subjects = concat(
    ["repo:${var.github_repo}:*"],
    var.github_owner_id != "" && var.github_repo_id != "" ? [
      "repo:${local.repo_parts[0]}@${var.github_owner_id}/${local.repo_parts[1]}@${var.github_repo_id}:*"
    ] : []
  )
}

# ---------- Audit trail ----------

resource "aws_dynamodb_table" "release_registry" {
  name         = "llmops-release-registry"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "environment"
  range_key    = "released_at"

  attribute {
    name = "environment"
    type = "S"
  }
  attribute {
    name = "released_at"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
  server_side_encryption {
    enabled = true
  }
}

resource "aws_s3_bucket" "audit" {
  bucket              = local.bucket_name
  object_lock_enabled = var.enable_object_lock
  force_destroy       = !var.enable_object_lock # demo teardown works; a locked audit bucket is never force-deleted
}

resource "aws_s3_bucket_versioning" "audit" {
  bucket = aws_s3_bucket.audit.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "audit" {
  bucket                  = aws_s3_bucket.audit.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "audit_tls_only" {
  bucket = aws_s3_bucket.audit.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.audit.arn, "${aws_s3_bucket.audit.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_s3_bucket_object_lock_configuration" "audit" {
  count  = var.enable_object_lock ? 1 : 0
  bucket = aws_s3_bucket.audit.id
  rule {
    default_retention {
      mode = "GOVERNANCE"
      days = 365
    }
  }
}

# ---------- GitHub Actions OIDC ----------

resource "aws_iam_openid_connect_provider" "github" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
}

resource "aws_iam_role" "github_deployer" {
  name = "github-llmops-deployer"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com" }
        StringLike   = { "token.actions.githubusercontent.com:sub" = local.github_subjects }
      }
    }]
  })
}

# Least privilege: CI can ship code to the assistant functions, run evals and
# write audit records. It cannot change IAM, networking or the infrastructure.
resource "aws_iam_role_policy" "github_deployer" {
  role = aws_iam_role.github_deployer.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "DeployAssistantFunctions"
        Effect = "Allow"
        Action = [
          "lambda:UpdateFunctionCode", "lambda:PublishVersion", "lambda:GetFunction",
          "lambda:GetFunctionConfiguration", "lambda:GetAlias", "lambda:UpdateAlias",
          "lambda:InvokeFunction",
        ]
        Resource = [
          "arn:${data.aws_partition.current.partition}:lambda:${var.aws_region}:${local.account_id}:function:${var.function_name_prefix}-*",
        ]
      },
      {
        Sid      = "WatchCanary"
        Effect   = "Allow"
        Action   = ["cloudwatch:GetMetricStatistics", "cloudwatch:DescribeAlarms"]
        Resource = "*"
      },
      {
        Sid    = "RunEvals"
        Effect = "Allow"
        Action = ["bedrock:InvokeModel", "bedrock:Converse"]
        Resource = [
          "arn:${data.aws_partition.current.partition}:bedrock:*::foundation-model/amazon.nova-*",
          "arn:${data.aws_partition.current.partition}:bedrock:*:${local.account_id}:inference-profile/eu.amazon.nova-*",
        ]
      },
      {
        Sid      = "WriteAuditRecords"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem"]
        Resource = aws_dynamodb_table.release_registry.arn
      },
      {
        Sid      = "AuditBucket"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject"]
        Resource = "${aws_s3_bucket.audit.arn}/*"
      },
      {
        Sid      = "AuditBucketList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.audit.arn
      },
    ]
  })
}

output "github_deployer_role_arn" {
  value = aws_iam_role.github_deployer.arn
}

output "audit_bucket" {
  value = aws_s3_bucket.audit.bucket
}

output "release_registry_table" {
  value = aws_dynamodb_table.release_registry.name
}
