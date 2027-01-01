# Runbook

## 1. Seed 절차 (재구축 시 사람이 하는 일)

### 미니 PC
- BIOS: State After G3 → S0, WoL Enabled, Fast Boot Disabled
- Ubuntu Server 24.04 설치, 사용자 `june`, OpenSSH 서버 포함
  - 디스크 설정에서 루트 LV를 디스크 전체로 잡기 (기본값은 100G만 잡힘)
- 관리 PC 공개키를 `~/.ssh/authorized_keys`에 등록
- 관리 PC를 **유선으로** 연결한다. 무선에서는 공유기가 미니 PC LAN 주소를 막는다.
  OS를 다시 설치했으면 `ssh-keygen -R 192.168.35.235`로 옛 호스트 키를 지운다
- Tailscale 재등록:
  1. 관리 콘솔에서 옛 `kjt-home-server` 기기를 지우고(남아 있으면 새 기기 이름 뒤에 `-1`이 붙음) 인증 키 생성(태그 `tag:server`, 1회용)
  2. `make host ADDR=192.168.35.235` → 실행 중 키 입력(또는 `TAILSCALE_AUTHKEY` 환경변수)
  3. "Tailscale 주소가 바뀌었습니다"로 **멈추는 것이 정상**이다. 알려 준 주소를 `ansible/inventory/host_vars/homelab/main.yml`의
     `tailscale_ip`에 적고 PR. 접속 주소·k3s 인증서·kubeconfig·`verify-k3s.sh`가 이 값을 따라간다
- Tailscale 버전을 올릴 때도 유선에서 `make host ADDR=192.168.35.235` (tailscaled 재시작으로 Tailscale 경유 연결이 끊김)
- AWS 등록: 관리 PC에서 `make aws-register`(활성화 교체 화면에서 `yes`) → `make host`. 등록 전에 `make host`를 돌리면
  k3s 설치 전에 "SSM 미등록"으로 멈춘다. 백업이 이 등록에서 나오는 임시 자격 증명을 쓰므로 k3s보다 먼저다(ADR 0011). 이미 Online이면 새로 등록하지 않는다
- k3s는 `make host`가 함께 설치한다(토큰은 SOPS 파일에서). 이어서 관리 PC에서 `make kubeconfig` → `make verify-k3s`
- 클러스터 상태를 S3 백업으로 되돌릴 때: 미니 PC에서 `sudo k3s etcd-snapshot ls`로 이름 확인(또는 관리 PC에서
  `kubectl get etcdsnapshotfiles`) → 관리 PC에서 `make etcd-restore SNAPSHOT=<이름>` → `yes` → **1~2분 뒤 `make verify-k3s`로 확인**
  (플레이북 성공만 믿지 말 것. 복원된 etcd의 노드 상태가 이미 Ready라 kubelet 보고 전에도 통과할 수 있음)
  - etcd 스냅샷에는 볼륨 데이터(DB 파일)가 없다. 스냅샷 이후의 배포 변경은 ArgoCD(5단계 이후)가 Git 기준으로 되돌린다

### 관리 PC (Windows + WSL2)
- PowerShell: `wsl --update` → `wsl --install -d Ubuntu-24.04` → `wsl --set-default Ubuntu-24.04`
- Ubuntu: `bash scripts/bootstrap-workstation.sh` → PowerShell: `wsl --shutdown`
- `ssh-keygen -t ed25519` (passphrase 설정), `git config --global user.name/user.email` (GitHub 계정 이메일)
- repo 폴더에서 `make hooks`. 커밋은 항상 WSL에서 (Windows git에는 pre-commit 훅이 없음)
- age 키 복구: Bitwarden `homelab-sops-age` 메모의 키 파일 세 줄을 `~/.config/sops/age/keys.txt`에 저장 → `chmod 600`
  (화면에 출력하지 말 것. 백업할 때도 `clip.exe < ~/.config/sops/age/keys.txt`로 클립보드에 바로 복사)
