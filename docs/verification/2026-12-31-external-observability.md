# 검증: 밖의 관측(CloudWatch)과 공개(Cloudflare Tunnel)

- 날짜: 2026-11-29 ~ 2026-12-31 (시각은 KST)
- 대상: SSM 하이브리드 등록, CloudWatch Agent → 하트비트 알람 → 이메일, etcd 백업의 임시 자격 증명, Cloudflare Tunnel로 공개한 `june21621.dev`
- 관련: 설계 `docs/superpowers/specs/2026-11-19-step7-external-observability-tunnel-design.md`, ADR 0011·0012,
  `make aws-register`, `make verify-isolation`, `make verify-k3s`
- PR: homelab #44~#58, portfolio #5

## 목적

1. **노드가 통째로 죽어도 사람이 안다.** 클러스터 안의 감시(Prometheus)는 노드와 함께 죽는다
2. **공개한 것만 보이고, 공개한 파드가 뚫려도 안쪽으로 번지지 않는다.** "막는 설정을 넣었다"가 아니라 실제로 접속해 본다

## 1. 하트비트: 에이전트가 멈추면 이메일이 온다

- 재현: 미니 PC에서 CloudWatch Agent 정지(노드가 죽은 상황을 흉내) → 이메일 확인 → 다시 시작
- 기대: 60초 × 3번 결측이므로 3~5분 안에 ALARM

| 시각 (12-16) | 일어난 일 |
|---|---|
| 21:25:32 | 에이전트 정지 |
| **21:34** | **ALARM 이메일** — 감지 약 8분 30초 |
| 21:37:10 | 에이전트 시작 |
| **21:39:37** | OK 전환, 이메일 21:39 — 복구 약 2분 30초 |

- **기대보다 늦었다.** 원인 추정: CloudWatch는 늦게 도착하는 데이터를 기다린 뒤에야 결측으로 판단하고, 정지 시각이 1분 구간의 중간이었다.
  healthchecks.io(약 15분)보다는 빠르다. 값을 더 줄이면 순간적인 끊김에도 이메일이 와서 그대로 뒀다
- 지표는 7개(CPU, 메모리, 스왑, 디스크 사용률·inode, 네트워크 송신·수신)로 무료 한도 10개 안. 계획의 load1은 에이전트에 수집 항목이 없어 뺐다
- 실제 전원 차단은 9단계에서 한다

## 2. AWS에서 미니 PC로 명령을 보낼 수 없다

SSM에 등록하면 보통 AWS에서 root로 명령을 보낼 수 있다(Run Command). Tailscale ACL을 거치지 않는 관리 입구라서 막았다(ADR 0011).

- 재현: CloudShell(관리자 권한)에서 `send-command`로 `echo` 전송
- 기대: 미니 PC가 받아 가지 못한다
- 실제: 2~3분 뒤에도 `Pending / Delayed` → 취소. 같은 때 등록 상태는 Online, 지표 전송은 정상 ✅

## 3. 백업에서 장기 키 없애기

k3s의 etcd 스냅샷 업로드를 IAM 사용자 장기 키에서 SSM 임시 자격 증명(약 30분마다 교체)으로 바꿨다.

| 날짜 | 확인 |
|---|---|
| 12-19 21:06 | k3s 설정에서 키 제거 → 수동 스냅샷이 S3에 올라감 ✅ |
| 12-27 18시 ~ 12-28 18시 | 6시간마다 정기 스냅샷 5개 모두 S3에 있음 ✅ |
| 12-28 | 장기 키 **비활성화** |
| 12-31 06·12·18시 | 비활성화 뒤 정기 스냅샷도 S3에 있음 ✅ |

- 임시 자격 증명으로 **복원**하는 것은 아직 해 보지 않았다(플레이북에는 반영). 9단계 재구축에서 확인한다

## 4. 공개: 열린 것과 막힌 것

막는 규칙(Cloudflare)을 먼저 적용하고, 그다음 공개(Ingress 병합)했다. 12-31 19:13:51 병합 → 19:19:20 공개.
공유기 포트는 열지 않았고, 휴대폰 데이터(집 밖 인터넷)로도 열리는 것을 확인했다.

| 바깥에서 보낸 요청 | 결과 |
|---|---|
| `/`, 화면이 쓰는 `/assets/*` 파일 22개 | 200 |
| `http://`, `www.` (경로·쿼리 포함) | 301 → `https://june21621.dev/…` |
| `/version`, `/healthz`, `/readyz`, `/assets/`(폴더 목록), 없는 경로 | 404 |
| `/assets/../version`, `/assets/%2e%2e/app.py`, `//version`, `/%2Fversion` | 404 |
| `/metrics`, `/METRICS`, `//metrics`, `/%6Detrics`, `/assets/../metrics` | 403 (Cloudflare) |
| POST, PUT, DELETE, PATCH, OPTIONS | 403 (Cloudflare) |
| `argocd.`, `grafana.`, `lab.`, `traefik.` | 주소 없음 |
| Host 헤더를 `argocd-server.argocd`로 위조 | 403 |

