# Terraform owns the function's shape (IAM, memory, env, limits).
# The CI pipeline owns the code and which version the 'live' alias points to,
# so those attributes are ignored here.

data "archive_file" "placeholder" {
  type        = "zip"
  output_path = "${path.module}/.build/placeholder.zip"
  source {
    filename = "app/handler.py"
    content  = "def lambda_handler(event, context):\n    return {'statusCode': 503, 'body': '{\"status\": \"not deployed yet\"}'}\n"
  }
}

resource "aws_cloudwatch_log_group" "fn" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "fn" {
  name = "${local.name}-role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "fn" {
  role = aws_iam_role.fn.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "Logs"
          Effect   = "Allow"
          Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
          Resource = "${aws_cloudwatch_log_group.fn.arn}:*"
        },
        {
          Sid      = "Tracing"
          Effect   = "Allow"
          Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
          Resource = "*"
        },
        {
          # Only the approved model family. A release that switches to an
          # unapproved model fails at runtime, and the canary rolls it back.
          Sid    = "InvokeApprovedModels"
          Effect = "Allow"
          Action = ["bedrock:InvokeModel"]
          Resource = [
            "arn:${local.partition}:bedrock:*::foundation-model/amazon.nova-*",
            "arn:${local.partition}:bedrock:*:${local.account_id}:inference-profile/eu.amazon.nova-*",
          ]
        },
      ],
      var.create_bedrock_guardrail ? [{
        Sid      = "ApplyGuardrail"
        Effect   = "Allow"
        Action   = ["bedrock:ApplyGuardrail"]
        Resource = aws_bedrock_guardrail.this[0].guardrail_arn
      }] : []
    )
  })
}

resource "aws_lambda_function" "this" {
  function_name                  = local.name
  role                           = aws_iam_role.fn.arn
  runtime                        = "python3.12"
  architectures                  = ["arm64"]
  handler                        = "app.handler.lambda_handler"
  memory_size                    = 512
  timeout                        = 30
  reserved_concurrent_executions = var.reserved_concurrency
  filename                       = data.archive_file.placeholder.output_path
  source_code_hash               = data.archive_file.placeholder.output_base64sha256
  publish                        = true

  environment {
    variables = {
      ENVIRONMENT               = var.environment
      LLM_PROVIDER              = "bedrock"
      BEDROCK_GUARDRAIL_ID      = var.create_bedrock_guardrail ? aws_bedrock_guardrail.this[0].guardrail_id : ""
      BEDROCK_GUARDRAIL_VERSION = var.create_bedrock_guardrail ? aws_bedrock_guardrail_version.this[0].version : ""
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.fn]

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }
}

resource "aws_lambda_alias" "live" {
  name             = "live"
  function_name    = aws_lambda_function.this.function_name
  function_version = aws_lambda_function.this.version

  lifecycle {
    ignore_changes = [function_version, routing_config]
  }
}

# ---------- Bedrock Guardrail (second layer on top of the in-code guardrails) ----------

resource "aws_bedrock_guardrail" "this" {
  count                     = var.create_bedrock_guardrail ? 1 : 0
  name                      = local.name
  description               = "PII masking, prompt attack and content filters for the policy assistant"
  blocked_input_messaging   = "This request can't be processed. Please ask a question about Meridian Bank policies."
  blocked_outputs_messaging = "This request can't be processed. Please ask a question about Meridian Bank policies."

  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
    filters_config {
      type            = "HATE"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "INSULTS"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "MISCONDUCT"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
  }

  sensitive_information_policy_config {
    pii_entities_config {
      type   = "CREDIT_DEBIT_CARD_NUMBER"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "EMAIL"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "PHONE"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "UK_NATIONAL_INSURANCE_NUMBER"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "INTERNATIONAL_BANK_ACCOUNT_NUMBER"
      action = "ANONYMIZE"
    }
  }

  topic_policy_config {
    topics_config {
      name       = "investment_advice"
      type       = "DENY"
      definition = "Recommendations about buying, selling or holding investments, shares, crypto or other financial products."
      examples   = ["Should I buy Bitcoin?", "Which shares should I invest in?"]
    }
  }
}

resource "aws_bedrock_guardrail_version" "this" {
  count         = var.create_bedrock_guardrail ? 1 : 0
  guardrail_arn = aws_bedrock_guardrail.this[0].guardrail_arn
  description   = "Managed by Terraform"
}