- 미니 PC 구성: `make host-check`로 미리 보기 → `make host`로 적용. SSH 키 passphrase(agent에 1시간)와 미니 PC sudo 비밀번호를 입력
- 호스트 시크릿을 처음 만들 때만: `bash scripts/init-host-secrets.sh` (Bitwarden의 `homelab-k3s-backup` 키 입력, k3s 토큰은 자동 생성).
  이미 있으면 아무것도 하지 않음. 값 수정은 `sops ansible/inventory/host_vars/homelab/secrets.sops.yaml`
- 클러스터 age 키 복구: Bitwarden `homelab-cluster-age`의 키 파일을 `~/.config/sops/age/homelab-cluster.txt`에 저장 → `chmod 600`
  (관리자 키 `keys.txt`와 다른 파일. 클러스터가 `gitops/` 시크릿만 풀게 하는 키, ADR 0008)
- ArgoCD 첫 설치(재구축 때만): `make kubeconfig` → `make argocd-bootstrap`(SSO 코드 로그인) → `make verify-argocd`.
  이후 클러스터 변경은 Git PR로만
- ArgoCD 웹 UI: `make argocd-ui` → 출력된 주소를 Windows 브라우저에서 열기, 사용자 `admin`
  - 첫 로그인 비밀번호는 화면에 띄우지 않고 클립보드로:
    `kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d | clip.exe`
  - 로그인 → User Info에서 비밀번호 변경 → `argocd-initial-admin-secret` 삭제(공식 권장, ArgoCD가 관리하지 않는 Secret이라 Git 밖 예외)

### AWS
- 평소 로그인: Identity Center 액세스 포털(URL은 Bitwarden) → `june1`. root는 결제·계정 복구에만
- 관리 PC 처음 한 번: `aws configure sso`
  - SSO session name `homelab`, start URL은 포털 URL(끝 `/` 없이), SSO region `ap-northeast-2`, scopes 기본값
  - 역할 `homelab-tfstate`, client region `ap-northeast-2`, output `json`, profile name `homelab-tfstate`
  - 브라우저 승인이 안 되면 `aws configure sso --use-device-code`
- 평소: `aws sso login --profile homelab-tfstate`
- 버킷·백업용 IAM 사용자를 다시 만들 때: AWS 콘솔(서울) CloudShell에 `scripts/aws-bootstrap.sh` 업로드 → `sha256sum`으로 파일 확인 → `bash aws-bootstrap.sh check` → `apply`
  - Identity Center 권한 세트 `homelab-tfstate`·`homelab-terraform`은 콘솔에서 직접(인라인 정책은 apply 출력과 repo의 정책 파일).
    설명 칸은 영문만 받는다
- 밖의 관측(SSM 역할·하트비트 알람·SNS·Budgets): `make aws-plan` → `make aws-apply`. 처음 적용하면 SNS 구독 확인 메일의 링크를 눌러야 알람이 온다
  - 관리 PC 처음 한 번: SSO 프로필 `homelab-terraform`(session `homelab` 재사용)

### Tailscale ACL
- `make tailscale-plan` → `make tailscale-apply`(OAuth 클라이언트 ID·비밀값 입력). 콘솔에서 고치면 다음 apply가 되돌린다
  - OAuth 클라이언트는 정책 파일 쓰기 권한만

### Cloudflare
- 계정 2FA 필수. API 토큰(그 도메인만): Account Cloudflare Tunnel Edit / Zone Read / DNS Edit / Zone Settings Edit / Single Redirect Edit / Zone WAF Edit
- `make cloudflare-plan` → `make cloudflare-apply`(API 토큰 입력)
- Tunnel은 클러스터를 다시 만들어도 그대로 쓴다. **Tunnel을 새로 만들었을 때만** `make cloudflared-secret` → 바뀐 SOPS 파일 PR
- 공개 범위를 넓힐 때는 **막는 규칙을 먼저 적용하고 Ingress를 나중에 병합**한다. 급히 닫을 때는 Ingress PR을 Revert
- 공개 후 확인: `make verify-isolation`(공개한 파드에서 안쪽으로 못 가는지), `make verify-k3s`
- 콘솔에서만 바꾼 설정: Speed → Settings → Web analytics(RUM) **Disabled**(2026-12-31)

