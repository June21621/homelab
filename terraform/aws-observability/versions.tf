terraform {
  required_version = "~> 1.16.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.72.0" # 2026-11-04
    }
    sops = {
      source  = "carlpett/sops"
      version = "= 1.4.1" # 2026-03-19. 알림 이메일을 SOPS 파일에서 읽는다
    }
    time = {
      source  = "hashicorp/time"
      version = "= 0.14.2" # 2026-09-11. 활성화 만료 시각을 만들 때 한 번만 정한다
    }
  }
}

# 리소스는 SSO 프로필 homelab-terraform(권한 세트, 1시간)으로 만든다. state는 backend.tf의 homelab-tfstate.
# 로그인은 scripts/tf-run.sh가 처리한다. 권한 세트 정책: docs/aws/homelab-terraform-policy.json
provider "aws" {
  region  = "ap-northeast-2"
  profile = "homelab-terraform"

  default_tags {
    tags = { project = "homelab" }
  }
}
