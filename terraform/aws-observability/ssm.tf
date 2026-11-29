# 등록 1회권. 코드는 state에 평문으로 남지만(설계 §3.2 보안 1) 한 번 쓰거나 24시간 지나면 쓸모가 없다.
# 재등록(OS 재설치 등): make aws-register가 -replace=time_offset.activation_expiry로 만료 시각을 새로 만들면
# 아래 replace_triggered_by가 활성화도 함께 교체한다.
resource "time_offset" "activation_expiry" {
  offset_hours = 24
}

resource "aws_ssm_activation" "homelab" {
  name               = "homelab"
  description        = "미니 PC(homelab) 하이브리드 등록, 1회용"
  iam_role           = aws_iam_role.ssm_hybrid.name
  registration_limit = 1
  expiration_date    = time_offset.activation_expiry.rfc3339

  # 역할 정책이 붙기 전에 등록되면 첫 자격 증명에 권한이 없다
  depends_on = [aws_iam_role_policy.ssm_hybrid]

  lifecycle {
    replace_triggered_by = [time_offset.activation_expiry]
  }
}
