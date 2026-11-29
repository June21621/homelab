#!/usr/bin/env bash
# 3단계: Terraform state·백업용 S3 버킷과 미니 PC 백업용 IAM 사용자를 만든다.
# Terraform이 자기 state 버킷을 만들 수 없으므로(닭과 달걀) 이 부분만 스크립트로 둔다.
#
# 실행 위치: AWS CloudShell (서울 리전, Identity Center AdministratorAccess로 로그인한 콘솔)
#   bash aws-bootstrap.sh check   # 현재 상태만 출력 (아무것도 바꾸지 않음)
#   bash aws-bootstrap.sh apply   # 없는 것은 만들고 설정은 아래 값으로 맞춤 (여러 번 실행해도 안전)
#   bash aws-bootstrap.sh print-boundary  # 권한 경계 정책 JSON만 출력 (AWS 호출 없음, 테스트용)
#
# 하지 않는 것 (콘솔에서 직접, docs/runbook.md 참고):
#   - 액세스 키 생성: 비밀값이 터미널 기록에 남지 않게 콘솔에서 만들어 바로 Bitwarden에 저장
#   - Identity Center 권한 세트 homelab-tfstate: 마지막에 출력하는 정책 JSON을 콘솔에 붙여넣기
set -euo pipefail

REGION="ap-northeast-2"
PREFIX="june21621-homelab"
TFSTATE_BUCKET="${PREFIX}-tfstate"
BACKUP_BUCKET="${PREFIX}-k3s-backup"
BACKUP_USER="homelab-k3s-backup"
BOUNDARY_POLICY="homelab-boundary"

export AWS_REGION="${REGION}" AWS_PAGER=""

log() { printf '\n==> %s\n' "$*"; }

# --- 정책 문서 -------------------------------------------------------------

# HTTPS가 아닌 접근은 전부 거부
bucket_policy() {
  local bucket="$1"
  cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyInsecureTransport",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": ["arn:aws:s3:::${bucket}", "arn:aws:s3:::${bucket}/*"],
      "Condition": {"Bool": {"aws:SecureTransport": "false"}}
    }
  ]
}
JSON
}

# 이전 버전은 N일 뒤 삭제, 덜 올라간 업로드 조각은 7일 뒤 삭제, 남은 삭제 표시 정리
lifecycle() {
  local noncurrent_days="$1"
  cat <<JSON
{
  "Rules": [
    {
      "ID": "expire-noncurrent-versions",
      "Status": "Enabled",
      "Filter": {},
      "NoncurrentVersionExpiration": {"NoncurrentDays": ${noncurrent_days}},
      "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}
    },
    {
      "ID": "remove-expired-delete-markers",
      "Status": "Enabled",
      "Filter": {},
      "Expiration": {"ExpiredObjectDeleteMarker": true}
    }
  ]
}
JSON
}