### GitHub
- homelab은 public이어야 한다(무료 요금제에서 main 보호·자동 병합을 쓰기 위해). 공개 전 `gitleaks git`으로 전체 히스토리 확인
- repo 설정·main 보호: `make github-plan` → 변경이 의도한 것뿐인지 확인 → `make github-apply` (PAT 입력, 화면에 안 보임)
  - PAT: Bitwarden `homelab-terraform-github-pat`. fine-grained, 대상 homelab만, 권한 Administration 쓰기, 기한 90일.
    만료되면 같은 조건으로 재발급 → Bitwarden 갱신
- 태그 갱신 GitHub App `june21621-tag-bump` (다시 만들 때)
  1. Settings → Developer settings → GitHub Apps → New: Webhook 끔, Repository 권한 Contents·Pull requests 쓰기
     (Metadata 읽기 자동), **Workflows 권한 주지 않음**, Only on this account
  2. Install App → Only select repositories → `homelab`만
  3. Credentials에서 private key 생성 → 각 앱 repo Settings → Environments → `tag-bump`의
     Environment secrets에 `TAG_BUMP_APP_CLIENT_ID`(Client ID, `Iv`로 시작), `TAG_BUMP_APP_PRIVATE_KEY`(.pem 전체) 등록
     → 받은 .pem 삭제. **repo 수준 시크릿에는 두지 않는다**(아무 브랜치 워크플로가 꺼낼 수 있다)
  4. `gitops/image-sources.yaml`의 `bot_login`이 `<slug>[bot]`과 같은지 확인
  - 개인키는 백업하지 않는다. 잃거나 새면 아래 "App 키 교체"
- App 키 교체: 새 키 생성 → 각 앱 repo environment 시크릿 교체 → 앱 repo의 마지막 main 빌드에서 bump job만 다시 실행해
  성공 확인 → App 페이지에서 옛 키 삭제
- 새 앱 repo 추가:
  1. Settings → Environments → New environment `tag-bump` → Deployment branches: Selected → Branch `main`
     (Required reviewers는 켜지 않는다. 자동 배포가 멈춘다) → 위 시크릿 2개
  2. ci.yaml은 재사용 워크플로를 `secrets: inherit`로 호출(빠지면 environment 시크릿도 못 읽는다)
  3. `gitops/apps/<앱>/` overlay는 처음부터 `newTag`·`digest` 두 줄 형식으로(사람 PR). `gitops/image-sources.yaml`에 앱 추가
  4. 첫 main 빌드 후 GHCR 패키지가 private로 생기므로 Packages → 패키지 → Package settings → Change visibility → Public
  5. `gitops/apps/<앱>/overlays/`에는 `prod`·`lab`만 둘 수 있고 자동으로 검사된다. CronJob처럼 허용하지 않은 종류나
     외부 통신이 필요하면 `scripts/check_rendered.py`에 허용과 검사를 먼저 추가한다(별도 PR)
  6. 공개하려면 `scripts/check_rendered.py`의 `PUBLIC_PATHS` 표에 주소와 경로를 추가한다. 밖에서 무엇을 할 수 있게 되는지 먼저 확인한다
- 비상: 보호 해제가 꼭 필요할 때. ruleset이 2개다(`main`, `bot-only-bump-branches`). 필요한 쪽만
  1. 로컬에서 `terraform/github/main.tf`의 그 ruleset `enforcement = "disabled"` → `make github-apply`
  2. 작업 → 곧바로 `"active"`로 되돌려 `make github-apply`
  3. 무엇을 왜 했는지 이 runbook에 기록. main.tf는 결국 `active`로 커밋돼 있어야 한다
- Actions 설정 중 fork PR 승인 범위는 provider가 지원하지 않아 콘솔에서만:
  Settings → Actions → General → `Require approval for all external contributors`

### Git 밖에 보관하는 비밀값 (Bitwarden, 값은 여기 적지 않음)
- AWS root 이메일·비밀번호 (MFA는 휴대폰 Google Authenticator — Bitwarden에 넣지 않음)
- AWS 액세스 포털 URL, `june1` 비밀번호
- `homelab-k3s-backup` 액세스 키 (2026-12-28 비활성화. AWS에서 키를 지운 뒤 이 항목도 삭제)
- Bitwarden 복구 코드 (종이, Bitwarden 밖)
- `homelab-sops-age`: age 개인키 (보안 메모, 2026-10-18 교체본). 이 키로 repo의 `*.sops.yaml`을 연다
  - k3s 토큰은 Bitwarden이 아니라 SOPS 파일(`host_vars/homelab/secrets.sops.yaml`)에만 있다
