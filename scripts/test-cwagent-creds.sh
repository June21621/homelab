#!/usr/bin/env bash
# ansible/roles/aws_observability/files/homelab-cwagent-creds 테스트. 임시 폴더의 가짜 자격 증명 파일로 돈다.
# verify-argocd.sh --static이 실행
set -euo pipefail

COPY="$(cd "$(dirname "$0")/.." && pwd)/ansible/roles/aws_observability/files/homelab-cwagent-creds"
T="$(mktemp -d)"
trap 'rm -rf "${T}"' EXIT
fails=0

# SSM Agent가 쓰는 모양: [default]에 임시 자격 증명 세 줄. 다른 프로필이 섞여 있을 수 있다
write_src() {
  cat >"${T}/src" <<'EOF'
[other]
aws_access_key_id = OTHERKEY
aws_secret_access_key = othersecret

[default]
aws_access_key_id     = ASIAEXAMPLE
aws_secret_access_key = secretEXAMPLE
aws_session_token     = tokenEXAMPLE
region = ap-northeast-2
EOF
}

copy() { bash "${COPY}" "${T}/src" "${T}/dst"; }

writes_only_default_three_keys_under_agent_profile() {
  write_src && copy &&
    [[ "$(cat "${T}/dst")" == "$(printf '%s\n' '[AmazonCloudWatchAgent]' \
      'aws_access_key_id = ASIAEXAMPLE' 'aws_secret_access_key = secretEXAMPLE' 'aws_session_token = tokenEXAMPLE')" ]]
}

other_profiles_not_copied() {
  write_src && copy && ! grep -q OTHERKEY "${T}/dst"
}

not_world_readable() {
  write_src && copy && [[ "$(stat -c '%a' "${T}/dst")" == "640" ]]
}

# SSM Agent가 파일을 쓰는 도중이거나 아직 등록 전이면 빈 결과로 기존 파일을 덮지 않는다
keeps_old_file_when_source_incomplete() {
  write_src && copy &&
    printf '[default]\naws_access_key_id = ASIANEW\n' >"${T}/src" &&
    ! copy && grep -q ASIAEXAMPLE "${T}/dst"
}

fails_when_source_missing() {
  rm -f "${T}/src" "${T}/dst" && ! copy && [[ ! -e "${T}/dst" ]]
}

# 값이 바뀌었을 때만 0이 아닌 "바뀜" 신호(종료 코드 0 + 출력 changed)를 내 에이전트 재시작을 줄인다
reports_change_only_when_different() {
  write_src && rm -f "${T}/dst" && [[ "$(copy)" == "changed" ]] && [[ "$(copy)" == "" ]]
}

for t in writes_only_default_three_keys_under_agent_profile other_profiles_not_copied not_world_readable \
  keeps_old_file_when_source_incomplete fails_when_source_missing reports_change_only_when_different; do
  if (${t}) >/dev/null 2>&1; then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done

((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
