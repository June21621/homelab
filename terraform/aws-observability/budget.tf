# CloudWatch 비용만 보는 월 $5 예산 (설계 §3.4, ADR 0010). 계정 전체 $10 예산은 콘솔에서 만든 것이라 여기서 다루지 않는다
resource "aws_budgets_budget" "cloudwatch" {
  name         = "homelab-cloudwatch"
  budget_type  = "COST"
  limit_amount = "5"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "Service"
    values = ["AmazonCloudWatch"]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    notification_type          = "ACTUAL"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [local.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    notification_type          = "FORECASTED"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [local.alert_email]
  }
}
