#!/usr/bin/env bash
# scripts/workflows-ui.sh 테스트. kubectl·clip.exe·hostname을 가짜 명령으로 바꿔 돈다. verify-argocd.sh --static이 실행
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")" && pwd)/workflows-ui.sh"
T="$(mktemp -d)"
trap 'rm -rf "${T}"' EXIT
TOKEN="$(printf 'fake%.0s' {1..20})" # 반복 문자열이라 비밀값 탐지에 안 걸림
fails=0

mkdir "${T}/bin"
printf '#!/usr/bin/env bash\necho "172.20.0.2 "\n' >"${T}/bin/hostname"
# shellcheck disable=SC2016 # 가짜 명령 안에서 펼쳐져야 한다
printf '#!/usr/bin/env bash\ncat >"${CLIP}"\n' >"${T}/bin/clip.exe"
cat >"${T}/bin/kubectl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >>"${CALLS}"
if [[ "$*" == *"create token"* ]]; then
  [[ -n "${FAKE_TOKEN}" ]] || exit "${TOKEN_RC}"
  echo "${FAKE_TOKEN}"
fi
STUB
chmod +x "${T}/bin/"*

run() { # run <토큰> [토큰이 비었을 때 kubectl 종료 코드]
  : >"${T}/calls"
  printf '원래 내용' >"${T}/clip"
  PATH="${T}/bin:${PATH}" CLIP="${T}/clip" CALLS="${T}/calls" FAKE_TOKEN="$1" TOKEN_RC="${2:-1}" bash "${SCRIPT}" >"${T}/log" 2>&1
}
stopped() { ! grep -q port-forward "${T}/calls" && [[ "$(cat "${T}/clip")" == '원래 내용' ]]; }

copies_bearer_token() { run "${TOKEN}" && printf 'Bearer %s' "${TOKEN}" | cmp -s - "${T}/clip"; }
never_prints_token() { run "${TOKEN}" && ! grep -q "${TOKEN}" "${T}/log"; }
token_lasts_one_hour() { run "${TOKEN}" && grep -q 'create token workflow-operator --duration=1h' "${T}/calls"; }
opens_tunnel() { run "${TOKEN}" && grep -q 'port-forward --address 127.0.0.1,172.20.0.2 svc/argo-workflows-server 2746:2746' "${T}/calls"; }
token_failure_stops() { ! run "" 1 && stopped; }
empty_token_stops() { ! run "" 0 && stopped; }

for t in copies_bearer_token never_prints_token token_lasts_one_hour opens_tunnel token_failure_stops empty_token_stops; do
  if (set +e; ${t}) >/dev/null 2>&1; then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done
((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
