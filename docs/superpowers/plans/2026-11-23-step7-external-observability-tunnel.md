# 7단계: CloudWatch(밖의 관측) + Cloudflare Tunnel(공개) + Tailscale ACL Terraform 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 노드가 통째로 죽으면 CloudWatch 하트비트가 이메일로 알리고(호스트 장기 키 추가 없이 SSM 하이브리드), portfolio prod를 인바운드 포트 0으로 공개하며(Cloudflare Tunnel), Tailscale ACL을 Terraform으로 옮긴다.

**Architecture:** Terraform 루트 모듈 3개(`tailscale`·`aws-observability`·`cloudflare`, state 키 분리)가 외부 리소스를 만든다. Ansible 역할 `aws_observability`가 호스트에 SSM Agent(등록)·CloudWatch Agent(`cwagent` 사용자)를 올린다. cloudflared는 gitops 앱으로 Tunnel 토큰 하나만 받아 모든 요청을 Traefik으로 넘기고, 공개 여부는 앱의 Ingress가 정한다("Ingress = 공개"). `check_rendered.py`가 관리 UI·chaos 앱의 공개 리소스를 PR 단계에서 막는다.

**Tech Stack:** Terraform ~> 1.16(`terraform test` + `mock_provider`), providers `hashicorp/aws`·`carlpett/sops`·`hashicorp/time`·`cloudflare/cloudflare`(v5)·`tailscale/tailscale`, Ansible(기존), amazon-ssm-agent·amazon-cloudwatch-agent(.deb, 버전 고정), cloudflared(이미지 digest 고정), Kustomize + KSOPS(기존), Python + uv(pyyaml 6.0.3, pytest 8.4.2), promtool(기존)

**Spec:** `docs/superpowers/specs/2026-11-19-step7-external-observability-tunnel-design.md` (승인 2026-11-23)

## Global Constraints

- provider·에이전트·이미지 버전은 `=`(또는 digest)로 고정, `latest` 금지, **릴리스 후 2주 넘은 안정 버전**. 고른 버전과 날짜를 파일 주석과 원장에 적는다
- Terraform backend: S3 `june21621-homelab-tfstate`, `region = "ap-northeast-2"`, `profile = "homelab-tfstate"`, `encrypt = true`, `use_lockfile = true`. state 키 `tailscale/terraform.tfstate`·`aws-observability/terraform.tfstate`·`cloudflare/terraform.tfstate`
- AWS 리소스 이름은 전부 `homelab-` 접두사. 역할 `homelab-ssm-hybrid`, 권한 경계 `homelab-boundary`, SNS `homelab-alerts`, 알람 `homelab-heartbeat`, 예산 `homelab-cloudwatch`
- CloudWatch: 네임스페이스 `CWAgent`, 차원 **`host=homelab` 하나만**, 수집 60초, 지표 조합 **10개 이하**, 로그·로그 그룹 없음
- 하트비트: `mem_used_percent`의 `SampleCount`, period 60, evaluation 3 / datapoints 3, `LessThanThreshold` 1, `treat_missing_data = "breaching"`, alarm·ok 둘 다 SNS
- Budgets: CloudWatch 서비스 필터 월 $5, 실제 80%·예측 100% 이메일. 기존 $10 예산은 건드리지 않는다
- 알림 이메일은 `terraform/aws-observability/secrets.sops.yaml`의 `alert_email`(사용자가 직접 넣음, 기존 $10 예산과 같은 주소). 기존 `.sops.yaml` 두 번째 규칙(관리자 키만)이 이미 이 경로를 덮으므로 `.sops.yaml`은 바꾸지 않는다
- SSM 역할 정책은 **인라인 최소 정책**. `ec2messages:*`·`ssmmessages:*`·`ssm:GetParameter*`·로그 쓰기를 넣지 않는다. 관리형 정책으로 물러나는 것은 Task 3 실험이 실패했을 때만, 사용자 승인 후
- SSM 등급 standard. Session Manager·Run Command를 쓰지 않는다. 관리 입구는 Tailscale + SSH 하나
- CloudWatch Agent는 `run_as_user: cwagent`. SSM Agent만 root
- 공개 주소: `<도메인>`(portfolio prod)만. `www.<도메인>` → `https://<도메인>` 301(경로·쿼리 유지). 경로에 `/metrics`가 든 요청은 모든 호스트에서 403. 그 밖의 서브도메인은 레코드 없음. lab·argocd·monitoring·Traefik 대시보드는 비공개
- Tunnel 규칙 1줄: `http://traefik.kube-system.svc.cluster.local:80`. 레코드는 프록시 켬(주황 구름). 영역 설정 항상 HTTPS, 최소 TLS 1.2
- 검사기의 "공개 리소스" 종류: `Ingress`, `IngressRoute`, `IngressRouteTCP`, `IngressRouteUDP`, `Gateway`, `HTTPRoute`, `Service`(`type: LoadBalancer`·`NodePort`)
- cloudflared: requests 32Mi / limits 128Mi, replicas 1, `maxUnavailable: 0`·`maxSurge: 1`, `runAsNonRoot`·`readOnlyRootFilesystem`, NetworkPolicy 필수
- 비밀값(토큰·키·활성화 코드·이메일·도메인 외 URL)을 화면·로그·대화·Actions 로그·명령줄 인자에 내지 않는다. 비밀값을 다루는 명령 뒤에는 `clear` 안내
- 커밋·sops·terraform·ansible은 WSL. WSL 명령은 스크립트 파일로 만들어 `wsl.exe -d Ubuntu-24.04 -- bash <path>`(PowerShell 도구). **`terraform plan/apply`·`make host`·push·PR 병합·콘솔 작업은 사용자**. 정적 검사·`terraform validate/test`는 내가 실행
- **커밋 전 대상 파일 목록을 사용자에게 보여 준다.** `AGENTS.md`는 사용자 파일이라 커밋하지 않는다. 브랜치는 PR마다 `step7-<n>-<이름>`
- 클러스터 변경은 Git으로만. 사람은 get·describe·logs·top·port-forward만
- SSH·방화벽·네트워크·Tailscale ACL 변경은 먼저 보여 주고 승인 → 기존 SSH 세션 유지한 채 새 세션으로 확인 → `make verify-k3s`
- 셸 `set -euo pipefail` + shellcheck, 로직은 Python(uv 스크립트, 버전 고정), Terraform 검사는 `terraform test`
- CLAUDE.md·`docs/runbook.md`는 변경안 승인 후에만 수정(Task 8). 수동 작업은 원장에 즉시 적고 Task 8에서 runbook으로 옮긴다
- 원장: `.superpowers/sdd/2026-11-23-step7-external-observability/progress.md`(gitignore) — 실측값·시각·결정·사용자 준비 완료 여부
- 학습용 설명: 매 Task 끝에 "무슨 파일에 무엇을 → 어떤 동작 → 결과"를 사용자에게 설명. 사용자 준비물은 그 Task 직전에 단계별로 안내

