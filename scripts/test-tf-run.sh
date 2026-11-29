#!/usr/bin/env bash
# scripts/tf-run.sh 테스트. terraform·aws를 가짜 명령으로 바꿔 인자 처리만 본다. verify-argocd.sh --static이 실행
set -euo pipefail

RUN="$(cd "$(dirname "$0")" && pwd)/tf-run.sh"
STUB="$(mktemp -d)"
trap 'rm -rf "${STUB}"' EXIT
LOG="${STUB}/calls.log"
fails=0

# 가짜 terraform: 실행된 폴더와 인자를 기록한다. 가짜 aws: 로그인돼 있다고 답한다
cat >"${STUB}/terraform" <<EOF
#!/usr/bin/env bash
echo "\$(basename "\${PWD}") \$*" >>"${LOG}"
EOF
printf '#!/usr/bin/env bash\nexit 0\n' >"${STUB}/aws"
chmod +x "${STUB}/terraform" "${STUB}/aws"
# 모듈 폴더도 가짜로 (아직 없는 모듈이 있어도 테스트가 돌게)
mkdir -p "${STUB}/tf/"{github,aws-observability,cloudflare,tailscale}

run() {  # 토큰은 환경 변수로 미리 줘서 입력을 묻지 않게 한다
  : >"${LOG}"
  PATH="${STUB}:${PATH}" TF_ROOT="${STUB}/tf" GITHUB_TOKEN=x CLOUDFLARE_API_TOKEN=x \
    TAILSCALE_OAUTH_CLIENT_ID=x TAILSCALE_OAUTH_CLIENT_SECRET=x \
    bash "${RUN}" "$@" </dev/null >/dev/null 2>&1
}

expect_exit() {  # expect_exit <종료 코드> <인자...>
  local want="$1" rc=0; shift
  run "$@" || rc=$?
  [[ "${rc}" -eq "${want}" ]]
}

rejects_unknown_module() { expect_exit 2 nowhere plan; }
rejects_unknown_command() { expect_exit 2 tailscale destroy; }
rejects_missing_arguments() { expect_exit 2; }

runs_in_module_folder() {
  run tailscale plan && grep -qx 'tailscale plan' "${LOG}"
}

passes_extra_arguments() {
  run aws-observability apply -replace=aws_ssm_activation.homelab &&
    grep -qx 'aws-observability apply -replace=aws_ssm_activation.homelab' "${LOG}"
}

github_still_works() {
  run github apply && grep -qx 'github apply' "${LOG}"
}

for t in rejects_unknown_module rejects_unknown_command rejects_missing_arguments \
  runs_in_module_folder passes_extra_arguments github_still_works; do
  if (${t}); then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done

((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
