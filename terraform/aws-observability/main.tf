# 밖의 관측: 호스트(미니 PC)를 SSM 하이브리드로 인증하고, 지표가 끊기면 이메일로 알린다.
# 7단계 설계: docs/superpowers/specs/2026-11-19-step7-external-observability-tunnel-design.md §3.2~3.4
#
# 알림 이메일은 public repo에 평문으로 두지 않는다. secrets.sops.yaml(관리자 age 키, .sops.yaml 두 번째 규칙)에
# 사용자가 직접 넣는다: sops terraform/aws-observability/secrets.sops.yaml → alert_email: <주소>
# 주소는 state에도 남는다(S3, SSE·퍼블릭 차단, SSO로만 읽힘 — 설계 §3.1)
data "sops_file" "secrets" {
  source_file = "${path.module}/secrets.sops.yaml"
}

data "aws_caller_identity" "this" {}

locals {
  account_id  = data.aws_caller_identity.this.account_id
  alert_email = data.sops_file.secrets.data["alert_email"]
  # 에이전트가 지표에 붙이는 차원. 관리형 인스턴스 ID(mi-…)는 재등록 때 바뀌므로 쓰지 않는다 (§3.3)
  host_dimension = { host = "homelab" }
}
