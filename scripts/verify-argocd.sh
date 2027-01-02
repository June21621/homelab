#!/usr/bin/env bash
# ArgoCD 확인 (관리 PC에서 실행). 하나라도 실패하면 non-zero.
#   --static : 클러스터 없이 repo 파일만 검사 (커밋 전)
#   (기본)   : 클러스터의 모든 Application이 Synced·Healthy인지
set -euo pipefail

cd "$(dirname "$0")/.."
KUBECONFIG="${KUBECONFIG:-${HOME}/.kube/homelab.yaml}"
export KUBECONFIG

ARGOCD_APP=gitops/root/argocd.yaml
ROOT_APP=gitops/root/root.yaml
ARGOCD_VALUES=gitops/platform/argocd/values.yaml
BOOTSTRAP_TF=terraform/argocd-bootstrap/main.tf
MONITORING_APP=gitops/root/monitoring.yaml
MONITORING_VALUES=gitops/platform/monitoring/values.yaml
MONITORING_RULES=gitops/platform/monitoring/rules
WORKFLOWS_APP=gitops/root/argo-workflows.yaml
WORKFLOWS_VALUES=gitops/platform/argo-workflows/values.yaml

fails=0
check() {  # check <설명> <명령...>  통과하면 한 줄, 실패하면 명령 출력의 마지막 40줄을 들여 써서 보여 준다
  local desc="$1" out; shift
  if out="$("$@" 2>&1)"; then
    echo "PASS  ${desc}"
  else
    echo "FAIL  ${desc}"
    tail -n 40 <<<"${out}" | sed 's/^/      /'
    fails=$((fails + 1))
  fi
}

# Application의 Helm 소스(chart: argo-cd)에 적힌 차트 버전
chart_version() {
  awk '/chart: argo-cd/ { f = 1 } f && /targetRevision:/ { print $2; exit }' "${ARGOCD_APP}"
}

# 첫 설치(Terraform)와 자기 관리(ArgoCD)가 같은 파일을 읽어야 버전·values가 어긋나지 않는다
tf_reads_single_source() {
  grep -q 'yamldecode(file(".*gitops/root/argocd.yaml"))' "${BOOTSTRAP_TF}" &&
    grep -q 'file(".*gitops/platform/argocd/values.yaml")' "${BOOTSTRAP_TF}" &&
    grep -q 'yamldecode(file(".*gitops/root/root.yaml"))' "${BOOTSTRAP_TF}"
}

root_app_ok() {
  uv run --quiet --script scripts/check_rendered.py root <"${ROOT_APP}"
}

render_argocd() {
  local version
  version="$(chart_version)"
  [[ -n "${version}" ]] || return 1
  helm template argocd argo-cd --repo https://argoproj.github.io/argo-helm \
    --version "${version}" --namespace argocd --kube-version 1.36.5 -f "${ARGOCD_VALUES}"
}

