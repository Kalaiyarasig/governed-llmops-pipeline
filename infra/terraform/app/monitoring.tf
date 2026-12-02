resource "aws_sns_topic" "alerts" {
  name              = "${local.name}-alerts"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# The canary deploy watches the errors alarm; the others page a human.

resource "aws_cloudwatch_metric_alarm" "errors" {
  alarm_name          = "${local.name}-errors"
  alarm_description   = "Lambda errors on the live alias"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = local.name, Resource = "${local.name}:live" }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 2
  threshold           = 3
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "llm_errors" {
  alarm_name          = "${local.name}-llm-errors"
  alarm_description   = "Bedrock calls failing (throttling, access denied, model errors)"
  namespace           = "LLMOps/PolicyAssistant"
  metric_name         = "Errors"
  dimensions          = { Environment = var.environment }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 3
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "latency_p95" {
  alarm_name          = "${local.name}-latency-p95"
  namespace           = "LLMOps/PolicyAssistant"
  metric_name         = "LatencyMs"
  dimensions          = { Environment = var.environment }
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = var.latency_p95_alarm_ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "guardrail_spike" {
  alarm_name          = "${local.name}-guardrail-spike"
  alarm_description   = "Many blocked requests: possible prompt-injection or abuse attempt"
  namespace           = "LLMOps/PolicyAssistant"
  metric_name         = "GuardrailBlocked"
  dimensions          = { Environment = var.environment }
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 20
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "cost" {
  alarm_name          = "${local.name}-hourly-cost"
  alarm_description   = "Bedrock token spend per hour above budget"
  namespace           = "LLMOps/PolicyAssistant"
  metric_name         = "CostUSD"
  dimensions          = { Environment = var.environment }
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = var.hourly_cost_alarm_usd
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [
      for i, w in [
        { title = "Latency p95 (ms)", metrics = [["LLMOps/PolicyAssistant", "LatencyMs", "Environment", var.environment, { stat = "p95" }]] },
        { title = "Cost (USD / hour)", metrics = [["LLMOps/PolicyAssistant", "CostUSD", "Environment", var.environment, { stat = "Sum", period = 3600 }]] },
        { title = "Tokens", metrics = [
          ["LLMOps/PolicyAssistant", "InputTokens", "Environment", var.environment, { stat = "Sum" }],
          ["LLMOps/PolicyAssistant", "OutputTokens", "Environment", var.environment, { stat = "Sum" }],
        ] },
        { title = "Refused / blocked / PII redacted", metrics = [
          ["LLMOps/PolicyAssistant", "Refused", "Environment", var.environment, { stat = "Sum" }],
          ["LLMOps/PolicyAssistant", "GuardrailBlocked", "Environment", var.environment, { stat = "Sum" }],
          ["LLMOps/PolicyAssistant", "PIIRedacted", "Environment", var.environment, { stat = "Sum" }],
        ] },
        { title = "Lambda errors and throttles (live)", metrics = [
          ["AWS/Lambda", "Errors", "FunctionName", local.name, "Resource", "${local.name}:live", { stat = "Sum" }],
          ["AWS/Lambda", "Throttles", "FunctionName", local.name, "Resource", "${local.name}:live", { stat = "Sum" }],
        ] },
      ] : {
        type   = "metric"
        x      = (i % 2) * 12
        y      = floor(i / 2) * 6
        width  = 12
        height = 6
        properties = {
          title   = w.title
          metrics = w.metrics
          region  = var.aws_region
          view    = "timeSeries"
          period  = 300
        }
      }
    ]
  })
}

# ---------- Link to the AI Incident Management project ----------
# Error log lines from this app go to the incident analyzer Lambda, which
# runs AI root-cause analysis and sends the incident alert.

resource "aws_lambda_permission" "incident_analyzer_logs" {
  count         = var.incident_analyzer_lambda_arn == "" ? 0 : 1
  statement_id  = "AllowLogsFrom-${local.name}"
  action        = "lambda:InvokeFunction"
  function_name = var.incident_analyzer_lambda_arn
  principal     = "logs.amazonaws.com"
  source_arn    = "${aws_cloudwatch_log_group.fn.arn}:*"
}

resource "aws_cloudwatch_log_subscription_filter" "incident_analyzer" {
  count           = var.incident_analyzer_lambda_arn == "" ? 0 : 1
  name            = "to-incident-analyzer"
  log_group_name  = aws_cloudwatch_log_group.fn.name
  filter_pattern  = "?ERROR ?Exception ?\"llm_error\" ?\"Task timed out\""
  destination_arn = var.incident_analyzer_lambda_arn
  depends_on      = [aws_lambda_permission.incident_analyzer_logs]
}