## Review Focus

1. **Helm values 한 줄로 관리 UI가 공개됨**(`server.ingress.enabled: true`, Grafana `ingress.enabled`), 또는 lab에 Traefik `IngressRoute`를 추가 → 기대: `check_rendered.py`가 argocd·monitoring·app-lab에서 거부 → Task 5 `test_public_kinds_forbidden_in_admin_apps`, `test_lab_ingressroute_rejected`
2. **알람이 지표를 못 찾음**(에이전트가 `InstanceId`·`host` 외 차원을 붙이거나 재등록으로 `mi-…`가 바뀜) → 기대: 알람 차원과 에이전트가 보내는 차원 집합이 정확히 `{host: homelab}` → Task 2 `terraform test` `alarm_dimensions_host_only`, Task 3 `test_dimensions_host_only` + 실측
3. **disk·net 지표가 차원 때문에 조합이 늘어 무료 한도(10개) 초과** → 기대: 설정 파일만으로 계산한 조합 ≤ 10 → Task 3 `test_metric_combinations_at_most_10`
4. **`/metrics` 우회 변형**(`/METRICS`, `/metrics/`, `//metrics`, `/%6Detrics`, `www.<도메인>/metrics`) → 기대: 모두 403 → Task 6 `terraform test` `waf_blocks_metrics_variants`(식 검사) + Task 7 실측 curl 표
5. **Tailscale ACL 첫 적용이 콘솔 정책의 낯선 섹션을 지우거나 22번을 막아 잠김** → 기대: import 후 plan diff가 `tests` 추가뿐, tests에 22·6443 accept → Task 1 `terraform test` `tests_keep_ssh_and_api`, plan diff 확인 단계

---

### Task 0: 설계·계획 커밋 (7-1 브랜치에 포함)

**Files:**
- Commit: 설계 문서, 이 계획

- [ ] **Step 1:** 현재 브랜치 `step7-design`을 `step7-1-tailscale`로 이름 변경(WSL) → `git status --short`에 두 문서만 새 파일(`AGENTS.md` 제외)
- [ ] **Step 2:** 원장 파일 생성: 시작 시각, 사용자 준비 1~5 체크리스트(설계 §7), PR 표(설계 §4)

---

### Task 1: 7-1 `terraform/tailscale` + tests

**사용자 준비(직전 안내):** Tailscale OAuth 클라이언트(정책 파일 쓰기만), Bitwarden 보관. 콘솔 정책 전체 JSON을 받아 `terraform/tailscale/policy.json`에 붙여 넣기(비밀값 없음 확인 후).

