#!/usr/bin/env bash
# scripts/cloudflared-secret.sh 테스트. terraform·aws·sops를 가짜 명령으로 바꿔 돈다. verify-argocd.sh --static이 실행
set -euo pipefail

SCRIPT="$(cd "$(dirname "$0")" && pwd)/cloudflared-secret.sh"
T="$(mktemp -d)"
trap 'rm -rf "${T}"' EXIT
OUT="${T}/secrets.sops.yaml"
# 진짜 토큰과 길이·글자 종류만 비슷한 가짜(반복 문자열이라 비밀값 탐지에 안 걸림)
TOKEN="$(printf 'fake%.0s' {1..20})"
fails=0

mkdir "${T}/bin"
printf '#!/usr/bin/env bash\nexit 0\n' >"${T}/bin/aws"
# terraform output -raw tunnel_token → 토큰, 그 밖(init)은 조용히 성공
cat >"${T}/bin/terraform" <<'STUB'
#!/usr/bin/env bash
if [[ "$*" == *"output -raw tunnel_token"* ]]; then printf '%s' "${FAKE_TOKEN}"; fi
STUB
# sops: 암호화는 base64로 흉내, 복호화는 --extract 요청에 저장된 토큰을 돌려준다
cat >"${T}/bin/sops" <<'STUB'
#!/usr/bin/env bash
if [[ "$*" == *--encrypt* ]]; then echo "ENC[$(base64 -w0)]"; else sed -E 's/^ENC\[(.*)\]$/\1/' "${!#}" | base64 -d | sed -n 's/^  token: "\(.*\)"$/\1/p'; fi
STUB
chmod +x "${T}/bin/"*

run() { PATH="${T}/bin:${PATH}" FAKE_TOKEN="${1}" CLOUDFLARED_SECRET_OUT="${OUT}" bash "${SCRIPT}" >"${T}/log" 2>&1; }

writes_encrypted_file() { rm -f "${OUT}"; run "${TOKEN}" && grep -q '^ENC\[' "${OUT}" && ! grep -q "${TOKEN}" "${OUT}"; }
never_prints_token() { rm -f "${OUT}"; run "${TOKEN}" && ! grep -q "${TOKEN}" "${T}/log"; }
same_token_keeps_file() { rm -f "${OUT}"; run "${TOKEN}"; echo '# 그대로' >>"${OUT}"; run "${TOKEN}" && grep -q '그대로' "${OUT}"; }
new_token_replaces_file() { rm -f "${OUT}"; run "${TOKEN}"; cp "${OUT}" "${T}/old"; run "${TOKEN}AAAA" && ! cmp -s "${OUT}" "${T}/old"; }
bad_token_keeps_old_file() { rm -f "${OUT}"; run "${TOKEN}"; cp "${OUT}" "${T}/old"; ! run "" && cmp -s "${OUT}" "${T}/old"; }
no_temp_left() { rm -f "${OUT}"; run "${TOKEN}" && ! compgen -G "${OUT}.*" >/dev/null; }

for t in writes_encrypted_file never_prints_token same_token_keeps_file new_token_replaces_file bad_token_keeps_old_file no_temp_left; do
  if (set +e; ${t}) >/dev/null 2>&1; then echo "PASS  ${t}"; else echo "FAIL  ${t}"; fails=$((fails + 1)); fi
done
((fails == 0)) || { echo "실패 ${fails}건"; exit 1; }
