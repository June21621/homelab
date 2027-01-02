#!/usr/bin/env bash
# 공개된 파드(cloudflared·portfolio)와 배치 작업 파드(data-workflows)가 갈 수 있는 곳을 실측한다 (관리 PC). 실행: make verify-isolation
# 미니 PC에서 root로 scripts/isolation-probe.sh를 돌린다. 파일을 남기거나 클러스터를 바꾸지 않는다
set -euo pipefail

host="${HOMELAB_SSH:-june@kjt-home-server}"
probe="$(cat "$(dirname "$0")/isolation-probe.sh")"
ssh -t "${host}" "sudo bash -c $(printf '%q' "${probe}")"
