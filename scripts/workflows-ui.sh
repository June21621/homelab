#!/usr/bin/env bash
# Argo Workflows 관리 화면을 연다 (관리 PC). 실행: make workflows-ui
# 1시간짜리 로그인 토큰을 만들어 Windows 클립보드에만 넣는다. 화면·파일·명령줄 인자에는 남기지 않는다
set -euo pipefail

KUBECONFIG="${KUBECONFIG:-${HOME}/.kube/homelab.yaml}"
export KUBECONFIG

command -v clip.exe >/dev/null 2>&1 || { echo "clip.exe가 없어 토큰을 클립보드에 넣을 수 없습니다" >&2; exit 1; }
token="$(kubectl -n data-workflows create token workflow-operator --duration=1h)"
[[ -n "${token}" ]] || { echo "로그인 토큰을 만들지 못했습니다" >&2; exit 1; }
printf 'Bearer %s' "${token}" | clip.exe
unset token

# argocd-ui와 같은 이유로 WSL 가상 NIC 주소에도 연다(LAN에서는 안 보임)
ip="$(hostname -I | awk '{print $1}')"
cat <<MSG
Windows 브라우저: http://${ip}:2746   (WSL 안: http://localhost:2746)
로그인: 가운데 client authentication 칸에 붙여 넣기(Ctrl+V) → Login. 토큰은 클립보드에 있고 1시간 뒤 만료됩니다
주의: Windows 클립보드 기록(Win+V)에도 남습니다. 로그인한 뒤 기록에서 지우세요
종료: Ctrl+C
MSG
kubectl -n data-workflows port-forward --address "127.0.0.1,${ip}" svc/argo-workflows-server 2746:2746
