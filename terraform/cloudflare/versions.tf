terraform {
  required_version = "~> 1.16.0"

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "= 5.30.0" # 2026-12-05
    }
  }
}

# API 토큰(june21621.dev 영역만, 필요한 권한만)은 CLOUDFLARE_API_TOKEN 환경 변수로
# (scripts/tf-run.sh가 화면에 안 보이게 입력받는다). 파일에 두지 않는다
provider "cloudflare" {}
