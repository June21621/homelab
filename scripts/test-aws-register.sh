#!/usr/bin/env bash
# scripts/aws-register.sh 테스트. aws·terraform·make·ansible-playbook을 가짜로 바꿔 흐름만 본다. verify-argocd.sh --static이 실행
set -euo pipefail

RUN="$(cd "$(dirname "$0")" && pwd)/aws-register.sh"
T="$(mktemp -d)"
trap 'rm -rf "${T}"' EXIT
fails=0

# 가짜 aws: 등록 목록은 ${T}/online·${T}/all 파일에서, 조회 실패는 ${T}/query-fails가 있으면
cat >"${T}/aws" <<EOF
#!/usr/bin/env bash
echo "aws \$*" >>"${T}/calls"
case "\$*" in
  *describe-instance-information*)
    [[ -e "${T}/query-fails" ]] && { echo "AccessDenied" >&2; exit 254; }
    if [[ "\$*" == *PingStatus* ]]; then cat "${T}/online"; else cat "${T}/all"; fi ;;
esac
EOF
cat >"${T}/terraform" <<EOF
#!/usr/bin/env bash
echo "terraform \$*" >>"${T}/calls"
case "\$*" in *"output -raw"*) printf fake ;; esac
EOF
# 등록에 성공하면 새 기기가 Online으로 보인다
cat >"${T}/ansible-playbook" <<EOF
#!/usr/bin/env bash
echo "ansible \$*" >>"${T}/calls"
echo mi-new >"${T}/online"
EOF
printf '#!/usr/bin/env bash\nexit 0\n' >"${T}/make"
cp "${T}/make" "${T}/sleep"
chmod +x "${T}"/{aws,terraform,ansible-playbook,make,sleep}

setup() { # setup <Online 목록> <전체 목록>
  rm -f "${T}/query-fails"
  : >"${T}/calls"
  printf '%s\n' "$1" >"${T}/online"
  printf '%s\n' "$2" >"${T}/all"
}
run() { PATH="${T}:${PATH}" bash "${RUN}" <<<"${1:-no}"; }
called() { grep -q -- "$1" "${T}/calls"; }

online_changes_nothing() {
  setup mi-now mi-now
  run || return 1
  ! called '^terraform' && ! called '^ansible' && ! called deregister
}

# 등록 직후 중단됐다가 다시 실행한 경우: 남은 옛 등록만 정리한다
online_cleans_leftover_registration() {
  setup mi-now $'mi-old\tmi-now'
  run || return 1
  ! called '^terraform' && called 'deregister.*mi-old' && ! called 'deregister.*mi-now'
}

# 조회 실패를 "등록 없음"으로 읽으면 멀쩡한 기기를 다시 등록하게 된다
query_failure_stops() {
  setup mi-now mi-now
  touch "${T}/query-fails"
  ! run yes || return 1
  ! called '^terraform' && ! called '^ansible'
}

none_registered_registers() {
  setup None None
  run yes || return 1
  called '^terraform.*apply' && called '^ansible' && ! called deregister
}

offline_reregisters_and_cleans_old() {
  setup None mi-old
  run yes || return 1
  called '^terraform.*apply' && called '^ansible' && called 'deregister.*mi-old'
}

answer_no_changes_nothing() {
  setup None mi-old
  ! run no || return 1
  ! called '^terraform.*apply' && ! called '^ansible' && ! called deregister
}

for t in online_changes_nothing online_cleans_leftover_registration query_failure_stops \
  none_registered_registers offline_reregisters_and_cleans_old answer_no_changes_nothing; do
  if (${t}) >/dev/null 2>&1; then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done

((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