# 버킷 하나에 대한 읽기·쓰기·삭제만 (k3s etcd 스냅샷과 restic이 오래된 백업을 정리하므로 삭제 필요)
bucket_rw_policy() {
  local bucket="$1"
  cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
      "Resource": "arn:aws:s3:::${bucket}"
    },
    {
      "Sid": "ObjectReadWriteDelete",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${bucket}/*"
    }
  ]
}
JSON
}

# 7단계: 권한 경계. Terraform(권한 세트 homelab-terraform)이 만드는 homelab-* 역할이 가질 수 있는 **최대** 권한이다.
# 권한 세트는 이 경계를 붙여야만 역할을 만들 수 있고, 경계 자체는 고칠 수 없다 → 이 스크립트(사람, CloudShell)로만 바꾼다.
# 들어 있지 않은 것: ec2messages·ssmmessages(Run Command·세션 통로), Parameter Store, IAM 전부.
# 그래서 역할 정책을 AWS 관리형(AmazonSSMManagedInstanceCore)으로 바꿔도 명령 통로는 경계에서 막힌다.
# 백업 버킷 권한은 7-4 실험(장기 키를 SSM 자격 증명으로 대체)을 위해 미리 넣어 둔다. 역할에 실제로 붙는 건 그 실험 PR부터.
boundary_policy() {
  cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SsmAgentStatus",
      "Effect": "Allow",
      "Action": [
        "ssm:UpdateInstanceInformation",
        "ssm:ListAssociations",
        "ssm:ListInstanceAssociations",
        "ssm:DescribeAssociation",
        "ssm:UpdateInstanceAssociationStatus",
        "ssm:PutInventory",
        "ssm:PutComplianceItems"
      ],
      "Resource": "*"
    },
    {
      "Sid": "MetricsAgentNamespaceOnly",
      "Effect": "Allow",
      "Action": "cloudwatch:PutMetricData",
      "Resource": "*",
      "Condition": {"StringEquals": {"cloudwatch:namespace": "CWAgent"}}
    },
    {
      "Sid": "BackupBucketList",
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
      "Resource": "arn:aws:s3:::${BACKUP_BUCKET}"
    },
    {
      "Sid": "BackupBucketObjects",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${BACKUP_BUCKET}/*"
    }
  ]
}
JSON
}

# --- 상태 확인 --------------------------------------------------------------

bucket_exists() { aws s3api head-bucket --bucket "$1" >/dev/null 2>&1; }
user_exists() { aws iam get-user --user-name "$1" >/dev/null 2>&1; }
boundary_arn() { echo "arn:aws:iam::$(aws sts get-caller-identity --query Account --output text):policy/${BOUNDARY_POLICY}"; }

show_bucket() {
  local bucket="$1"
  if ! bucket_exists "${bucket}"; then
    echo "  ${bucket}: 없음 (apply 시 생성)"
    return
  fi
  echo "  ${bucket}: 있음"
  printf '    버전 관리: %s\n' "$(aws s3api get-bucket-versioning --bucket "${bucket}" --query Status --output text)"
  printf '    퍼블릭 차단: %s\n' "$(aws s3api get-public-access-block --bucket "${bucket}" \
    --query 'PublicAccessBlockConfiguration.[BlockPublicAcls,IgnorePublicAcls,BlockPublicPolicy,RestrictPublicBuckets]' \
    --output text 2>/dev/null || echo '설정 없음')"
  printf '    암호화: %s\n' "$(aws s3api get-bucket-encryption --bucket "${bucket}" \
    --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm' \
    --output text 2>/dev/null || echo '설정 없음')"
  printf '    수명 주기 규칙 수: %s\n' "$(aws s3api get-bucket-lifecycle-configuration --bucket "${bucket}" \
    --query 'length(Rules)' --output text 2>/dev/null || echo 0)"
  printf '    버킷 정책: %s\n' "$(aws s3api get-bucket-policy --bucket "${bucket}" >/dev/null 2>&1 && echo 있음 || echo 없음)"
}

check() {
  log "계정: $(aws sts get-caller-identity --query Arn --output text)"
  log "S3 버킷 (${REGION})"
  show_bucket "${TFSTATE_BUCKET}"
  show_bucket "${BACKUP_BUCKET}"
  log "IAM 사용자"
  if user_exists "${BACKUP_USER}"; then
    echo "  ${BACKUP_USER}: 있음"
    printf '    인라인 정책: %s\n' "$(aws iam list-user-policies --user-name "${BACKUP_USER}" --query PolicyNames --output text)"
    printf '    액세스 키 수: %s\n' "$(aws iam list-access-keys --user-name "${BACKUP_USER}" --query 'length(AccessKeyMetadata)' --output text)"
    printf '    콘솔 로그인: %s\n' "$(aws iam get-login-profile --user-name "${BACKUP_USER}" >/dev/null 2>&1 && echo '있음(!)' || echo '없음')"
  else
    echo "  ${BACKUP_USER}: 없음 (apply 시 생성)"
  fi
  log "권한 경계"
  if aws iam get-policy --policy-arn "$(boundary_arn)" >/dev/null 2>&1; then
    echo "  ${BOUNDARY_POLICY}: 있음"
  else
    echo "  ${BOUNDARY_POLICY}: 없음 (apply 시 생성)"
  fi
}

# --- 적용 -------------------------------------------------------------------

ensure_bucket() {
  local bucket="$1" noncurrent_days="$2"
  log "버킷 ${bucket}"
  if bucket_exists "${bucket}"; then
    echo "  이미 있음"
  else
    aws s3api create-bucket --bucket "${bucket}" \
      --create-bucket-configuration "LocationConstraint=${REGION}" >/dev/null
    aws s3api wait bucket-exists --bucket "${bucket}"
    echo "  생성함"
  fi

  aws s3api put-public-access-block --bucket "${bucket}" --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-ownership-controls --bucket "${bucket}" \
    --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
  aws s3api put-bucket-encryption --bucket "${bucket}" --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
  aws s3api put-bucket-versioning --bucket "${bucket}" --versioning-configuration Status=Enabled
  aws s3api put-bucket-policy --bucket "${bucket}" --policy "$(bucket_policy "${bucket}")"
  aws s3api put-bucket-lifecycle-configuration --bucket "${bucket}" \
    --lifecycle-configuration "$(lifecycle "${noncurrent_days}")" >/dev/null
  aws s3api put-bucket-tagging --bucket "${bucket}" --tagging 'TagSet=[{Key=project,Value=homelab}]'
  echo "  설정 적용: 퍼블릭 차단, 소유권 강제, SSE-S3, 버전 관리, HTTPS 강제, 이전 버전 ${noncurrent_days}일 보관"
}

ensure_backup_user() {
  log "IAM 사용자 ${BACKUP_USER}"
  if user_exists "${BACKUP_USER}"; then
    echo "  이미 있음"
  else
    aws iam create-user --user-name "${BACKUP_USER}" \
      --tags Key=project,Value=homelab Key=purpose,Value=mini-pc-backup >/dev/null
    echo "  생성함 (콘솔 로그인 없음, 액세스 키 없음)"
  fi
  aws iam put-user-policy --user-name "${BACKUP_USER}" \
    --policy-name "${BACKUP_BUCKET}-rw" --policy-document "$(bucket_rw_policy "${BACKUP_BUCKET}")"
  echo "  인라인 정책 ${BACKUP_BUCKET}-rw 적용 (이 버킷만 읽기·쓰기·삭제)"
}

# 경계 정책: 없으면 만들고, 내용이 다르면 새 버전을 기본으로 (버전은 5개까지라 가장 오래된 비기본 버전을 지운다)
ensure_boundary() {
  local arn current old
  arn="$(boundary_arn)"
  log "권한 경계 ${BOUNDARY_POLICY}"
  if ! aws iam get-policy --policy-arn "${arn}" >/dev/null 2>&1; then
    aws iam create-policy --policy-name "${BOUNDARY_POLICY}" \
      --description "homelab-* 역할의 최대 권한 (7단계, scripts/aws-bootstrap.sh)" \
      --policy-document "$(boundary_policy)" --tags Key=project,Value=homelab >/dev/null
    echo "  생성함"
    return
  fi
  current="$(aws iam get-policy-version --policy-arn "${arn}" \
    --version-id "$(aws iam get-policy --policy-arn "${arn}" --query Policy.DefaultVersionId --output text)" \
    --query PolicyVersion.Document --output json)"
  if [[ "$(jq -S . <<<"${current}")" == "$(boundary_policy | jq -S .)" ]]; then
    echo "  이미 같은 내용"
    return
  fi
  # 백틱은 셸이 아니라 JMESPath(--query)의 리터럴 표기다
  # shellcheck disable=SC2016
  old="$(aws iam list-policy-versions --policy-arn "${arn}" \
    --query 'Versions[?IsDefaultVersion==`false`] | sort_by(@, &CreateDate)[0].VersionId' --output text)"
  if [[ "$(aws iam list-policy-versions --policy-arn "${arn}" --query 'length(Versions)' --output text)" -ge 5 ]]; then
    aws iam delete-policy-version --policy-arn "${arn}" --version-id "${old}"
  fi
  aws iam create-policy-version --policy-arn "${arn}" --policy-document "$(boundary_policy)" --set-as-default >/dev/null
  echo "  새 버전으로 갱신함"
}

apply() {
  local identity
  identity="$(aws sts get-caller-identity --query Arn --output text)"
  log "계정: ${identity}"
  case "${identity}" in
    *:root) echo "root로 실행하지 마세요. Identity Center(AdministratorAccess)로 로그인한 CloudShell에서 실행" >&2; exit 1 ;;
  esac

  ensure_bucket "${TFSTATE_BUCKET}" 90
  ensure_bucket "${BACKUP_BUCKET}" 30
  ensure_backup_user
  ensure_boundary

  log "다음 단계 (콘솔에서 직접, 이미 한 것은 건너뛴다)"
  # 키가 이미 있으면 안내하지 않는다: 또 만들면 장기 키가 2개가 된다 (2026-11-29 재실행 때 헷갈림)
  if [[ "$(aws iam list-access-keys --user-name "${BACKUP_USER}" --query 'length(AccessKeyMetadata)' --output text)" -eq 0 ]]; then
    echo "  - IAM → 사용자 → ${BACKUP_USER} → 보안 자격 증명 → 액세스 키 만들기 → 바로 Bitwarden에 저장"
  else
    echo "  - 액세스 키: ${BACKUP_USER}에 이미 있음 → 만들지 않는다"
  fi
  echo "  - (처음 한 번) IAM Identity Center → 권한 세트 'homelab-tfstate'(세션 1시간) → 인라인 정책에 아래 JSON"
  echo
  bucket_rw_policy "${TFSTATE_BUCKET}"
  echo
  echo "  - (처음 한 번, 7단계) 권한 세트 'homelab-terraform'(세션 1시간, 설명은 영문만) → 인라인 정책에"
  echo "    repo의 docs/aws/homelab-terraform-policy.json → AWS 계정에 사용자 할당"
}

case "${1:-}" in
  check) check ;;
  apply) apply ;;
  print-boundary) boundary_policy ;;
  *) echo "사용법: bash $0 check|apply|print-boundary" >&2; exit 2 ;;
esac
