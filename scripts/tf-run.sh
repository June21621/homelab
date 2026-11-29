#!/usr/bin/env bash
# Terraform 루트 모듈 실행 (관리 PC). 사용: tf-run.sh <github|aws-observability|cloudflare|tailscale> <plan|apply> [terraform 인자…]
#   예: tf-run.sh aws-observability apply -replace=aws_ssm_activation.homelab
# 토큰은 화면에 보이지 않게 입력받아 이 프로세스의 환경 변수로만 쓴다 (셸 기록·파일에 남지 않음).
# 이미 환경 변수로 있으면 묻지 않는다.
set -euo pipefail

usage() {
  echo "사용: tf-run.sh <github|aws-observability|cloudflare|tailscale> <plan|apply> [terraform 인자…]" >&2
  exit 2
}

[[ $# -ge 2 ]] || usage
module="$1" cmd="$2"
shift 2
case "${module}" in github | aws-observability | cloudflare | tailscale) ;; *) usage ;; esac
[[ "${cmd}" == "plan" || "${cmd}" == "apply" ]] || usage

# TF_ROOT는 테스트용(가짜 모듈 폴더). 평소에는 repo의 terraform/
cd "${TF_ROOT:-$(dirname "$0")/../terraform}/${module}"

# WSL은 브라우저를 직접 못 열어서 코드 입력 방식으로 로그인한다
sso_login() {
  aws sts get-caller-identity --profile "$1" >/dev/null 2>&1 ||
    aws sso login --profile "$1" --use-device-code
}

ask_secret() {  # ask_secret <환경 변수 이름> <안내 문구>
  if [[ -z "${!1:-}" ]]; then
    read -rsp "$2 (입력이 보이지 않음): " "$1"
    echo
  fi
  export "${1?}"
}

# state는 모든 모듈이 S3(tfstate 버킷)에 둔다
sso_login homelab-tfstate

case "${module}" in
  github) ask_secret GITHUB_TOKEN "GitHub 토큰" ;;
  aws-observability) sso_login homelab-terraform ;;
  cloudflare) ask_secret CLOUDFLARE_API_TOKEN "Cloudflare API 토큰" ;;
  tailscale)
    ask_secret TAILSCALE_OAUTH_CLIENT_ID "Tailscale OAuth 클라이언트 ID"
    ask_secret TAILSCALE_OAUTH_CLIENT_SECRET "Tailscale OAuth 클라이언트 비밀값"
    ;;
esac

terraform init -input=false >/dev/null
terraform "${cmd}" "$@"