**Files:**
- Create: `terraform/tailscale/{backend.tf,versions.tf,main.tf,imports.tf,policy.json}`, `terraform/tailscale/tests/policy.tftest.hcl`
- Create: `scripts/tf-run.sh` — `tf-run.sh <github|aws-observability|cloudflare|tailscale> <plan|apply> [추가 인자…]`. 모듈별 자격 증명을 숨김 입력으로 받아 환경 변수로만 넘긴다(`GITHUB_TOKEN` / `TAILSCALE_OAUTH_CLIENT_ID`·`TAILSCALE_OAUTH_CLIENT_SECRET` / `CLOUDFLARE_API_TOKEN` / aws는 SSO 프로필 `homelab-terraform` 로그인). 모든 모듈은 backend용 `homelab-tfstate` 로그인 먼저
- Create: `scripts/test-tf-run.sh` — 잘못된 모듈·명령이면 종료 코드 2
- Delete: `scripts/tf-github.sh` / Modify: `Makefile` — `github-plan/apply`는 `tf-run.sh github`, 새 대상 `tailscale-plan/apply`
- Modify: `.github/workflows/tag-pr-guard.yaml` — terraform 반복문에서 `tests/` 폴더가 있으면 `terraform -chdir=… test` 실행
- Modify: `scripts/verify-argocd.sh` — `static_checks`에 `test-tf-run.sh`

**Interfaces:**
- Produces: `tf-run.sh <module> <cmd> [args]` — Task 2·3·6이 사용. `-replace=…` 같은 추가 인자를 그대로 terraform에 넘긴다
- Produces: CI의 `terraform test` 반복 — Task 2·6의 테스트가 자동으로 실행된다

- [ ] **Step 1: 테스트 먼저** `tests/policy.tftest.hcl`(`mock_provider "tailscale" {}`, `command = plan`)
  - `tests_keep_ssh_and_api`: `jsondecode(file("policy.json")).tests`에 tag:server `22`·`6443` accept가 있다
  - `tests_deny_unlisted_ports`: `10250`·`80`·`443` deny가 있다
  - `tests_server_cannot_reach_people`: src `tag:server`인 deny 항목이 있다
  - `grants_unchanged`: grants가 설계 §3.9 두 개(member→tag:server `tcp:22`·`tcp:6443`·`icmp:*`, member→self 전부)와 같다
- [ ] **Step 2:** `terraform test` → `policy.json`이 콘솔 원본뿐이라 tests 관련 3개 FAIL
- [ ] **Step 3:** `policy.json`에 `tests` 추가. **src에 사람 이메일을 쓰지 않는다**: Tailscale 로그인 ID가 GitHub 계정(`<id>@github`)이면 공개 정보라 그대로, 이메일이면 사용자에게 어떻게 할지 묻는다. `main.tf`: `resource "tailscale_acl" "this" { acl = file("${path.module}/policy.json") }`, `imports.tf`: `import { to = tailscale_acl.this, id = "acl" }`(덮어쓰기 옵션 대신 import로 diff를 본다)
- [ ] **Step 4:** `terraform test` PASS, `bash scripts/test-tf-run.sh` PASS, `terraform validate`, shellcheck
- [ ] **Step 5:** 커밋(대상 목록 먼저) → 사용자 push·PR
- [ ] **Step 6: 사용자 실행** `make tailscale-plan` → plan이 "import 1, 변경은 `tests` 추가뿐"인지 함께 확인. 다른 섹션 변경이 보이면 멈추고 policy.json을 콘솔과 맞춘다
- [ ] **Step 7:** 승인 후 PR 병합 → 사용자 `make tailscale-apply` → **기존 SSH 세션 유지, 새 세션으로 SSH 접속**, `make verify-k3s` 통과, 콘솔 정책에 tests가 보임. 원장에 시각·결과

---

### Task 2: 7-2 `terraform/aws-observability` + 권한 정책

**사용자 준비(직전 안내):** ① `scripts/aws-bootstrap.sh` 갱신분을 CloudShell에서 실행(경계 정책 `homelab-boundary` 생성) ② IAM Identity Center 권한 세트 `homelab-terraform`(세션 1시간, 인라인 정책 = 이 Task의 JSON) 생성·할당 ③ WSL `aws configure sso --profile homelab-terraform` ④ `sops terraform/aws-observability/secrets.sops.yaml`로 `alert_email` 직접 입력 ⑤ apply 직후 SNS 구독 확인 메일 클릭

