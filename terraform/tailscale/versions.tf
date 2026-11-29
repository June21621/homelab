terraform {
  required_version = "~> 1.16.0"

  required_providers {
    tailscale = {
      source  = "tailscale/tailscale"
      version = "= 0.29.3" # 2026-10-28. 0.30.0(2026-11-13)은 2주가 안 됨
    }
  }
}

# OAuth 클라이언트(정책 파일 쓰기만)는 TAILSCALE_OAUTH_CLIENT_ID·SECRET 환경 변수로
# (scripts/tf-run.sh가 입력받는다). 파일에 두지 않는다. "-" = 이 클라이언트의 기본 tailnet
provider "tailscale" {
  tailnet = "-"
}
