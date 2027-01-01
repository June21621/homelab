# 하트비트: 호스트 지표가 끊기면(전원 꺼짐·커널 멈춤·네트워크 단절) 이메일. CloudWatch 알람은 이것 하나뿐이다.
# CPU·메모리·디스크 알림은 Prometheus 기본 규칙(Discord)이 맡는다 — 같은 장애에 두 번 울리지 않게 (설계 §3.3)
resource "aws_sns_topic" "alerts" {
  name = "homelab-alerts"
}

# apply 직후 확인 메일의 링크를 사용자가 눌러야 구독이 확정된다
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = local.alert_email
}

resource "aws_cloudwatch_metric_alarm" "heartbeat" {
  alarm_name        = "homelab-heartbeat"
  alarm_description = "미니 PC 호스트 지표가 3분째 안 옴 (전원·커널·네트워크, 또는 SSM·CloudWatch Agent 정지). 클러스터만 죽은 경우는 healthchecks.io가 알린다"

  namespace   = "CWAgent"
  metric_name = "mem_used_percent"
  dimensions  = local.host_dimension
  statistic   = "SampleCount"
  period      = 60

  evaluation_periods  = 3
  datapoints_to_alarm = 3
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  # 지표가 아예 없으면 장애로 본다 (하트비트의 핵심)
  treat_missing_data = "breaching"

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]
}