**Files:**
- Create: `terraform/aws-observability/{backend.tf,versions.tf,main.tf,iam.tf,ssm.tf,alarm.tf,budget.tf,outputs.tf}`, `terraform/aws-observability/tests/aws.tftest.hcl`
- Create: `terraform/aws-observability/secrets.sops.yaml` — 사용자가 만든다(내가 만들지 않음). 테스트는 mock으로
- Create: `docs/aws/homelab-terraform-policy.json` — 설계 §3.11 허용 목록
- Modify: `scripts/aws-bootstrap.sh` — `homelab-boundary` 관리형 정책 생성(멱등: 있으면 새 버전만). 경계 내용 = 하이브리드 역할이 가질 수 있는 최대치(SSM 등록·상태 보고, `cloudwatch:PutMetricData`, Task 4 성공 시를 위해 백업 버킷 객체 읽기·쓰기)
- Create: `scripts/test_aws_policy.py` — 권한 정책 JSON 검사(pytest, uv 스크립트)
- Modify: `Makefile` — `aws-plan/apply`(`tf-run.sh aws-observability`)
- Modify: `scripts/verify-argocd.sh` — `static_checks`에 `test_aws_policy.py`

**Interfaces:**
- Produces(outputs): `activation_id`, `activation_code`(sensitive), `role_name`, `region` — Task 3 `aws-register.sh`가 `terraform output -raw`로 읽음
- Produces: 리소스 주소 `aws_ssm_activation.homelab`(재등록 때 `-replace` 대상), `aws_iam_role_policy.ssm_hybrid`(Task 4가 백업 권한을 더함)

- [ ] **Step 1: 테스트 먼저** `tests/aws.tftest.hcl`(`mock_provider "aws"`, `"time"`, `"sops"`(data `sops_file`이 `{alert_email = "test@example.invalid"}`를 돌려주게 override), `command = plan`)
  - `alarm_dimensions_host_only`: `dimensions == { host = "homelab" }`, `metric_name = "mem_used_percent"`, `namespace = "CWAgent"`, `statistic = "SampleCount"`
  - `alarm_heartbeat_settings`: period 60, evaluation 3, datapoints 3, `LessThanThreshold` 1, `treat_missing_data = "breaching"`, `alarm_actions`·`ok_actions` = SNS 토픽
  - `activation_single_use`: `registration_limit = 1`, 만료는 `time_offset`(24시간)에서, `iam_role` = `homelab-ssm-hybrid`
  - `role_trust_and_boundary`: 신뢰 주체 `ssm.amazonaws.com` + `aws:SourceAccount` 조건, `permissions_boundary`가 `homelab-boundary` ARN
  - `role_policy_minimal`: 인라인 정책 Action에 `ec2messages:`·`ssmmessages:`·`ssm:GetParameter`·`logs:`로 시작하는 것이 없고, `cloudwatch:PutMetricData`는 `cloudwatch:namespace = CWAgent` 조건
  - `budget_cloudwatch_only`: 이름 `homelab-cloudwatch`, $5 월간, 서비스 필터 CloudWatch, 알림 실제 80%·예측 100%
- [ ] **Step 2: 테스트 먼저** `scripts/test_aws_policy.py`
  - `test_no_command_channel`: `ssm:SendCommand`·`ssm:StartSession`·`ssm:CreateDocument`가 Allow에 없다
  - `test_create_role_requires_boundary`: `iam:CreateRole` 문장에 `iam:PermissionsBoundary` 조건(`homelab-boundary`)과 리소스 `role/homelab-*`
  - `test_passrole_scoped`: `iam:PassRole`은 `role/homelab-ssm-hybrid`만, `iam:PassedToService = ssm.amazonaws.com`
  - `test_boundary_not_editable`: `homelab-boundary`에 대한 `iam:CreatePolicyVersion`·`DeletePolicy` 등이 없다
  - `test_no_wildcard_iam`: `iam:*`·`"*"` Action 없음
- [ ] **Step 3:** 두 테스트 FAIL 확인 → 구현(provider 버전 고정, 위 Interfaces 이름 그대로) → PASS, `terraform validate`
- [ ] **Step 4:** 커밋(대상 목록) → 사용자 준비 ①~④ 안내 → 사용자 `make aws-plan` 함께 확인 → 병합 → `make aws-apply` → ⑤ 구독 확인 클릭
- [ ] **Step 5: 확인** 콘솔에서 Budgets 2개(기존 $10, 새 $5)와 알림 설정, SNS 구독 "확인됨", 알람은 데이터 없음 → `ALARM`(이 시점엔 정상, 이메일 1통 예상 — 사용자에게 미리 알림). 원장에 기록

---

### Task 3: 7-3 Ansible `aws_observability` + `make aws-register`

