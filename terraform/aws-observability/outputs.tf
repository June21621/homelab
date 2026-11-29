# scripts/aws-register.sh가 terraform output -raw로 읽어 환경 변수로만 Ansible에 넘긴다 (화면·파일에 남기지 않음)
output "activation_id" {
  value = aws_ssm_activation.homelab.id
}

output "activation_code" {
  value     = aws_ssm_activation.homelab.activation_code
  sensitive = true
}

output "role_name" {
  value = aws_iam_role.ssm_hybrid.name
}

output "region" {
  value = "ap-northeast-2"
}
