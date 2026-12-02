# One copy of the assistant per environment (staging, prod).
#   terraform init -backend-config=envs/staging.backend.hcl
#   terraform apply -var-file=envs/staging.tfvars

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.80" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
  }
  backend "s3" {}
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "governed-llmops-pipeline"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  name       = "policy-assistant-${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  alarm_actions = compact([
    aws_sns_topic.alerts.arn,
    var.incident_sns_topic_arn,
  ])
}
