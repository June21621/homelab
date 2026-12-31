#!/usr/bin/env bash
# Tunnel 토큰을 Terraform 출력에서 바로 SOPS 암호화 파일로 옮긴다 (관리 PC). 실행: make cloudflared-secret
# 토큰은 화면·평문 파일·명령줄 인자에 남기지 않는다. 같은 토큰이면 아무것도 하지 않는다.
# 다시 실행할 때: Tunnel을 새로 만들었거나 토큰을 바꿨을 때(클러스터만 다시 만들면 같은 파일로 다시 연결된다)
set -euo pipefail

cd "$(dirname "$0")/.."
target=gitops/platform/cloudflared/secrets.sops.yaml # SOPS 규칙(.sops.yaml)은 이 경로로 고른다
out="${CLOUDFLARED_SECRET_OUT:-${target}}"           # 테스트용 저장 위치
profile=homelab-tfstate

aws sts get-caller-identity --profile "${profile}" >/dev/null 2>&1 ||
  aws sso login --profile "${profile}" --use-device-code

terraform -chdir=terraform/cloudflare init -input=false >/dev/null
token="$(terraform -chdir=terraform/cloudflare output -raw tunnel_token)"
if [[ ! "${token}" =~ ^[A-Za-z0-9+/=_-]{50,}$ ]]; then
  echo "Tunnel 토큰을 읽지 못했습니다. make cloudflare-apply를 먼저 실행하세요" >&2
  exit 1
fi

if [[ -f "${out}" ]] && [[ "$(sops -d --extract '["stringData"]["token"]' "${out}" 2>/dev/null)" == "${token}" ]]; then
  echo "이미 같은 토큰: ${out}"
  exit 0
fi

tmp="$(mktemp "${out}.XXXXXX")"
trap 'rm -f "${tmp}"' EXIT
sops --encrypt --filename-override "${target}" --input-type yaml --output-type yaml /dev/stdin >"${tmp}" <<YAML
apiVersion: v1
kind: Secret
metadata:
  name: cloudflared-token
  namespace: cloudflared
type: Opaque
stringData:
  token: "${token}"
YAML
chmod 0644 "${tmp}"
mv "${tmp}" "${out}"
echo "만듦: ${out} (암호화됨, 토큰은 표시하지 않음)"
