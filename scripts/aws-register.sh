#!/usr/bin/env bash
# SSM 하이브리드 등록을 명령 하나로 (첫 등록·OS 재설치·등록 해제 뒤 모두). 7단계 설계 §3.2. 실행: make aws-register
#   1. AWS에서 이 호스트(ComputerName homelab)가 Online이면 아무것도 하지 않는다 (멱등)
#   2. 아니면 활성화를 새로 만든다 (terraform apply -replace, 사용자가 yes로 확인)
#   3. 활성화 코드를 환경 변수로만 Ansible에 넘겨 등록한다 (화면·파일·명령줄에 남기지 않음)
#   4. Online이 되면 옛 등록(mi-…)을 해제한다
set -euo pipefail

cd "$(dirname "$0")/.."
export ANSIBLE_CONFIG="${PWD}/ansible/ansible.cfg"
profile=homelab-terraform
region=ap-northeast-2
host_name=homelab
TF=(terraform -chdir=terraform/aws-observability)

aws sts get-caller-identity --profile "${profile}" >/dev/null 2>&1 ||
  aws sso login --profile "${profile}" --use-device-code

# 이 호스트로 등록된 관리형 인스턴스 ID (PingStatus를 주면 그 상태만). 호스트 이름이 FQDN일 수도 있어 앞부분으로 비교
instances() {
  local status_filter=""
  [[ -n "${1:-}" ]] && status_filter=" && PingStatus=='$1'"
  aws ssm describe-instance-information --profile "${profile}" --region "${region}" \
    --filters "Key=ResourceType,Values=ManagedInstance" \
    --query "InstanceInformationList[?starts_with(ComputerName, '${host_name}')${status_filter}].InstanceId" \
    --output text | tr '\t' '\n' | grep -v '^None$' || true
}

online="$(instances Online)"
if [[ -n "${online}" ]]; then
  echo "이미 등록돼 있고 Online: ${online//$'\n'/ } → 할 일 없음"
  exit 0
fi

old="$(instances)"
echo "Online 등록이 없음 (옛 등록: ${old:-없음}). 활성화를 새로 만듭니다"
# AWS provider가 -replace plan에 옛 활성화 코드를 평문으로 보여 주므로, plan·apply 출력을 가리고
# Terraform 대신 이 스크립트가 확인을 묻는다 (apply는 -auto-approve)
replace=(-replace=time_offset.activation_expiry)
bash scripts/tf-run.sh aws-observability plan "${replace[@]}" | bash scripts/mask-secrets.sh
read -rp "위 변경(활성화 교체)을 적용할까요? yes 입력: " answer
[[ "${answer}" == "yes" ]] || { echo "취소함"; exit 1; }
bash scripts/tf-run.sh aws-observability apply -auto-approve "${replace[@]}" | bash scripts/mask-secrets.sh

SSM_ACTIVATION_ID="$("${TF[@]}" output -raw activation_id)"
SSM_ACTIVATION_CODE="$("${TF[@]}" output -raw activation_code)"
export SSM_ACTIVATION_ID SSM_ACTIVATION_CODE

echo "호스트에 등록합니다 (sudo 비밀번호 입력)"
make --no-print-directory deps agent
(cd ansible && ansible-playbook site.yml --tags aws_observability --diff)
unset SSM_ACTIVATION_ID SSM_ACTIVATION_CODE

echo "Online이 되기를 기다립니다 (최대 3분)"
new=""
for _ in $(seq 1 18); do
  new="$(comm -23 <(instances Online | sort) <(sort <<<"${old}"))"
  [[ -n "${new}" ]] && break
  sleep 10
done
[[ -n "${new}" ]] || { echo "3분 안에 Online이 되지 않음: 호스트에서 journalctl -u amazon-ssm-agent 확인" >&2; exit 1; }
echo "새 등록 Online: ${new}"

for id in ${old}; do
  echo "옛 등록 해제: ${id}"
  aws ssm deregister-managed-instance --profile "${profile}" --region "${region}" --instance-id "${id}"
done
echo "완료. 활성화는 소진됐다(registration_limit 1) — make aws-plan에서 registration_count 1 확인"
