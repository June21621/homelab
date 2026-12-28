# 둘 다 비밀값이 아니라 기본값으로 커밋한다: 도메인은 공개 정보, 계정 ID는 식별자일 뿐이고 권한은 API 토큰이 정한다.
# *.tfvars는 비밀값이 섞이기 쉬워 .gitignore가 막는다(그 안전장치는 그대로 둔다). 테스트는 example.com으로 덮어쓴다
variable "zone_name" {
  description = "공개 도메인 (Cloudflare Registrar에서 산 영역)"
  type        = string
  default     = "june21621.dev"
}

variable "account_id" {
  description = "Cloudflare 계정 ID"
  type        = string
  default     = "f32ca21596d354d6ae3d266b2422ea3e"
}