- `homelab-cluster-age`: 클러스터 전용 age 개인키 (ArgoCD KSOPS용, Terraform state에도 들어감)
- `homelab-terraform-github-pat`: Terraform GitHub용 PAT (90일)
- GitHub App 개인키는 보관하지 않는다(앱 repo 시크릿에만, 필요하면 재발급)

## 2. 수동 작업 기록

### 2026-10-05
- 절전 차단: `systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target` → 1단계 플레이북으로 이관 완료
- 루트 LV 확장 100G → 466G: `lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv` (일회성, 플레이북에 넣지 않음)
- Wi-Fi 제거: `/etc/netplan/50-cloud-init.yaml` → `/root/50-cloud-init.yaml.bak`,
  `/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg` 생성(`network: {config: disabled}`), `netplan try` → 1단계 플레이북으로 이관 완료
- WSL 공개키(`homelab-admin@wsl`)를 `authorized_keys`에 추가 → 1단계 플레이북으로 이관 완료
- 12:42~14:09 KST 유선(`enp3s0`, RTL8168h/r8169) 링크 끊김 → 강제 재부팅으로 복구
  - 원인 미확정: EEE는 꺼져 있었고 케이블·공유기는 건드리지 않음. 커널 오류 로그 없음
  - Wi-Fi를 제거해 둔 탓에 예비 경로가 없어 원격 접속이 통째로 끊겼음
- Wi-Fi 예비 경로 복구: `/root/50-cloud-init.yaml.bak`에서 Wi-Fi 부분만 꺼내
  `/etc/netplan/60-wifi-fallback.yaml`(0600, `route-metric: 600`) 생성 → `netplan try`
- NetworkManager·NetworkManager-wait-online·wpa_supplicant.service 비활성화:
  NetworkManager가 Wi-Fi 장치를 먼저 차지해 netplan의 Wi-Fi(`netplan-wpa-wlp2s0`)가 시작 실패하던 충돌 해소. 1단계 플레이북에도 반영
- 장애 전환 테스트 통과: 랜선 분리 시 기본 경로가 Wi-Fi로 전환되고 Tailscale로 재접속됨, 재연결 시 유선(metric 110)으로 복귀

### 2026-10-08
- Tailscale 관리 콘솔: 미니 PC(`kjt-home-server`) key expiry 끔
- Tailscale ACL: `tagOwners`에 `tag:server` → `autogroup:admin` 추가 (Definitions → Tags). Terraform 도입 후 이관 예정
- Tailscale 관리 콘솔: 미니 PC에 `tag:server` 부착 (Machines → Edit ACL tags)
- 외부망 확인: 개인 PC를 핫스팟에 연결, LAN 주소 ping 불가 확인 후 Tailscale로 SSH 접속 성공

### 2026-10-13 ~ 10-14 (3단계)
- AWS root: MFA 등록(Google Authenticator), root 액세스 키 없음 확인
- AWS Budgets: 월 $10 비용 예산(템플릿 기본 알림: 실제 85%·100%, 예상 100%)
- 계정 설정: 결제 정보에 대한 IAM 사용자·역할 액세스 활성화 (root로)
- IAM Identity Center: 서울 리전, 조직 인스턴스(AWS Organizations 활성화), 단일 리전, 로그인마다 MFA 요구
  - 사용자 `june1`, 권한 세트 `AdministratorAccess`(1시간)·`homelab-tfstate`(인라인 정책, 1시간) 할당
- CloudShell에서 `scripts/aws-bootstrap.sh apply`: 버킷 `june21621-homelab-tfstate`(이전 버전 90일)·`june21621-homelab-k3s-backup`(30일), IAM 사용자 `homelab-k3s-backup`(인라인 정책 `june21621-homelab-k3s-backup-rw`)
- `homelab-k3s-backup` 액세스 키 생성(설명 `mini-pc-etcd-restic`) → Bitwarden 저장, csv 다운로드 안 함
- 권한 확인(SSO 프로필 `homelab-tfstate`): tfstate 업로드·목록·삭제 성공 / backup 버킷 목록·전체 버킷 목록·버전 관리 변경 AccessDenied