# gitops/root/의 모든 Application (파일마다 --- 를 붙여 여러 문서로 이어 붙인다)
root_apps_ok() {
  local f
  for f in gitops/root/*.yaml; do
    echo '---'
    cat "${f}"
  done | uv run --quiet --script scripts/check_rendered.py apps
}

# 직접 만든 앱의 overlay를 렌더링해 검사. 사용: app_overlay_ok <앱> <overlay> <검사 이름>
app_overlay_ok() {
  local out
  out="$(kubectl kustomize "gitops/apps/$1/overlays/$2")" || return 1
  uv run --quiet --script scripts/check_rendered.py "$3" <<<"${out}"
}

argocd_render_ok() {
  local out
  out="$(render_argocd)" || return 1
  uv run --quiet --script scripts/check_rendered.py argocd <<<"${out}"
}

# 플랫폼 앱 폴더를 비밀값 빼고 통째로 렌더링해 검사 (CI에는 age 키가 없다). 사용: platform_dir_ok <폴더 이름> <검사 이름>
# generators가 정해진 두 줄뿐인지는 check_gitops_tree.py가 확인하므로 그 두 줄만 지운다
platform_dir_ok() {
  local out dir rc=0
  dir="$(mktemp -d)"
  cp -r "gitops/platform/$1" "${dir}/app"
  grep -vxF -e 'generators:' -e '  - ./ksops-generator.yaml' "gitops/platform/$1/kustomization.yaml" >"${dir}/app/kustomization.yaml"
  out="$(kubectl kustomize "${dir}/app")" && uv run --quiet --script scripts/check_rendered.py "$2" <<<"${out}" || rc=1
  rm -rf "${dir}"
  return "${rc}"
}

# 토큰 파일 없이 병합하면 앱이 동기화되지 않는다. 이름·키가 Deployment의 secretKeyRef와 같은지도 본다(암호화 여부는 pre-commit)
cloudflared_secret_ok() {
  local f=gitops/platform/cloudflared/secrets.sops.yaml
  [[ -f "${f}" ]] || { echo "${f} 없음: make cloudflared-secret"; return 1; }
  grep -qE '^ +name: cloudflared-token$' "${f}" && grep -qE '^ +token: ENC\[' "${f}"
}

# monitoring Application의 Helm 소스(chart: kube-prometheus-stack)에 적힌 차트 버전
monitoring_chart_version() {
  awk '/chart: kube-prometheus-stack/ { f = 1 } f && /targetRevision:/ { print $2; exit }' "${MONITORING_APP}"
}

render_monitoring() {
  local version
  version="$(monitoring_chart_version)"
  [[ -n "${version}" ]] || return 1
  helm template monitoring kube-prometheus-stack --repo https://prometheus-community.github.io/helm-charts \
    --version "${version}" --namespace monitoring --kube-version 1.36.5 -f "${MONITORING_VALUES}"
}

monitoring_render_ok() {
  local out
  out="$(render_monitoring)" || return 1
  uv run --quiet --script scripts/check_rendered.py monitoring <<<"${out}"
}

# 렌더링된 Alertmanager 설정을 amtool로 검사 (receiver·route 문법, *_file 키 이름 오타 등)
monitoring_am_config_ok() {
  local out dir rc=0
  out="$(render_monitoring)" || return 1
  dir="$(mktemp -d)"
  uv run --quiet --script scripts/am_config_for_check.py "${dir}" <<<"${out}" &&
    amtool check-config "${dir}/alertmanager.yaml" || rc=1
  rm -rf "${dir}"
  return "${rc}"
}

# Discord 알림 문구: 실제 받았던 알림으로 제목·본문 기대값 비교
monitoring_am_templates_ok() {
  local out dir rc=0
  out="$(render_monitoring)" || return 1
  dir="$(mktemp -d)"
  uv run --quiet --script scripts/am_config_for_check.py "${dir}" <<<"${out}" &&
    bash scripts/test-am-templates.sh "${dir}/templates" || rc=1
  rm -rf "${dir}"
  return "${rc}"
}

# rules/*.yaml과 kustomization.yaml의 resources 목록이 같아야 한다.
# check-prom-rules.sh는 폴더를 통째로 읽으므로, 목록에서 빠진 규칙도 테스트는 통과하고 배포만 안 된다
monitoring_rules_listed() {
  local kust="${MONITORING_RULES}/../kustomization.yaml" in_dir in_kust f
  in_dir="$(for f in "${MONITORING_RULES}"/*.yaml; do echo "./rules/$(basename "${f}")"; done | sort)"
  in_kust="$(grep -oE '\./rules/[^[:space:]]+\.yaml' "${kust}" | sort)"
  if [[ "${in_dir}" != "${in_kust}" ]]; then
    echo "rules/ 폴더와 kustomization.yaml resources가 다름 (<폴더, >kustomization):"
    diff <(echo "${in_dir}") <(echo "${in_kust}") || true
    return 1
  fi
}

monitoring_checks() {
  # 6-2 전에는 monitoring 앱이 없다. CI에는 age 키·ksops가 없어 Kustomize(KSOPS)는 렌더링하지 않는다(설계 §3.8)
  if [[ ! -f "${MONITORING_APP}" ]]; then
    echo "SKIP  monitoring 차트 렌더링 (${MONITORING_APP} 없음)"
    return
  fi
  check "monitoring 차트 렌더링: 제한·끈 수집·끈 규칙·URL은 파일로·Watchdog 1분" monitoring_render_ok
  check "monitoring Alertmanager 설정: amtool check-config" monitoring_am_config_ok
  check "Discord 알림 문구: 실제 알림 5종의 제목·본문" monitoring_am_templates_ok
}

# argo-workflows Application의 Helm 소스를 그대로 렌더링해 검사
workflows_render_ok() {
  local version out
  version="$(awk '/chart: argo-workflows/ { f = 1 } f && /targetRevision:/ { print $2; exit }' "${WORKFLOWS_APP}")"
  [[ -n "${version}" ]] || return 1
  out="$(helm template argo-workflows argo-workflows --repo https://argoproj.github.io/argo-helm \
    --version "${version}" --namespace data-workflows --kube-version 1.36.5 -f "${WORKFLOWS_VALUES}")" || return 1
  uv run --quiet --script scripts/check_rendered.py argo-workflows <<<"${out}"
}

workflows_checks() {
  if [[ ! -f "${WORKFLOWS_APP}" ]]; then
    echo "SKIP  Argo Workflows (${WORKFLOWS_APP} 없음)"
    return
  fi
  check "Argo Workflows 차트: 권한은 네임스페이스 안, 비공개, 토큰 로그인, Git의 템플릿만 실행" workflows_render_ok
  check "Argo Workflows 차트 밖: 계정 권한, 접속 제한, 작업 정의(재시도 금지·잠금·제한)" platform_dir_ok argo-workflows argo-workflows-extras
}

static_checks() {
  check "검사기 check_rendered.py 테스트" uv run --quiet --script scripts/test_check_rendered.py
  check "검사기 check-prom-rules.sh 테스트" bash scripts/test-check-prom-rules.sh
  check "직접 만든 알림 규칙: 문법·severity 라벨·단위 테스트" bash scripts/check-prom-rules.sh "${MONITORING_RULES}"
  check "직접 만든 알림 규칙이 모두 kustomization.yaml에 있음(배포됨)" monitoring_rules_listed
  monitoring_checks
  check "Terraform이 차트 버전·values·루트 앱을 gitops/에서 읽음" tf_reads_single_source
  check "argo-cd 차트 렌더링: 끈 컴포넌트 없음, 모든 컨테이너 limits" argocd_render_ok
  check "루트 앱: gitops/root를 main에서 자동 동기화(prune·selfHeal)" root_app_ok
  check "gitops/ 구조 검사기 check_gitops_tree.py 테스트" uv run --quiet --script scripts/test_gitops_tree.py
  check "gitops/ 구조: 검사에 안 보이는 파일·인터넷 리소스·Secret 아닌 암호화 파일 없음" uv run --quiet --script scripts/check_gitops_tree.py
  check "gitops/root: 검사하는 폴더·차트만 가리키는 Application만, finalizer 규칙" root_apps_ok
  # 앱을 추가하면 저절로 검사된다. prod·lab 말고 다른 overlay는 위의 구조 검사가 막는다
  local overlay app
  for overlay in gitops/apps/*/overlays/*/; do
    app="$(cut -d/ -f3 <<<"${overlay}")"
    overlay="$(basename "${overlay}")"
    check "${app} ${overlay}: 허용한 종류·자기 네임스페이스만, 제한·보안 설정, 접속 제한, 공개 주소·chaos 규칙" \
      app_overlay_ok "${app}" "${overlay}" "app-${overlay}"
  done
  check "monitoring 차트 밖 리소스: 수집 설정과 알림 규칙만" platform_dir_ok monitoring monitoring-extras
  check "cloudflared: 제한·보안 설정·버전+digest, 공개 리소스 없음, 정해진 네 길만 통신" platform_dir_ok cloudflared cloudflared
  workflows_checks
  check "cloudflared 토큰 파일: 있음·암호화됨·이름이 맞음" cloudflared_secret_ok
  check "cloudflared-secret.sh: 토큰을 화면에 안 찍고, 같으면 그대로, 못 읽으면 기존 유지" bash scripts/test-cloudflared-secret.sh
  check "workflows-ui.sh: 토큰을 화면에 안 찍고 1시간만, 발급 실패면 멈춤" bash scripts/test-workflows-ui.sh
  check "bump-tag.sh: newTag·digest 두 줄만 바꾸고 잘못된 입력은 거부" bash scripts/test-bump-tag.sh
  check "tf-run.sh: 모듈 폴더에서 실행, 추가 인자 전달, 잘못된 입력은 거부" bash scripts/test-tf-run.sh
  check "AWS 권한 세트·경계: 명령 통로 없음, 역할은 경계 필수, PassRole은 SSM만" uv run --quiet --script scripts/test_aws_policy.py
  check "CloudWatch Agent 설정: 지표 7개, 차원 host=homelab, cwagent로 실행, 로그 없음" uv run --quiet --script scripts/test_cwagent_config.py
  check "SSM 자격 증명 복사: 세 키만, 0640, 불완전하면 기존 유지" bash scripts/test-cwagent-creds.sh
  check "aws-register.sh: Online이면 그대로, 조회 실패면 멈춤, 옛 등록 정리" bash scripts/test-aws-register.sh
  check "Terraform 출력에서 SSM 활성화 코드 가리기" bash scripts/test-mask-secrets.sh
  check "미니 PC 주소: 한 곳에만 적고, 다르면 k3s 전에 멈춤" uv run --quiet --script scripts/test_host_address.py
  check "verify-k3s.sh 테스트" bash scripts/test-verify-k3s.sh
  check "호스트 AWS 자격 증명: k3s 설정에 키 없음, SSM 등록이 k3s보다 먼저, 백업·복원은 SSM 파일, 새 OS·재실행에서도 적용" uv run --quiet --script scripts/test_host_aws_creds.py
}

APPS=""
all_synced_healthy() {
  awk '$2 != "Synced" || $3 != "Healthy" { bad = 1 } END { exit bad }' <<<"${APPS}"
}

live_checks() {
  APPS="$(kubectl get applications.argoproj.io -n argocd --no-headers \
    -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status)" || {
    echo "FAIL  Application 목록 조회"
    fails=$((fails + 1))
    return
  }
  echo "${APPS}"
  check "Application이 하나 이상" test -n "${APPS}"
  check "모든 Application이 Synced·Healthy" all_synced_healthy
}

if [[ "${1:-}" == "--static" ]]; then
  static_checks
else
  live_checks
fi

if ((fails > 0)); then
  echo "실패 ${fails}건"
  exit 1
fi
echo "모두 통과"