**Files:**
- Create: `ansible/roles/aws_observability/{tasks/main.yml,files/amazon-cloudwatch-agent.json,templates/…,handlers/main.yml}`
- Modify: `ansible/site.yml` — `aws_observability`를 `k3s` 뒤에 추가(Task 4 성공 시 앞으로 이동)
- Modify: `ansible/inventory/host_vars/homelab/main.yml` — `ssm_agent_version`·`ssm_agent_sha256`, `cwagent_version`·`cwagent_sha256`, `aws_region: ap-northeast-2`
- Create: `scripts/aws-register.sh`, `scripts/test_cwagent_config.py`
- Modify: `Makefile` — `aws-register`, `verify-argocd.sh` static에 `test_cwagent_config.py`

**Interfaces:**
- Consumes: Task 2 outputs `activation_id`·`activation_code`·`region`, 리소스 주소 `aws_ssm_activation.homelab`, `tf-run.sh`
- Produces: 역할은 환경 변수 `SSM_ACTIVATION_ID`·`SSM_ACTIVATION_CODE`가 있을 때만 등록한다. 미등록인데 없으면 "make aws-register를 실행하세요"로 실패(Tailscale 역할의 `TAILSCALE_AUTHKEY` 방식과 같음)
- Produces: `make aws-register` — 설계 §3.2 판단 순서: 호스트 등록 파일 있음 + AWS `PingStatus=Online` → 아무것도 안 함 / 그 밖 → 호스트 등록 정보 정리 → `tf-run.sh aws-observability apply -replace=aws_ssm_activation.homelab`(사용자 확인) → 출력값을 환경 변수로 `make host` → 옛 `mi-…` 등록 해제

- [ ] **Step 1: 테스트 먼저** `scripts/test_cwagent_config.py`(설정 JSON 파일을 읽어서)
  - `test_metric_combinations_at_most_10`: 수집 항목 × (`resources` 지정 path·interface 수) 합계 ≤ 10, 목록이 설계 §3.3의 8개(cpu_usage_active, mem_used_percent, swap_used_percent, disk_used_percent, disk_inodes_free, load1, bytes_recv, bytes_sent)
  - `test_dimensions_host_only`: `append_dimensions`에 InstanceId 등 없음, 전역 차원이 `host=homelab`, disk·net은 `drop_device`·차원 제거로 path/interface/fstype 차원이 붙지 않음(방법은 에이전트 문서로 확인, 안 되면 조합 수 테스트로 대신 막고 Review Focus 2의 실측으로 확인)
  - `test_runs_as_cwagent`: `agent.run_as_user == "cwagent"`, `metrics_collection_interval == 60`
  - `test_no_logs_section`: `logs` 키 없음
- [ ] **Step 2:** FAIL 확인 → 설정 파일 작성 → PASS
- [ ] **Step 3: 역할 구현** — 두 .deb는 버전이 든 URL + `sha256` 고정(CloudWatch Agent는 AWS 공개 GPG 키로 `.sig` 확인, 키 지문은 변수로 고정). 등록 태스크 `no_log: true`, 코드는 명령줄 인자 말고 표준 입력·환경 변수로(에이전트가 인자만 받으면 원장에 적고 짧은 노출 창을 ADR 0011 대가에 추가). `cwagent`가 SSM이 갱신하는 자격 증명 파일을 읽게 하는 방법을 확인해 적용(`common-config.toml`의 `shared_credential_file`, root 파일 전체 공개 금지). 재실행 changed=0이 되게
- [ ] **Step 4:** `aws-register.sh` 구현 + shellcheck. ansible-lint(pre-commit) 통과
- [ ] **Step 5:** 커밋(대상 목록) → 병합 → **사용자 `make aws-register`**(첫 등록) → `make host` 한 번 더 → changed=0
- [ ] **Step 6: 확인(원장에 시각)**
  - 콘솔 CloudWatch 지표: `CWAgent`에 조합 10개 이하, `mem_used_percent` 차원 집합이 정확히 `{host: homelab}`(Review Focus 2)
  - 알람 `OK` 전환 → OK 이메일
  - 등록 직후 `make aws-plan`에서 활성화가 소진됨(등록 수 1)을 확인
  - **명령 통로 실험**: 사용자가 관리자 프로필로 `aws ssm send-command`(무해한 `echo`) → 호스트에 전달되지 않음(상태 `Pending`/실패) 확인. 등록·지표가 실패하거나 명령이 전달되면 멈추고 사용자와 관리형 정책 후퇴 여부 결정
  - **사용자** `sudo systemctl stop amazon-cloudwatch-agent` → 하트비트 이메일까지 시간 → 재시작 → OK 이메일까지 시간

---

### Task 4: 7-4 백업 장기 키 대체 실험

설계 §3.10을 그대로 따른다. 결과에 따라 PR 또는 기록만.

**Files:**
- Modify(실험): `terraform/aws-observability/iam.tf` — 인라인 정책에 백업 버킷(`june21621-homelab-k3s-backup`) 객체 읽기·쓰기·목록, 경계 안에서
- Modify(성공 시 별도 PR): `ansible/roles/k3s/templates/config.yaml.j2`(키 두 줄 제거), `ansible/inventory/host_vars/homelab/secrets.sops.yaml`(키 항목 제거), `ansible/site.yml`(`aws_observability`를 `k3s` 앞으로), `ansible/etcd-restore.yml`(키 의존 확인)

