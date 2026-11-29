#!/usr/bin/env bash
# scripts/mask-secrets.sh 테스트 (Terraform 출력에서 SSM 활성화 코드를 가리는 필터). verify-argocd.sh --static이 실행
set -euo pipefail

MASK="$(cd "$(dirname "$0")" && pwd)/mask-secrets.sh"
fails=0

masked() { printf '%s\n' "$1" | bash "${MASK}"; }

# -replace plan에서 AWS provider가 옛 코드를 평문으로 보여 준다 (2026-11-29 실제 출력 모양)
hides_replaced_code() {
  [[ "$(masked '      ~ activation_code    = "dyD8uleiTVJwk1lj08EU" -> (known after apply)')" == \
    '      ~ activation_code    = "(숨김)" -> (known after apply)' ]]
}

hides_plain_code() {
  [[ "$(masked '        activation_code    = "AbCdEf123"')" == '        activation_code    = "(숨김)"' ]]
}

keeps_other_lines() {
  local line='      ~ activation_id   = "ff585738-987a-4868-944c-e4ee6390a0f1" -> (known after apply)'
  [[ "$(masked "${line}")" == "${line}" ]]
}

keeps_sensitive_marker() {
  [[ "$(masked '  ~ activation_code = (sensitive value)')" == '  ~ activation_code = (sensitive value)' ]]
}

for t in hides_replaced_code hides_plain_code keeps_other_lines keeps_sensitive_marker; do
  if (${t}) >/dev/null 2>&1; then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done

((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
