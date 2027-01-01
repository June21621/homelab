# aws-observability 검사 (가짜 provider, 자격 증명 없이). 실행: terraform -chdir=terraform/aws-observability test
# 7단계 설계 §3.2(SSM)·§3.3(하트비트)·§3.4(Budgets)의 값을 고정한다.
# == 비교는 타입까지 같아야 참이라 map·set·list는 tomap·toset·tolist로 맞춘다.
# 가짜 provider는 계산되는 값을 임의 문자열로 채운다. provider가 형식을 검사하는 값(ARN·시각)만 진짜 모양으로
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:ap-northeast-2:123456789012:homelab-alerts" }
  }
}
mock_provider "time" {
  mock_resource "time_offset" {
    defaults = { rfc3339 = "2026-12-01T00:00:00Z" }
  }
}
mock_provider "sops" {}

# 알림 이메일은 사용자가 SOPS 파일에 직접 넣는다. 테스트는 가짜 주소로
override_data {
  target = data.sops_file.secrets
  values = { data = { alert_email = "test@example.invalid" } }
}

run "aws" {
  command = apply

  # 재등록으로 mi-… ID가 바뀌어도 알람이 같은 지표를 보도록 차원은 host 하나 (반목표: 옛 ID를 바라보는 알람)
  assert {
    condition     = aws_cloudwatch_metric_alarm.heartbeat.dimensions == tomap({ host = "homelab" })
    error_message = "alarm_dimensions_host_only: 차원은 {host = homelab} 하나여야 함"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.heartbeat.metric_name == "mem_used_percent"
      && aws_cloudwatch_metric_alarm.heartbeat.namespace == "CWAgent"
    && aws_cloudwatch_metric_alarm.heartbeat.statistic == "SampleCount")
    error_message = "alarm_dimensions_host_only: CWAgent/mem_used_percent의 SampleCount여야 함"
  }

  # 3분 동안 지표가 1개도 안 오면(또는 아예 없으면) 울린다
  assert {
    condition = (aws_cloudwatch_metric_alarm.heartbeat.period == 60
      && aws_cloudwatch_metric_alarm.heartbeat.evaluation_periods == 3
      && aws_cloudwatch_metric_alarm.heartbeat.datapoints_to_alarm == 3
      && aws_cloudwatch_metric_alarm.heartbeat.comparison_operator == "LessThanThreshold"
      && aws_cloudwatch_metric_alarm.heartbeat.threshold == 1
    && aws_cloudwatch_metric_alarm.heartbeat.treat_missing_data == "breaching")
    error_message = "alarm_heartbeat_settings: 60초 × 3/3, < 1, 데이터 없음 = 장애"
  }
  assert {
    condition = (aws_cloudwatch_metric_alarm.heartbeat.alarm_actions == toset([aws_sns_topic.alerts.arn])
    && aws_cloudwatch_metric_alarm.heartbeat.ok_actions == toset([aws_sns_topic.alerts.arn]))
    error_message = "alarm_heartbeat_settings: 발생·해제 둘 다 SNS로"
  }

  # 활성화 코드는 한 번만 쓰이고 24시간 뒤 무효 (state에 평문으로 남는 노출 창을 줄인다)
  assert {
    condition     = aws_ssm_activation.homelab.registration_limit == 1
    error_message = "activation_single_use: registration_limit은 1"
  }
  assert {
    condition = (time_offset.activation_expiry.offset_hours == 24
    && aws_ssm_activation.homelab.expiration_date == time_offset.activation_expiry.rfc3339)
    error_message = "activation_single_use: 만료는 time_offset(24시간)에서"
  }
  assert {
    condition     = aws_ssm_activation.homelab.iam_role == "homelab-ssm-hybrid"
    error_message = "activation_single_use: 역할은 homelab-ssm-hybrid"
  }

  # SSM만 이 역할을 쓰고, 다른 계정이 SSM을 통해 이 역할을 쓰지 못하게(혼동된 대리인 방지)
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role.ssm_hybrid.assume_role_policy).Statement :
      s.Principal == { Service = "ssm.amazonaws.com" }
    && s.Condition.StringEquals["aws:SourceAccount"] == "123456789012"])
    error_message = "role_trust_and_boundary: 신뢰 주체 ssm.amazonaws.com + aws:SourceAccount 조건"
  }
  assert {
    condition     = aws_iam_role.ssm_hybrid.permissions_boundary == "arn:aws:iam::123456789012:policy/homelab-boundary"
    error_message = "role_trust_and_boundary: 권한 경계 homelab-boundary"
  }

  # 명령 전달 통로(Run Command·세션)·Parameter Store·로그 쓰기를 주지 않는다 (설계 §3.2 보안 2)
  assert {
    condition = length([for a in flatten([for s in jsondecode(aws_iam_role_policy.ssm_hybrid.policy).Statement : s.Action]) :
      a if anytrue([for p in ["ec2messages:", "ssmmessages:", "ssm:GetParameter", "ssm:GetDocument", "logs:"] : startswith(a, p)])
    ]) == 0
    error_message = "role_policy_minimal: ec2messages·ssmmessages·GetParameter·GetDocument·logs 권한이 들어 있음"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.ssm_hybrid.policy).Statement :
      try(s.Condition.StringEquals["cloudwatch:namespace"], "") == "CWAgent"
    if contains(flatten([s.Action]), "cloudwatch:PutMetricData")])
    error_message = "role_policy_minimal: PutMetricData는 cloudwatch:namespace = CWAgent 조건"
  }

  # 7-4: etcd 스냅샷 백업도 이 역할의 임시 자격 증명으로 (장기 키 homelab-k3s-backup 대체, 설계 §3.10)
  # 백업 버킷 하나에만, k3s가 쓰는 동작(목록·읽기·쓰기·삭제 — 보존 개수 정리에 삭제 필요)만
  assert {
    condition = anytrue([for s in jsondecode(aws_iam_role_policy.ssm_hybrid.policy).Statement :
      toset(flatten([s.Action])) == toset(["s3:ListBucket", "s3:GetBucketLocation"])
    && s.Resource == "arn:aws:s3:::june21621-homelab-k3s-backup"])
    error_message = "role_policy_backup_bucket: 백업 버킷 목록 권한이 없거나 범위가 다름"
  }
  assert {
    condition = anytrue([for s in jsondecode(aws_iam_role_policy.ssm_hybrid.policy).Statement :
      toset(flatten([s.Action])) == toset(["s3:GetObject", "s3:PutObject", "s3:DeleteObject"])
    && s.Resource == "arn:aws:s3:::june21621-homelab-k3s-backup/*"])
    error_message = "role_policy_backup_bucket: 백업 버킷 객체 권한이 없거나 범위가 다름"
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.ssm_hybrid.policy).Statement :
      !anytrue([for a in flatten([s.Action]) : a == "s3:*" || a == "*"])
      && (!anytrue([for a in flatten([s.Action]) : startswith(a, "s3:")])
    || startswith(s.Resource, "arn:aws:s3:::june21621-homelab-k3s-backup"))])
    error_message = "role_policy_backup_bucket: s3 권한은 백업 버킷에만, 와일드카드 금지 (tfstate 버킷 등 다른 버킷 금지)"
  }

  # CloudWatch 비용만 보는 월 $5 예산 (기존 계정 전체 $10 예산은 콘솔에서 만든 것, 건드리지 않음)
  assert {
    condition = (aws_budgets_budget.cloudwatch.name == "homelab-cloudwatch"
      && aws_budgets_budget.cloudwatch.limit_amount == "5"
      && aws_budgets_budget.cloudwatch.time_unit == "MONTHLY"
    && anytrue([for f in aws_budgets_budget.cloudwatch.cost_filter : f.name == "Service" && tolist(f.values) == tolist(["AmazonCloudWatch"])]))
    error_message = "budget_cloudwatch_only: homelab-cloudwatch, 월 $5, Service = AmazonCloudWatch"
  }
  assert {
    condition = (length(aws_budgets_budget.cloudwatch.notification) == 2
      && anytrue([for n in aws_budgets_budget.cloudwatch.notification : n.notification_type == "ACTUAL" && n.threshold == 80])
    && anytrue([for n in aws_budgets_budget.cloudwatch.notification : n.notification_type == "FORECASTED" && n.threshold == 100]))
    error_message = "budget_cloudwatch_only: 알림은 실제 80%·예측 100%"
  }
}