- [ ] **Step 1:** 자격 증명 파일 위치·프로필(`ShareCreds`)을 확인해 원장에 기록(설계 §3.2 보안 3)
- [ ] **Step 2:** 백업 권한 PR → 병합 → 사용자 `make aws-apply`
- [ ] **Step 3: 사용자 실행**(나는 명령을 준비만) ① root로 `aws s3 cp` 1회 ② 키를 비우는 인자로 `k3s etcd-snapshot save` 1회(정확한 인자는 k3s 문서로 확인) ③ 1시간 넘긴 뒤 ② 다시. 각각 S3에 올라갔는지, 정기 스냅샷이 계속 도는지
- [ ] **Step 4a(성공):** 키 제거 PR(위 Files) → `make host` → 다음 정기 스냅샷 S3 확인 → 사용자 콘솔에서 키 비활성 → 일주일 뒤 삭제(원장에 날짜). 재구축 순서(OS → `-replace` → `make host` → 복원)를 Task 8 runbook 변경안에 넣는다
- [ ] **Step 4b(실패):** 실험 권한 되돌리는 PR, 키 교체 주기 1년을 Task 8 runbook 변경안에 넣는다

---

### Task 5: 7-5 검사기 "Ingress = 공개"

**Files:**
- Modify: `scripts/check_rendered.py`, `scripts/test_check_rendered.py`

**Interfaces:**
- Produces: `public_resources(docs) -> list[dict]` — Global Constraints의 종류에 해당하는 문서들
- Produces: `check_no_public(docs) -> list[str]` — 하나라도 있으면 에러. `check_argocd`·`check_monitoring`·`check_app(chaos=True)`·Task 7의 `check_cloudflared`가 호출
- Produces: `check_prod_ingress(docs) -> list[str]` — `check_app(chaos=False)`가 호출. `Ingress` 외 공개 종류 금지, `ingressClassName == "traefik"`, 모든 host가 `PUBLIC_DOMAIN`이거나 `<label>.PUBLIC_DOMAIN`(한 단계), `*` 금지
- Produces: 상수 `PUBLIC_DOMAIN: str | None = None` — `None`이면 prod에서도 Ingress 금지(안전 기본값). Task 7에서 실제 도메인으로 바꾼다

- [ ] **Step 1: 테스트 먼저**
  - `test_public_kinds_forbidden_in_admin_apps`: argocd·monitoring 입력에 Ingress / IngressRoute / Gateway / HTTPRoute / LoadBalancer Service / NodePort Service 각각 → 에러(parametrize)
  - `test_clusterip_service_allowed`: 일반 `Service`(type 없음·ClusterIP)는 통과
  - `test_lab_ingressroute_rejected`: app-lab에 IngressRoute → 에러
  - `test_prod_ingress_without_domain_rejected`: `PUBLIC_DOMAIN = None`(monkeypatch)이면 prod Ingress 에러
  - `test_prod_ingress_host_rules`: 도메인 `example.com`일 때 `example.com`·`www.example.com` 통과, `a.b.example.com`·`*.example.com`·`example.com.evil.net`·host 없음 → 에러
  - `test_prod_ingress_class_required`: `ingressClassName` 없거나 다르면 에러
  - `test_prod_other_public_kinds_rejected`: prod에 IngressRoute·NodePort → 에러
- [ ] **Step 2:** FAIL → 구현 → `uv run --script scripts/test_check_rendered.py` PASS, `bash scripts/verify-argocd.sh --static` 전부 PASS(지금 리소스에는 공개 리소스가 없으니 기존 검사 그대로 통과)
- [ ] **Step 3:** 커밋 → PR → static-checks 통과 → 병합

---

### Task 6: 7-6 `terraform/cloudflare`

**사용자 준비(직전 안내):** 도메인 구매(Cloudflare Registrar), Cloudflare 계정 2FA, API 토큰(Custom, 그 영역만: Account·Cloudflare Tunnel Edit, Zone·DNS Edit, Zone·Zone Read, 그리고 Step 1에서 확인한 리다이렉트·WAF 사용자 규칙·영역 설정 편집 권한), Bitwarden 보관

**Files:**
- Create: `terraform/cloudflare/{backend.tf,versions.tf,variables.tf,terraform.tfvars,main.tf,tunnel.tf,dns.tf,rules.tf,outputs.tf}`, `terraform/cloudflare/tests/cloudflare.tftest.hcl`
- `terraform.tfvars`: `zone_name = "<도메인>"`, `account_id`(공개돼도 권한 없음, 커밋 허용)
- Modify: `Makefile` — `cloudflare-plan/apply`