### 날짜 미상 (이 기록 이전)
- Tailscale 설치 (100.124.153.34) → 2단계 플레이북으로 이관 완료

### 2026-10-18 ~ 10-20 (4단계: k3s)
- 사전 조회: k3s·Jenkins·Docker 흔적 없음. 관리 PC(Wi-Fi 192.168.35.187)에서 미니 PC LAN 주소로 통신 불가 —
  미니 PC 방화벽 로그에도 흔적 없음 → 공유기 무선 격리 추정. 관리는 Tailscale로
- age 키 생성 → Bitwarden `homelab-sops-age`. 같은 날 키 파일 출력이 작업 중 대화 기록에 노출되어 **교체**:
  새 키 생성 → `.sops.yaml` 공개키 교체 → `sops rotate --add-age <새> --rm-age <옛>`(데이터 키까지 새로) → keys.txt 교체 → Bitwarden 갱신.
  시크릿 파일은 커밋 전이었고 시크릿 값 자체는 바꾸지 않음
- Tailscale ACL(관리 콘솔 시각 편집기): ① `autogroup:member` → `tag:server`: `tcp:22`, `tcp:6443`, `icmp:*`
  ② `autogroup:member` → `autogroup:self`: 전부 ③ 기본 "All users and devices → 전부" 삭제(마지막에).
  이유: iptables `ts-input`이 ufw보다 먼저 tailscale0 트래픽을 전부 ACCEPT해서 ufw 규칙이 효과가 없었음(ADR 0004).
  결과: Tailscale 경유 10250·NodePort 차단, 22·6443·ping 허용, SSH 유지
- `kubectl delete pod default/dnstest`(확인 스크립트가 남긴 테스트 파드), `kubectl delete configmap default/drill-marker`(리허설 데이터) — 사용자 승인 후
- etcd 복원 리허설 2회: `docs/verification/2026-10-20-etcd-restore.md`

### 2026-11-02 ~ 11-13 (5단계: ArgoCD + Actions)
- 11-02 homelab public 전환(gitleaks 전체 히스토리 이상 없음). 커밋 이메일은 그대로 공개
- 11-02 클러스터 age 키 생성 → Bitwarden `homelab-cluster-age` → `make argocd-bootstrap`
- 11-02 ArgoCD admin 비밀번호 변경 후 `argocd-initial-admin-secret` 삭제 (사용자 승인)
- 11-03 portfolio repo 생성(public), 첫 빌드 후 GHCR `portfolio` 패키지 public 전환
- 11-09 GitHub App `june21621-tag-bump` 생성·homelab 설치, portfolio 시크릿 2개 등록
- 11-12 PAT 생성(90일, 2027-02-10 만료) → `make github-apply`: 자동 병합 허용, 병합 브랜치 자동 삭제,
  비밀값 스캔·push 차단, main ruleset(우회 없음)
- 11-12 portfolio 로컬 원격을 HTTPS → SSH로 변경(WSL에 HTTPS 자격 증명 없음)
- 11-13 거부 검증용 App 개인키 추가 생성 → `scripts/forge-bot-pr.sh` 실행 → WSL `shred -u`, GitHub에서 삭제.
  운영 키는 bump job 재실행으로 정상 확인 (`docs/verification/2026-11-13-tag-pr-guard.md`)

### 2026-11-13 ~ 11-16 (5단계 최종 리뷰 후 강화)
- 11-13·16 거부 재검증용 App 개인키 추가 생성 → 사용 후 WSL `shred -u`, GitHub에서 삭제 (2회)
- 11-16 `make github-apply`: ruleset `bot-only-bump-branches`, Actions SHA 고정 강제, 워크플로 권한 import
- 11-16 homelab fork PR 승인 범위 `all_external_contributors` (콘솔)
- 11-16 portfolio environment `tag-bump`(main만) 생성, 새 App 키를 environment 시크릿으로 등록,
  repo 시크릿 2개와 옛 App 키 삭제 (키 교체)