- 공개 뒤 `make verify-k3s`: 11개 통과(호스트 포트 노출 없음, Tailscale 80·443·10250 닫힘). LAN 포트 1건은 관리 PC에서 닿지 않아 SKIP

## 5. 공개한 파드가 갈 수 있는 곳

공개한 앱이나 Cloudflare 계정이 뚫렸다고 가정하고, 그 파드의 네트워크 안에서 직접 접속을 시도했다(`make verify-isolation`).
"호스트에서는 되는데 파드에서는 안 됨"일 때만 막힌 것으로 친다. 대상이 꺼져 있어 안 되는 것과 구분하기 위해서다.

| 가려는 곳 | cloudflared | portfolio |
|---|---|---|
| k3s API(서비스 주소·노드 주소), kubelet | 막힘 | 막힘 |
| 미니 PC SSH(LAN·Tailscale) | 막힘 | 막힘 |
| ArgoCD, Grafana, Traefik 대시보드 포트 | 막힘 | 막힘 |
| Traefik 80, 클러스터 DNS | 허용(필요) | 막힘 |
| 인터넷 443 | 허용(필요) | 막힘 |
| portfolio lab 직접 접속 | 막힘 | 시험 안 함 |

23개 모두 통과(2026-12-31). k3s의 kube-router는 노드 주소로 나가는 연결도 막는다.

## 6. 배포 흐름 재확인

디자인 병합(portfolio #5) 21:14:28 → 이미지 빌드 1분 19초 → 태그 PR 자동 병합 21:17:31 → 새 파드 21:20:20 무렵.
**약 6분, 사람 개입 0.**

## 7. 그 밖의 확인

| 대상 | 확인한 것 |
|---|---|
| Tailscale ACL을 Terraform으로 이관 (11-29) | 기존 규칙을 가져온 뒤 허용·차단 테스트를 붙여 적용. 새 SSH 세션 접속, 6443 열림, 80·443·10250 닫힘 ✅ |
| 비용 알림 (11-29) | CloudWatch 월 $5 예산에 실제 80%·예측 100% 알림이 설정됨. SNS 구독 확인됨 ✅ |
| 재실행 (12-16) | `make host`를 다시 돌리면 새로 바꾼 설정 말고는 changed 0 ✅ |
| 메모리 (12-31) | cloudflared 18Mi, portfolio 37Mi (각 limit 128Mi) |

## 8. 도중에 발견한 문제

| 발견 | 원인 | 고친 것 |
|---|---|---|
| CloudWatch Agent가 리전을 못 찾음 | 리전을 `/root/.aws/config`가 아니라 자격 증명 파일 **옆의** `config`에서 읽음 | 파일 위치 수정 + 회귀 테스트 |
| 에이전트가 설정을 거부 | `drop_original_metrics`는 기본 지표에서 지원하지 않음 | 공식 스키마로 PR에서 검사 |
| `terraform plan`에 옛 활성화 코드가 평문으로 찍힘 | provider가 비밀값으로 표시하지 않음(그 코드는 같은 apply에서 삭제돼 무효) | 출력 가리기 `scripts/mask-secrets.sh` |
| `make host`가 Tailscale에서 실패 | Tailscale이 스스로 업데이트해 Git의 고정 버전과 어긋나 있었음 | 고정 버전 갱신, 자동 업데이트 끔 |
| healthchecks.io 핑이 한 번 실패했는데 Discord 알림이 4개 옴 | 차트 기본 규칙 2개가 같은 실패를 warning·critical로 알림 | 두 규칙을 끄고, Discord 전송이 계속 실패할 때만 알림 |
| CI에서만 테스트 실패 | 검사기 테스트가 repo 전체의 테스트를 함께 모으고 있었음 | 검사기 폴더에서만 실행 |
| 공개할 앱에 NetworkPolicy가 없었음 | 설계에서 cloudflared만 챙김 | 병합 전에 추가, 검사기가 강제 |
| 그 NetworkPolicy가 Traefik까지 막을 뻔함 | Kustomize `labels`가 출처의 `matchLabels`까지 앱 이름으로 덮어씀 | `matchExpressions`로 변경, 렌더링 검사 추가 |
| 공개 뒤 ArgoCD가 계속 `Progressing` | 기본 판정이 Ingress의 외부 주소를 기다리는데 Tunnel에는 없음 | `argocd-cm`에 판정 추가 |

## 남은 것

- Cloudflare가 방문 통계 스크립트를 자동으로 끼운다(외부 요청 1개). 콘솔에서 껐지만 다음 날(2027-01-01 13:59)에도 들어왔다. 계속되면 앱에서 CSP로 막는다
- 실제로 울려 보지 않은 알림: `CloudflaredTunnelDown`(promtool 테스트만 통과), 비용 알림 이메일(설정만 확인)
- k3s를 재시작하면 `PrometheusOperatorListErrors`가 잘못 울릴 수 있다(12-19). 계획된 재시작 전에 잠시 끄는 것을 검토한다
- 9단계: 실제 전원 차단에서 감지 시간, 오래 꺼졌다 켜져도 SSM 등록이 유지되는지, 임시 자격 증명으로 복원