**Interfaces:**
- Produces(output): `tunnel_token`(sensitive) — Task 7 `cloudflared-secret.sh`가 읽음. `tunnel_id`
- Produces: Tunnel 원격 관리형(`config_src = "cloudflare"`), 규칙은 catch-all 1개 → Global Constraints의 Traefik URL

- [ ] **Step 1:** provider v5 문서로 리소스 이름·토큰 권한 확인(Tunnel·tunnel config·tunnel token data source·`cloudflare_dns_record`·`cloudflare_ruleset`·`cloudflare_zone_setting`), 원장과 사용자 준비 목록에 반영
- [ ] **Step 2: 테스트 먼저** `tests/cloudflare.tftest.hcl`(`mock_provider "cloudflare"`, `command = plan`, `zone_name = "example.com"`)
  - `tunnel_single_rule_to_traefik`: ingress 규칙 1개, service가 Traefik URL, hostname 없음
  - `records_proxied`: apex·www 레코드 둘 다 `proxied = true`, 그 밖의 레코드 없음(와일드카드 없음)
  - `www_redirect_301`: phase `http_request_dynamic_redirect`, 식이 `www.example.com` 호스트, 대상 `https://example.com` + 원래 경로, 상태 301, 쿼리 유지
  - `waf_blocks_metrics_variants`: phase `http_request_firewall_custom`, action `block`, 식이 `lower(`와 `url_decode(`를 쓰고 `/metrics`를 `contains`로 본다(대소문자·인코딩·`//metrics` 변형을 한 식으로), 호스트 조건 없음
  - `zone_https_tls12`: 항상 HTTPS on, 최소 TLS `1.2`
- [ ] **Step 3:** FAIL → 구현 → PASS, `terraform validate`
- [ ] **Step 4:** 커밋 → 사용자 `make cloudflare-plan` 함께 확인 → 병합 → `make cloudflare-apply`. Tunnel은 아직 연결 없음(Task 7 전) — 이 시점 `<도메인>` 접속은 Cloudflare 오류 페이지가 정상

---

### Task 7: 7-7 cloudflared 앱 + prod Ingress + 지표·규칙

**사용자 준비:** `make cloudflared-secret` 실행(토큰을 SOPS로 바로 암호화, 화면에 안 나옴)

**Files:**
- Create: `gitops/platform/cloudflared/kustomization.yaml`(namespace `cloudflared`, `resources: [./resources]`, generators: KSOPS), `ksops-generator.yaml`, `secrets.sops.yaml`(Secret `cloudflared-token`, 키 `token`)
- Create: `gitops/platform/cloudflared/resources/{kustomization.yaml,namespace.yaml,deployment.yaml,service.yaml,networkpolicy.yaml}` — KSOPS 없이 CI가 `kubectl kustomize`로 렌더링할 수 있게 비밀값 아닌 것만 여기
- Create: `gitops/root/cloudflared.yaml` — Application `cloudflared`, finalizer 있음(서비스 앱 규칙), path `gitops/platform/cloudflared`
- Create: `gitops/apps/portfolio/overlays/prod/ingress.yaml` + prod `kustomization.yaml` resources에 추가
- Create: `gitops/platform/monitoring/cloudflared-servicemonitor.yaml`, `rules/cloudflared.yaml`, `rules/tests/cloudflared_test.yaml`; Modify monitoring `kustomization.yaml`
- Create: `scripts/cloudflared-secret.sh`; Modify `Makefile`(`cloudflared-secret`)
- Modify: `scripts/check_rendered.py`(`check_cloudflared`, `CHECKS["cloudflared"]`, `PUBLIC_DOMAIN = "<도메인>"`), 테스트, `scripts/verify-argocd.sh`(static에 cloudflared 렌더링 검사)

**Interfaces:**
- Consumes: Task 5 `check_no_public`·`check_resources`·`PUBLIC_DOMAIN`, Task 6 output `tunnel_token`
- Produces: Deployment 컨테이너 env `TUNNEL_TOKEN`(secretKeyRef `cloudflared-token`/`token`), 인자 `tunnel --no-autoupdate --metrics 0.0.0.0:2000 run`, readiness `/ready`:2000, Service `cloudflared-metrics`(포트 이름 `metrics`, 라벨 `app.kubernetes.io/name: cloudflared`)
- Produces: 규칙 `CloudflaredTunnelDown` — `max(cloudflared_tunnel_ha_connections) < 1 or absent(cloudflared_tunnel_ha_connections)` for 5m, severity `critical`

