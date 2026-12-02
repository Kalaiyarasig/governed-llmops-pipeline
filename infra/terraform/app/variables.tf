variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "prod"], var.environment)
    error_message = "environment must be staging or prod"
  }
}

variable "aws_region" {
  type    = string
  default = "eu-west-1"
}

variable "reserved_concurrency" {
  type        = number
  default     = -1
  description = "Hard cap on parallel requests (protects the Bedrock bill). -1 = no reservation. New AWS accounts have a 10-execution account limit, which blocks any reservation; raise the quota first, then set e.g. 10."
}

variable "api_rate_limit" {
  type    = number
  default = 10
}

variable "api_burst_limit" {
  type    = number
  default = 20
}

variable "create_bedrock_guardrail" {
  type    = bool
  default = true
}

variable "alert_email" {
  type    = string
  default = ""
}

variable "incident_sns_topic_arn" {
  type        = string
  default     = ""
  description = "Optional: also send alarms to an existing incident topic (e.g. the AI Incident Management project)."
}

variable "incident_analyzer_lambda_arn" {
  type        = string
  default     = ""
  description = "Optional: stream this app's error logs to the AI incident analyzer Lambda for automatic RCA."
}

variable "hourly_cost_alarm_usd" {
  type    = number
  default = 1
}

variable "latency_p95_alarm_ms" {
  type    = number
  default = 6000
}

variable "log_retention_days" {
  type    = number
  default = 30
}