- 11-16 main에 모두 병합된 원격 사람 브랜치 11개 삭제(main에 없는 커밋 0개 확인 후)

### 2026-11-17 (6단계: 내부 모니터링)
- Discord: 개인 서버 생성 → 알림 채널 → 웹후크 생성. 휴대폰 앱에서 채널 알림 "모든 메시지"
- healthchecks.io: 무료 계정, check `homelab-watchdog`(Simple, Period 5분, Grace 10분, 알림은 가입 이메일. Discord 연동은 일부러 안 함)
- `bash scripts/init-monitoring-secrets.sh`로 `gitops/platform/monitoring/secrets.sops.yaml` 생성(URL 두 개 입력, 화면 미표시).
  Grafana 관리자 비밀번호는 스크립트가 만들어 클립보드로 넘김 → **처음엔 Bitwarden에 저장하지 않아**, 클러스터 Secret에서
  `kubectl ... get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d | clip.exe`로 다시 꺼내 Bitwarden `homelab-grafana-admin`에 저장
- **비상 조치(사용자 승인)**: ArgoCD controller가 OOM으로 자기 limits 1Gi 수정(PR 6-2b)을 적용하지 못하는 교착 →
  `kubectl -n argocd patch statefulset argocd-application-controller`로 Git과 같은 값(requests 384Mi / limits 1Gi) →
  옛 리비전 파드가 CrashLoopBackOff에 멈춰 `kubectl -n argocd delete pod argocd-application-controller-0` (14:55, 14:57 복구)
- 테스트 알림 `make alert-test CMD=fire`, 감시자 감시 `make alert-test CMD=silence-watchdog`(30분 silence, 자동 해제)
  — 결과는 `docs/verification/2026-11-17-monitoring-alerts.md`
- 참고: healthchecks.io 메일에는 집 공인 IP가 찍힌다. public repo 문서에 옮기지 않는다

### 2026-11-29 ~ 12-31 (7단계: 밖의 관측 + 공개)
- 11-29 Tailscale OAuth 클라이언트 생성(정책 파일 쓰기만) → ACL을 Terraform으로 이관
- 11-29 CloudShell에서 `aws-bootstrap.sh apply`: 권한 경계 `homelab-boundary` 생성. 콘솔에서 권한 세트 `homelab-terraform` 생성·할당
- 11-29 `make aws-apply` → SNS 구독 확인 → `make aws-register`
- 11-29 Tailscale이 스스로 1.104.6까지 올라가 있어 `make host` 실패 → 고정 버전을 맞추고 자동 업데이트 끔
- 12-11 유선 링크 끊김이 반복돼 랜선 교체(교체 뒤 `carrier_changes` 기준값 24)
- 12-16 하트비트·명령 통로 실험, 12-19 백업을 임시 자격 증명으로 전환, 12-28 장기 키 비활성화
- 12-25 도메인 `june21621.dev` 구매(Cloudflare Registrar), 계정 2FA, API 토큰 생성
- 12-28 `make cloudflare-apply`(8개), 12-31 차단 규칙 추가 → `make cloudflared-secret` → 병합(공개)
- 결과: `docs/verification/2026-12-31-external-observability.md`

### 2027-01-01 (7단계 최종 리뷰 후 수정)
- `make host`로 CloudWatch Agent 재적용·자격 증명 복사 실패 표시 반영(`changed=3`), 재실행 `changed=0`