- [ ] **Step 1: 테스트 먼저**
  - `test_check_rendered.py` `test_cloudflared_checks`: limits 없음 → 에러, 공개 리소스 → 에러, NetworkPolicy 없음 → 에러, `runAsNonRoot`·`readOnlyRootFilesystem` 없음 → 에러, 이미지 digest 없음 → 에러, `maxUnavailable` ≠ 0 → 에러
  - `rules/tests/cloudflared_test.yaml`: 연결 4→0이 5분 → 발생, 지표 없음(absent) 5분 → 발생, 연결 2 유지 → 없음
- [ ] **Step 2:** FAIL → 구현. NetworkPolicy(내 판단: Prometheus 수집 때문에 들어오는 것은 `monitoring` 네임스페이스 → 2000/tcp만 허용, 나머지 거부 — 설계 §3.6의 "들어오는 것 전부 거부"에서 이 한 가지만 예외로 원장·ADR 0012에 적음): 나가는 것은 kube-dns 53/udp·tcp, Traefik 파드 8000/tcp(Service 80 → 컨테이너 포트, 실제 값은 k3s Traefik 파드로 확인), `0.0.0.0/0` 중 `10.0.0.0/8`·`172.16.0.0/12`·`192.168.0.0/16`·`100.64.0.0/10` 제외로 7844/tcp·udp와 443/tcp
- [ ] **Step 3:** PASS, `verify-argocd.sh --static` 전부 PASS(prod Ingress가 도메인 규칙 통과, lab·argocd·monitoring에 공개 리소스 없음)
- [ ] **Step 4:** 사용자 `make cloudflared-secret` → 커밋(대상 목록, 암호화 확인 훅 통과) → 병합 → ArgoCD 동기화
- [ ] **Step 5: 확인(외부망 = 휴대폰 핫스팟, 원장에 결과 표)**
  - `https://<도메인>/` 200, `/version` 200
  - `https://www.<도메인>/x?y=1` → 301 `https://<도메인>/x?y=1`
  - `/metrics`, `/metrics/`, `/METRICS`, `//metrics`, `/%6Detrics`, `www.<도메인>/metrics` → 모두 403
  - `Host`를 모르는 이름으로 바꾼 요청(Tunnel 안에서) → 404, Traefik 대시보드 경로 404
  - lab: 외부에서 닿는 주소 없음
  - cloudflared 파드에서 kube API(10.43.0.1:443)·노드 IP:10250·`argocd-server`로 연결 거부(디버그 파드 대신 기존 이미지에 셸이 없으면 같은 라벨·네임스페이스의 임시 Job으로 — 클러스터 변경이므로 Git PR로 넣고 확인 뒤 되돌림, 또는 사용자 승인 하에 `kubectl debug`). 못 막으면 한계를 ADR 0012에
  - 공유기·ufw 설정 변경 없음, `make verify-k3s` 통과
  - cloudflared 실측 메모리 → limits 조정 필요 여부
  - 알림: cloudflared를 replicas 0으로 하는 PR 없이 확인하기 어려우므로 promtool 테스트로 갈음(원장에 명시)

---

### Task 8: 7-8 문서 + 최종 리뷰

**Files:**
- Create: `docs/verification/2026-11-xx-external-observability.md`(6단계 형식: 재현·기대·실제·감지/복구 시간) — 하트비트 감지·OK 시간, 명령 통로 실험, Task 4 결과, Tunnel 확인 표, NetworkPolicy 실측
- Create: `docs/adr/0011-ssm-hybrid-host-auth.md`, `docs/adr/0012-cloudflare-tunnel-ingress-is-public.md`(설계 §5, 대안 표는 설계 §3.2·§3.5 그대로 + "관리도 SSM으로" 대안)
- Modify: ADR 0004(SSM 경로는 0011 참고), 0006(웹훅 결론: 폴링 유지), 0010(CloudWatch 알람은 하트비트만), `docs/adr/README.md` 목록
- Modify: `docs/superpowers/specs/2026-10-18-direction-change-design.md` §5 알람 줄에 "7단계 설계에서 하트비트만으로 변경" 주석
- 변경안(승인 후 반영): CLAUDE.md(진행 단계 7 결과, 미정 사항 정리, 외부 관측·외부 노출·AWS 접근 줄), `docs/runbook.md`(사용자 준비 1~5 절차, 재구축 순서, Task 4 결과에 따른 키 처리, 9단계 전원 차단 검증 항목 추가)

- [ ] **Step 1:** 문서 작성 → 커밋 → PR
- [ ] **Step 2:** CLAUDE.md·runbook 변경안을 보여 주고 승인 → 반영 → 커밋
- [ ] **Step 3:** 최종 전체 리뷰: 새 서브에이전트(가장 강한 모델)에게 설계·계획·main과의 diff 전체. Critical·Important 수정 PR
- [ ] **Step 4:** 메모리 갱신(반영 대기 항목), 원장 보존 여부를 사용자에게 묻기
