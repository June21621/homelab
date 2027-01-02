#!/usr/bin/env bash
# 미니 PC에서 root로 실행된다(scripts/verify-isolation.sh). 파드의 네트워크 안으로 들어가(nsenter) 접속을 시도해
# NetworkPolicy가 실제로 막는지 본다. 이미지에 셸이 없어도 되고, 새 파드를 만들지 않는다.
# 막혔다는 판정은 "호스트에서는 되는데 파드에서는 안 됨"일 때만 한다(대상이 꺼져 있어 안 되는 것과 구분)
set -euo pipefail

kube() { k3s kubectl "$@"; }
svc() { kube -n "$1" get svc "$2" -o jsonpath='{.spec.clusterIP}'; }

node="$(kube get node -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"
tailscale="$(tailscale ip -4)"
traefik="$(svc kube-system traefik)"
traefik_pod="$(kube -n kube-system get pod -l app.kubernetes.io/name=traefik -o jsonpath='{.items[0].status.podIP}')"

fails=0
connect() { timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }
from_pod() { nsenter -t "${pid}" -n timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }

result() { # result <PASS|FAIL> <설명>
  echo "$1  ${app}: $2"
  [[ "$1" == PASS ]] || fails=$((fails + 1))
}
blocked() { # blocked <이름> <IP> <포트>
  if ! connect "$2" "$3"; then
    result FAIL "$1 — 호스트에서도 안 돼 판정할 수 없음 ($2:$3)"
  elif from_pod "$2" "$3"; then
    result FAIL "$1 — 접속됨! ($2:$3)"
  else
    result PASS "$1 막힘"
  fi
}
allowed() {
  if from_pod "$2" "$3"; then result PASS "$1 허용"; else result FAIL "$1 — 막힘 ($2:$3)"; fi
}

# 컨테이너 이름:네임스페이스. main은 Argo Workflows 작업 파드라 도는 작업이 있을 때만 있다
for target in cloudflared:cloudflared portfolio:portfolio argo-server:data-workflows main:data-workflows; do
  app="${target%%:*}" ns="${target##*:}"
  id="$(k3s crictl ps -q --state Running --name "^${app}\$" --label "io.kubernetes.pod.namespace=${ns}" | head -1)"
  if [[ -z "${id}" && "${app}" == main ]]; then
    echo "SKIP  작업 파드: 지금 도는 작업이 없음"
    continue
  elif [[ -z "${id}" ]]; then
    result FAIL "실행 중인 컨테이너가 없음"
    continue
  fi
  pid="$(k3s crictl inspect --output go-template --template '{{.info.pid}}' "${id}")"
  if [[ "${ns}" == data-workflows ]]; then
    # 작업 상태를 읽고 쓰려면 필요하다. 할 수 있는 일은 계정 권한(Role)이 막는다
    allowed "k3s API(서비스 주소)" "$(svc default kubernetes)" 443
  else
    blocked "k3s API(서비스 주소)" "$(svc default kubernetes)" 443
    blocked "k3s API(노드 주소)" "${node}" 6443
    blocked "Argo Workflows 화면" "$(svc data-workflows argo-workflows-server)" 2746
  fi
  blocked "kubelet" "${node}" 10250
  blocked "미니 PC SSH(LAN)" "${node}" 22
  blocked "미니 PC SSH(Tailscale)" "${tailscale}" 22
  blocked "ArgoCD" "$(svc argocd argocd-server)" 443
  blocked "Grafana" "$(svc monitoring monitoring-grafana)" 80
  blocked "Traefik 대시보드 포트" "${traefik_pod}" 8080
  if [[ "${app}" == cloudflared ]]; then
    allowed "Traefik" "${traefik}" 80
    allowed "클러스터 DNS" "$(svc kube-system kube-dns)" 53
    allowed "Cloudflare(443)" 1.1.1.1 443
    blocked "portfolio lab 직접 접속" "$(svc portfolio-lab portfolio)" 80
  elif [[ "${ns}" == data-workflows ]]; then
    allowed "클러스터 DNS" "$(svc kube-system kube-dns)" 53
    blocked "Traefik" "${traefik}" 80
    blocked "portfolio 직접 접속" "$(svc portfolio portfolio)" 80
    blocked "인터넷" 1.1.1.1 443
  else
    blocked "Traefik" "${traefik}" 80
    blocked "클러스터 DNS" "$(svc kube-system kube-dns)" 53
    blocked "인터넷" 1.1.1.1 443
  fi
done

if ((fails > 0)); then echo "실패 ${fails}건"; exit 1; fi
echo "모두 통과"