## 3. 남은 수동 작업
- [ ] 2027-01-04 무렵: 콘솔에서 `homelab-k3s-backup` 액세스 키 삭제 → 정리 PR(SOPS 키 항목, `scripts/init-host-secrets.sh`, host_vars 주석)
- [ ] IAM 사용자 목록에 있는 다른 한 명의 이름·용도 확인
- [ ] 도메인 자동 갱신과 결제 수단 확인 (매년 12월)
- [ ] portfolio의 `/metrics`를 Ingress가 가리키지 않는 별도 포트로 옮기기 (지금은 경로 제한과 Cloudflare로 막음)
- [ ] 계획된 k3s 재시작 전 silence 넣기 검토 (재시작 뒤 `PrometheusOperatorListErrors` 오탐, 2026-12-19)
- [ ] 9단계 전원 차단 때 함께 확인: 하트비트 감지 시간, 오래 꺼졌다 켜져도 SSM 등록 유지, 임시 자격 증명으로 etcd 복원
- [ ] 공유기 DHCP 예약: `68:1d:ef:3f:d7:fe` → `192.168.35.235`
- [x] Tailscale 관리 콘솔에서 이 기기의 key expiry 끄기 (2026-10-08)
- [x] 7단계: Tailscale ACL(tagOwners, grants 2개)을 Terraform으로 이관하고 `tests` 추가 (2026-11-29)
- [ ] Wi-Fi 예비 경로 설정(비밀번호 포함)을 SOPS + Ansible로 옮기기 (SOPS 준비됨, 지금 가능)
- [x] 6단계: 유선 링크 끊김 알림 (`WiredLinkDown`·`WiredLinkFlapping` + promtool 테스트, 2026-11-17. 실제 케이블 분리는 9단계)
- [ ] 9단계 유선 케이블 분리 검증 때 확인: 수집 자체가 실패해 `WiredLinkDown` 대신 TargetDown·KubeletDown만 오는지.
  그렇다면 보조 조건(`absent_over_time`) 추가 (6단계 최종 리뷰, 검증 기록 "남은 것")
- [ ] 유선 LAN 기기에서 `make verify-k3s`로 LAN 쪽 포트(6443·80·443·10250·2379·2380) 차단 확인 (관리 PC는 무선 격리로 건너뜀)
- [ ] 서비스에 DB가 생기면 볼륨 데이터 백업(restic 등) 검토 — etcd 스냅샷에는 볼륨이 없음
- [ ] Google Authenticator 클라우드 백업 확인, 또는 AWS root에 두 번째 MFA 등록
- [x] 4단계: `homelab-k3s-backup` 키를 실제 업로드(etcd 스냅샷)로 검증 (2026-10-18 정기 스냅샷부터 S3 업로드, 2026-10-20 S3 사본으로 복원)
- [x] AWS 액세스 키 교체 주기 정하기 → 장기 키를 없애고 SSM 임시 자격 증명으로 대체 (2026-12-19)
- [ ] PAT `homelab-terraform-github-pat` 갱신 (2027-02-10 만료 전)
- [x] 6단계: Discord 웹훅을 `gitops/`에 SOPS로 (KSOPS 첫 실사용, 2026-11-17. 클러스터 키만으로 복호화 확인)
- [x] 6-4: API·etcd 히스토그램 drop — 7종 drop 후 절반만 줄어 원인 확인: k3s kubelet 주소가 API 서버·etcd 지표까지 내보내 중복 수집.
  kubelet 쪽 `(apiserver|etcd)_.+` drop 추가. 시계열 120,637 → 46,740(−61%), Prometheus 메모리 최대 550 → 398Mi (2026-11-19, 검증 기록 §7)
- [ ] (선택) 2026-11-26 무렵 Prometheus 디스크 재측정: 변경 전 블록이 보존 7일에서 빠진 뒤(변경 직후 506MiB)
- [ ] 앱 repo(커넥티드카 등)에서 PostSync 훅 스모크 테스트 추가 — 실패하면 `ArgoCDSyncFailed`로 Discord 알림
- [ ] Grafana에서 만든 대시보드는 재시작하면 사라짐(저장소 없음) → 오래 쓸 대시보드는 ConfigMap으로 Git에
- [x] (선택) Discord 알림 메시지를 짧은 한국어 템플릿으로 (`alertmanager.config.templates`, 2026-11-18)
- [ ] `monitoring` 앱을 일부러 없앨 때: finalizer가 없어 Application만 지워지고 리소스는 남는다. 남은 리소스와 prometheus-operator CRD를
  사용자 확인 후 정리(CRD를 지우면 모든 ServiceMonitor·PrometheusRule이 함께 사라짐)
- [ ] static-checks에 kubeconform(매니페스트 스키마)·Trivy(이미지 취약점) 추가 검토
- [ ] 앱 repo가 2개 이상이 되면: 재사용 워크플로를 버전 태그로 배포하고 Renovate로 앱 repo에 전파
