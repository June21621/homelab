# 7단계 설계: CloudWatch(밖의 관측) + Cloudflare Tunnel(공개) + Tailscale ACL Terraform 이관

- 작성일: 2026-11-19 (브레인스토밍 같은 날)
- 상태: 승인 (2026-11-23)
- 표기: **[사용자]** = 사용자가 정한 것, **[제안]** = 내가 정한 기본값(바꿔도 됨)
- 대조: 결정마다 `대조:` 줄에 CLAUDE.md·ADR 0001~0010·기존 gitops 앱과 부딪히는지 적는다 **[사용자 요청]**
- 상위 설계: `2026-10-18-direction-change-design.md` §5 "4단계"(지금의 7단계), CLAUDE.md "진행 단계 7"

## 1. 의도

이 단계가 끝나면 두 가지가 된다.

1. **노드가 통째로 죽어도 안다.** 클러스터 안의 감시(Prometheus·Alertmanager·Watchdog)는 노드가 꺼지면 함께 조용해진다.
   AWS CloudWatch가 호스트에서 오는 지표가 끊긴 것을 보고 이메일로 알린다. 호스트 인증은 장기 키 없이 SSM 하이브리드 활성화로 한다
2. **집 서버를 인바운드 포트 0으로 공개한다.** Cloudflare Tunnel은 미니 PC가 바깥으로 연결을 열고, 방문자 요청이 그 연결을 타고 들어온다.
   공유기 포트 개방이 없다

덤으로, 2026-10-18에 콘솔에서 손으로 넣은 Tailscale ACL을 Terraform으로 옮겨 "Git이 유일한 변경 경로"에 맞춘다.

취업 포트폴리오용이므로 **공개 주소마다 무엇이 가능한지(§3.6 표)**와 **안·밖 관측이 무엇을 나눠 맡는지(§3.3 표)**를 문서로 남기는 것이 동작만큼 중요하다.

### 목표
- Terraform 루트 모듈 3개 추가(state 키 분리): `aws-observability`, `cloudflare`, `tailscale`
- 호스트에 SSM Agent(하이브리드 등록) + CloudWatch Agent(버전 고정·서명 확인), Ansible 역할 `aws_observability`
- 하트비트 알람 → SNS 이메일, CloudWatch 전용 Budgets 월 $5
- cloudflared를 gitops 앱으로, portfolio **prod만** 공개(`<도메인>`, `www`는 apex로 리다이렉트)
- "Ingress = 공개"를 검사기로 강제: 관리 UI·lab·chaos가 켜진 앱에는 Ingress 금지
- Tailscale ACL + `tests`를 Terraform으로
- 실험: 백업 장기 키(`homelab-k3s-backup`)를 SSM 임시 자격 증명으로 대체할 수 있는지

### 비목표
- 정적 포트폴리오 S3+CloudFront 이전 — 9단계 뒤 **[사용자]**. 이 문서에는 구름 색 구분(§3.5)만 적는다
- 프리뷰 주소 규칙과 와일드카드 DNS — 8단계 **[사용자: 규칙은 8단계]** **[제안: 와일드카드 레코드도 8단계]**
- CloudWatch Logs 전송, Container Insights, 파드 단위 지표 — ADR 0010
- lab 공개, Cloudflare Access — 공개가 필요해지면 그때 검토 **[사용자]**
- GitHub → ArgoCD 웹훅 — ADR 0006 결과 절이 "7단계에서 검토"로 남겨 둔 것. 받으려면 `argocd-server`의 `/api/webhook`을 공개해야 해 "관리 UI 공개 금지"와 부딪힌다.
  지금처럼 폴링(약 3분)을 유지하고 ADR 0006에 결론을 적는다 **[제안, 리뷰 반영]**

### 반목표 (이렇게 되면 실패)
- 관리 UI(ArgoCD·Grafana·Prometheus·Alertmanager)나 chaos 엔드포인트가 인터넷에서 열린다
- 같은 장애에 Discord와 이메일이 둘 다 와서 하나를 무시하게 된다
- 공유기 포트를 열거나, 호스트에 장기 AWS 키를 **하나 더** 둔다
- 재구축 때 알람이 옛 인스턴스 ID를 바라봐 영원히 울리거나 영원히 조용하다
- CloudWatch 비용이 월 $5를 넘는다

## 2. 제약
- 메모리: 기반 컴포넌트 합계 4GB 안팎(ADR 0002). 지금 노드 전체 약 4.0GiB. cloudflared ~50Mi, 호스트 에이전트 ~150Mi(k3s 밖)
- 비용: CloudWatch 월 $5 이하(ADR 0010). Cloudflare는 무료 요금제
- 접근: Tailscale 경유 포트 제한은 ACL(ADR 0004). LAN은 ufw. 공개는 Tunnel만
- 변경 경로: 클러스터는 Git으로만(ADR 0006·0009). 외부 리소스는 Terraform. `terraform apply`·`make host`는 사용자가 실행
- 비밀값: SOPS+age(ADR 0003), 클러스터는 KSOPS + 클러스터 전용 키(ADR 0008). 화면·대화에 출력 금지
- Cloudflare 무료 인증서(Universal SSL)는 `<도메인>`과 `*.<도메인>` 한 단계까지만 → 공개 주소는 전부 한 단계 **[사용자]**

## 3. 결정 사항

### 3.1 Terraform 구조 **[제안]**

| 루트 모듈                         | state 키                               | 만드는 것                                              | 자격 증명                                           |
| ----------------------------- | ------------------------------------- | -------------------------------------------------- | ----------------------------------------------- |
| `terraform/aws-observability` | `aws-observability/terraform.tfstate` | IAM 역할, SSM 활성화, SNS 토픽·이메일 구독, 하트비트 알람, Budgets   | SSO 프로필 `homelab-terraform`(1시간)                |
| `terraform/cloudflare`        | `cloudflare/terraform.tfstate`        | Tunnel, Tunnel 설정(규칙 1줄), DNS, 리다이렉트·WAF 규칙, 영역 설정 | API 토큰, 실행 시 입력(`scripts/tf-cloudflare.sh`)     |
| `terraform/tailscale`         | `tailscale/terraform.tfstate`         | ACL 정책 파일(+`tests`)                                | OAuth 클라이언트, 실행 시 입력(`scripts/tf-tailscale.sh`) |

- backend는 기존과 같다(S3 `june21621-homelab-tfstate`, `use_lockfile = true`, profile `homelab-tfstate`). provider 버전은 `=`로 고정(2주 넘은 것)
- 토큰은 기존 `scripts/tf-github.sh`처럼 화면에 안 보이게 입력받아 환경 변수로만 넘긴다
- Make 대상: `aws-plan/apply`, `cloudflare-plan/apply`, `tailscale-plan/apply`
- **알림 이메일 주소**(SNS 구독·Budgets): 기존 계정 전체 $10 예산 알림과 **같은 주소** **[사용자]**. 사용자가 직접 SOPS 파일에 넣는다. public repo라 평문으로 커밋하지 않는다. `terraform/aws-observability/secrets.sops.yaml`에 SOPS로 두고
  Terraform이 sops provider로 읽는다. 재구축 때 입력할 것이 없다 **[제안]**. 주소는 state에도 남는다(§3.2와 같은 방식으로 수용)
  - 대조: ADR 0003(SOPS+age)과 일치. 관리 PC age 키로 복호화(클러스터 키는 `gitops/`만, ADR 0008) — `.sops.yaml` 규칙에 경로 추가
- 대조: ADR 0007·기존 `terraform/github`·`argocd-bootstrap`의 "대상별 루트 모듈 + state 키 분리"와 같음. 부딪힘 없음

### 3.2 호스트 인증: SSM 하이브리드 활성화 **[사용자: 범위] [제안: 세부]**

**동작.** Terraform이 IAM 역할(`homelab-ssm-hybrid`, 신뢰 주체 `ssm.amazonaws.com`)과 활성화(등록 1회, 만료 24시간)를 만든다.
Ansible이 그 활성화 코드로 SSM Agent를 등록하면 AWS가 호스트를 관리형 인스턴스(`mi-…`)로 받아들인다.
이후 에이전트가 **임시 자격 증명을 스스로 갱신**하고, CloudWatch Agent는 그 자격 증명 파일을 읽어 지표를 보낸다. 호스트에 장기 키가 생기지 않는다.

- 역할 신뢰 정책: `ssm.amazonaws.com` + `aws:SourceAccount` 조건(다른 계정이 이 역할을 쓰게 만드는 혼동 방지)
- 역할 정책 **[제안, 리뷰 반영]**: AWS 관리형 정책 대신 **인라인 최소 정책**을 먼저 시도한다
  - 넣는 것: 에이전트 등록·상태 보고(`ssm:UpdateInstanceInformation` 등 구현 때 확정), `cloudwatch:PutMetricData`(`cloudwatch:namespace` 조건으로 이 에이전트 네임스페이스만)
  - 빼는 것: `ec2messages:*`·`ssmmessages:*`(Run Command·세션 전달 통로), `ssm:GetParameter(s)`(Parameter Store 전체 읽기), 로그 쓰기
  - 실험(7-3): 이 정책으로 등록·자격 증명 갱신·지표 전송이 되는지, 그리고 **`SendCommand`를 보내면 호스트에 전달되지 않는지**를 확인해 검증 기록에 남긴다
  - 등록이 안 되면 관리형 `AmazonSSMManagedInstanceCore`로 물러나고, 아래 "보안 2"의 대가를 그대로 수용한다
- 활성화 코드 전달: `make aws-register`가 `terraform output -raw`로 읽어 **환경 변수로만** Ansible에 넘긴다. 화면·파일·SOPS에 남기지 않는다(한 번 쓰면 끝나는 값이라 SOPS에 둘 이유가 없음)
  - 호스트 쪽 노출도 막는다: 등록 태스크에 `no_log: true`. 코드는 명령줄 인자 대신 표준 입력이나 환경 변수로 넘겨 `ps`·journald에 남지 않게 한다(구현 때 `amazon-ssm-agent -register`가 받는 방식 확인)
- 활성화 만료: 활성화를 새로 만들 때만 정해지게 한다(`time_offset` 같은 리소스로, plan마다 바뀌지 않게). 재구축 때는 어차피 교체한다 **[제안]**
- **재구축은 명령 하나로** **[리뷰 반영]**: `make aws-register`가 상태를 보고 스스로 판단한다
  - 호스트 등록 파일이 있고 AWS에서 `Online`이면 → 아무것도 안 함(멱등)
  - 그 밖(OS 재설치, AWS에서 등록 해제됨, 등록 파일만 남음) → 호스트 등록 정보 지우기 → 활성화 교체(`terraform apply -replace`, 사용자가 확인) → 등록 → 옛 `mi-…` 등록 해제
  - 9단계 "OS 설치 + seed 이후 명령 하나"에서 이 대상이 `make up`의 한 단계가 된다
- 인스턴스 등급: standard(무료). Session Manager는 advanced 등급(유료)이 필요해 쓰지 않는다

**보안상 꼭 알아야 할 것.**
1. **활성화 코드는 Terraform state에 평문으로 남는다** **[사용자 요청으로 명시]**. state는 S3(SSE·퍼블릭 차단·HTTPS 강제)에 있고, SSO(MFA, 1시간)로만 읽힌다.
   코드는 등록 1회 또는 24시간 뒤 쓸모가 없어진다. 그래서 노출 창은 "만든 뒤 등록할 때까지"뿐이다. 등록 직후 `terraform plan`에서 활성화가 소진된 것을 확인한다
   - 대조: argocd-bootstrap state에 클러스터 age 키가 들어 있는 것(ADR 0009 맥락)과 같은 위험 수용 방식. 부딪힘 없음
2. **AWS에서 호스트로 들어오는 경로가 새로 생긴다.** `AmazonSSMManagedInstanceCore`가 붙은 관리형 인스턴스는 SSM Run Command를 받는다.
   즉 **AWS 계정에서 `ssm:SendCommand` 권한이 있는 사람은 미니 PC에서 root로 명령을 실행할 수 있다.** Tailscale ACL을 거치지 않는 경로다
   - 1차 완화: 위의 인라인 최소 정책으로 Run Command 전달 통로(`ec2messages`) 자체를 주지 않는다. 실험으로 확인한다
   - 그것이 안 될 때의 완화: `homelab-terraform` 권한 세트에는 `ssm:SendCommand`·`ssm:StartSession`·문서 생성 권한을 넣지 않는다. 사람 로그인은 MFA. CloudTrail 관리 이벤트(무료)에 `SendCommand`가 남는다
     - 그래도 **관리자 권한 세트를 가진 사람은 root로 명령을 보낼 수 있다**. 그때는 "AWS 관리자 = 미니 PC root"를 ADR 0011 **결정 절**에 대가로 적는다
   - 대조: ADR 0004("관리 접근은 Tailscale ACL로 제한")와 **충돌 가능** — ACL 밖의 관리 경로. ADR README 절차에 따라 ADR 0011 결정 절에 명시하고, ADR 0004에 "0011 참고" 한 줄을 단다
3. **임시 자격 증명이 root의 기본 프로필에 쓰일 수 있다**(에이전트 설정 `ShareCreds`, 기본값 확인 필요). 그러면 root로 도는 모든 프로세스가 하이브리드 역할을 쓴다.
   §3.10 실험이 성공해 백업 권한까지 붙으면 한 역할에 권한이 모인다. 실험 전에 파일 위치·프로필을 확인하고 대가를 ADR 0011에 적는다
4. **CloudWatch Agent는 root가 아닌 전용 사용자 `cwagent`로 돌린다** **[사용자, 2026-11-22]**. 설정을 바꾸지 않으면 root로 돈다(`agent.run_as_user`).
   지표 읽기·전송에는 root가 필요 없으므로, 에이전트에 구멍이 나도 공격자가 얻는 것이 root가 되지 않게 한다. SSM Agent는 공식적으로 root가 필요해 그대로 두고 위 "보안 2"의 IAM 권한으로 막는다
   - 구현 때 확인: SSM이 갱신하는 자격 증명 파일을 `cwagent`가 읽을 수 있게 하는 방법(파일 위치·권한, `common-config.toml`의 `shared_credential_file`). root 파일을 통째로 열어 주는 방식은 쓰지 않는다
   - 대조: CLAUDE.md "호스트 vs k3s 배치"(에이전트는 호스트)와 일치. 부딪힘 없음

**검토한 대안**

| 대안 | 버린 이유 |
|---|---|
| CloudWatch Agent용 IAM 사용자 장기 키 | 호스트 장기 키가 하나 더 늘어남(반목표) |
| IAM Roles Anywhere | 사설 CA·인증서 발급·갱신을 직접 운영해야 함. 단일 호스트에 과함 |
| SSM 없이 healthchecks.io 하트비트만 | 무료·단순하지만 이미 Watchdog이 쓰는 곳이라 "같은 감시자"가 됨. 노드 지표 장기 기록도 없음 |
| 관리도 SSM으로(Session Manager 접속, Ansible `aws_ssm` 연결, 등록 뒤 SSH 제거) **[사용자 요청으로 기록, 2026-11-22]** | 현업에서 SSH 대체로 흔하고, 열린 포트 없이 IAM 인증·기록이 남으며, 키를 둘 수 없는 기기(회사 노트북)에서 브라우저로 접속할 수 있는 장점이 있다. 버린 이유: 하이브리드 접속은 advanced 등급(서버당 월 약 $5, CloudWatch 예산 전부), 첫 등록은 결국 SSH가 필요, SSH와 함께 두면 관리 입구가 둘이 됨, SSH를 없애면 에이전트·AWS 장애 때 현장 접속 말고 길이 없음, AWS 계정 탈취 = 미니 PC root. 관리 입구는 Tailscale+SSH 하나로 둔다(ADR 0004) |

### 3.3 CloudWatch: 지표와 알람 — Prometheus와 역할 나누기 **[사용자: 중복 금지] [제안: 목록]**

**원칙: CloudWatch 알람은 "Prometheus가 알려 줄 수 없을 때"만 울린다.** 디스크·메모리·CPU 알림은 이미 kube-prometheus-stack 기본 규칙
(`NodeFilesystemAlmostOutOfSpace`·`NodeMemoryHighUtilization` 등, Discord)이 맡는다. 같은 알람을 CloudWatch에 또 만들면 같은 장애에 두 번 울린다.
그래서 설계 문서(2026-10-18)의 CPU·메모리·디스크 알람 3개는 **만들지 않는다**. 지표는 **장기 기록**(15개월 보존)용으로만 보낸다.
Prometheus는 보존이 7일이라 "지난달보다 메모리가 늘었나" 같은 질문에는 CloudWatch가 답한다.

| 장애 상황 | 누가 알리나 | 채널 | CloudWatch 알람 |
|---|---|---|---|
| 파드 OOM·재시작, ArgoCD 실패, 스냅샷 지연, 링크 끊김 | Prometheus 규칙 | Discord | 없음 |
| 디스크·메모리·CPU 높음(노드는 살아 있음) | Prometheus 기본 규칙 | Discord | **없음(중복 방지)** |
| k3s·Prometheus·Alertmanager만 죽음(호스트는 삶) | Watchdog 끊김 → healthchecks.io | 이메일 | 없음(호스트 지표는 계속 옴) |
| **호스트 전원 꺼짐·커널 멈춤·네트워크 단절** | CloudWatch 하트비트 | 이메일(SNS) | **하트비트 1개** |
| 노드 꺼짐 동시에 Watchdog도 끊김 | 둘 다 | 이메일 2통 | 같은 원인이지만 둘 다 이메일이라 놓치지 않음. 수용 |
| CloudWatch 비용 초과 | Budgets | 이메일 | (알람 아님) |

- 마지막 줄의 "이메일 2통"은 의도된 중복이다. 하나는 "알림 시스템이 죽었다", 하나는 "호스트가 죽었다"는 서로 다른 판단이고, 9단계 전원 차단 검증에서 두 감지 시간을 비교한다
- **하트비트 알람**: `mem_used_percent`의 SampleCount, 기간 60초, 평가 3회 중 3회, 임계 `< 1`, `TreatMissingData = breaching` → SNS. 해제(OK) 알림도 보낸다
- **차원은 `host=homelab` 하나로 고정**한다. 관리형 인스턴스 ID(`mi-…`)가 차원에 들어가면 재등록 때 바뀌어 알람이 옛 ID를 바라보게 된다(반목표).
  CloudWatch 알람은 차원 집합이 **정확히** 같아야 지표를 찾는다. 7-3에서 실제로 올라온 `mem_used_percent`의 차원 집합과 알람 차원이 같은지 확인한다(기본 차원이 무엇인지는 확인 필요)
- 지표(60초, 8개): `cpu_usage_active`, `mem_used_percent`, `swap_used_percent`, `disk_used_percent`(/), `disk_inodes_free`(/), `load1`(1분 부하), 유선 `enp3s0`의 `bytes_recv`·`bytes_sent`
  - CloudWatch는 "지표 이름 × 차원 조합"마다 1개로 센다. disk·net 지표는 `path`·`device`·`fstype`·`interface` 차원이 붙어 조합이 늘어나기 쉽다. 에이전트 설정 템플릿을 렌더링해 조합 수가 10개 이하인지 테스트로 확인한다(7-3)
- 로그: 보내지 않는다. 로그 그룹도 만들지 않는다. 나중에 보내면 retention 7~14일 **[CLAUDE.md]**
- 대조: ADR 0010("CloudWatch는 하트비트와 노드 지표 10개 이하") — **일치하고 더 좁힘**(알람 4 → 1). 2026-10-18 설계 §5의 "알람: CPU·메모리·루트 디스크"와는 **다름** → 승인되면 그 설계의 해당 줄에 "7단계 설계에서 하트비트만으로 변경" 주석. CLAUDE.md "외부 관측" 줄과 부딪힘 없음

### 3.4 월 비용 계산 **[사용자 요청]**

서울 리전 가격, 2026-11 기준. 구현 때 AWS 요금 페이지로 다시 확인한다(§6).

| 항목 | 사용량 | 무료 한도(상시) | 비용 |
|---|---|---|---|
| CloudWatch 사용자 지정 지표 | 최대 10개 | 10개 | $0 (한도 밖이면 개당 $0.30 → 최대 $3.00) |
| CloudWatch 알람(표준) | 1개 | 10개 | $0 (한도 밖이면 $0.10) |
| PutMetricData API | 60초 1회 묶음 → 월 약 4.4만 회 | 100만 회 | $0 |
| CloudWatch Logs | 0 | 5GB | $0 |
| SNS 이메일 | 알람 때만 | 1,000건 | $0 |
| SSM 하이브리드(standard) | 1대 | 1,000대 | $0 |
| AWS Budgets | 2개(기존 $10 + 새 $5) | 모니터링 예산 무료 | $0 |
| CloudTrail 관리 이벤트 | 기본 | 1개 추적 | $0 |
| **합계** | | | **$0, 무료 한도를 다른 곳에서 다 써도 최대 약 $3.1/월** |

- Cloudflare: Tunnel·DNS·리다이렉트·WAF 사용자 규칙(5개까지) 모두 무료 요금제. 도메인 등록비만 연 단위(원가)
- Budgets: CloudWatch 서비스 필터 월 $5, 실제 80%·예측 100%에서 이메일 **[제안]**. 기존 계정 전체 $10 예산은 그대로 **[사용자]**
- 대조: ADR 0010 비용 제약(월 $5)과 일치. 2026-10-18 설계의 "약 $3.4/월"은 무료 한도를 빼지 않은 값 → 이 표로 대체

### 3.5 Cloudflare Tunnel과 DNS **[사용자: A안] [제안: 세부]**

**동작.** 방문자 → Cloudflare 엣지(HTTPS 종료) → Tunnel(미니 PC가 바깥으로 연 연결) → cloudflared 파드 → Traefik(ClusterIP) → 앱 Service.
Tunnel 규칙은 **한 줄**이다: "들어온 요청은 전부 `http://traefik.kube-system.svc.cluster.local:80`으로". 어느 주소가 어느 앱으로 가는지는 **앱의 Ingress(Git)**가 정한다.

- Terraform이 Tunnel과 그 설정(원격 관리형)을 만든다. cloudflared는 **토큰 하나만** 받는다
- 토큰 → `gitops/platform/cloudflared/secrets.sops.yaml`(KSOPS). `make cloudflared-secret`이 `terraform output`을 SOPS 암호화로 바로 넘기고 화면에 찍지 않는다. 토큰은 cloudflare state에도 남는다(§3.2와 같은 방식으로 수용)
- **재구축**: Tunnel은 Cloudflare 쪽 리소스라 클러스터를 지워도 그대로다. 클러스터만 새로 만들면 같은 SOPS 토큰으로 다시 붙는다. Tunnel을 새로 만들 때만 토큰을 다시 암호화한다
- 영역 설정(Terraform): 항상 HTTPS, 최소 TLS 1.2
- **구름 색 구분** **[사용자]**
  - Tunnel로 가는 레코드는 **프록시 켬(주황 구름)**. Tunnel은 프록시가 꺼지면 동작하지 않는다
  - 9단계 뒤 정적 포트폴리오를 S3+CloudFront로 옮기면 **그 레코드만 DNS 전용(회색 구름)**. CloudFront가 TLS를 맡고 Cloudflare가 끼면 캐시·인증서가 이중이 된다
- 대조: ADR 0006(pull 배포)·CLAUDE.md "외부 노출: Tunnel(아웃바운드만), 인바운드 포트 없음"과 일치. 기억해 둔 2026-11-05 결정("S3+CloudFront를 7단계 AWS Terraform에 추가")은 **사용자가 9단계 뒤로 바꿈**(2026-11-19) → 반영 대기 항목 갱신

**검토한 대안** (A안을 고른 근거)

| 대안                                   | 버린 이유                                              |
| ------------------------------------ | -------------------------------------------------- |
| B. 로컬 관리형(설정 파일·자격 증명 JSON을 gitops에) | 라우팅을 Traefik과 두 곳에서 관리, 자격 증명이 더 큼, 대시보드에 설정이 안 보임 |
| 커뮤니티 Tunnel Ingress 컨트롤러             | 운영자 파드가 늘고, DNS를 클러스터가 만들어 "DNS는 Terraform" 원칙과 충돌 |
| CloudFront(원본=집 서버)                  | 원본이 바깥에서 접속 가능해야 해 공유기 포트 개방 필요 → 인바운드 0 원칙과 충돌    |
| Tailscale Funnel                     | 내 도메인·와일드카드 불가, 포트 제한                              |
| 공유기 포트 포워딩 + Let's Encrypt           | 인바운드 개방, 집 공인 IP 노출                                |

### 3.6 공개 주소와 거기서 할 수 있는 것 **[사용자: prod만, lab 비공개, www 리다이렉트]**

| 주소 | 구름 | 가는 곳 | 방문자가 할 수 있는 것 | 위험·대응 |
|---|---|---|---|---|
| `<도메인>` | 주황 | Tunnel → Traefik → portfolio prod | `GET /`(페이지), `/version`(커밋 SHA·파드 이름), `/healthz`·`/readyz` | SHA는 public repo라 이미 공개, 파드 이름은 내부 이름일 뿐 → 수용. chaos 없음(검사기가 prod에서 `CHAOS_ENABLED` 금지, 기존) |
| `<도메인>/metrics` | 주황 | (차단) | 없음 — Cloudflare WAF 사용자 규칙이 `starts_with(lower(경로), "/metrics")`를 모든 호스트에서 403 | 요청 경로별 횟수·지연이 보여 정찰에 쓰일 수 있음. 앱을 고치지 않고 엣지에서 막는다. 변형(`/metrics/`, `/METRICS`, `//metrics`, `%2Fmetrics`)을 7-7 확인에 넣는다. 근본 해법(지표를 Ingress가 안 가리키는 별도 포트로)은 portfolio repo 몫으로 runbook에 남긴다 **[제안, 리뷰 반영]** |
| `www.<도메인>` | 주황 | (Cloudflare 리다이렉트 규칙) | `https://<도메인>/경로?쿼리`로 301 이동만 | Tunnel까지 가지 않음 |
| 그 밖의 `*.<도메인>` | — | 레코드 없음(NXDOMAIN) | 없음 | 와일드카드는 8단계 프리뷰와 함께 만든다 **[제안]** |
| lab(`portfolio-lab`) | — | **공개 안 함** | — | `kubectl port-forward`(Tailscale 6443 경유)로만. chaos(`/chaos/memory` 최대 4GiB, `/chaos/crash`)가 켜져 있음 **[사용자]** |
| ArgoCD·Grafana·Prometheus·Alertmanager | — | **공개 안 함** | — | 지금처럼 `make argocd-ui` 등 포트포워딩 |
| Traefik 대시보드·k3s API·kubelet | — | 공개 안 함 | — | 대시보드 IngressRoute 없음을 검증 때 확인(알 수 없는 Host → 404) |

- **(2026-12-31 변경) 공개 범위를 더 좁혔다** **[사용자]**: 밖에서 열리는 경로는 `/`와 `/assets`뿐이고 `/version`·`/healthz`·`/readyz`는 404. GET·HEAD가 아닌 요청은 Cloudflare가 막는다. portfolio 파드에도 NetworkPolicy를 둔다(ADR 0012)
- **원칙: 이 클러스터에서 Ingress를 만드는 것 = 인터넷 공개** **[사용자]**. 와일드카드가 생기는 8단계부터는 Ingress의 Host만 맞으면 바로 공개된다
- Tunnel → Traefik 구간은 노드 안 평문 HTTP. 집 밖으로 나가는 구간은 Tunnel이 암호화
- **cloudflared NetworkPolicy는 필수** **[리뷰 반영]**: 들어오는 것 전부 거부, 나가는 것은 DNS·Traefik·Cloudflare(7844/tcp·udp, 443/tcp)만
  - 이유: Tunnel 규칙은 Cloudflare 쪽에 있어서, Cloudflare 계정이나 API 토큰을 가진 사람이 대시보드에서 규칙을 `argocd-server`·kube API·kubelet(10250)으로 바꾸면 Git 검사(§3.7)를 통째로 건너뛴다. NetworkPolicy는 그런 변경이 있어도 클러스터 안에서 막는 두 번째 벽이다
  - 7-7 확인: cloudflared 파드 네임스페이스에서 kube API·노드 IP:10250·`argocd-server`로 연결이 **거부**되는지 실측(k3s kube-router가 노드 IP로 나가는 연결까지 막는지 확인 필요. 못 막으면 그 한계를 ADR 0012에 적는다)
  - Cloudflare 계정 2FA 필수(사용자 준비), Terraform plan으로 drift 확인(재구축·단계 끝마다)
- 대조: portfolio lab의 `chaos-patch.yaml`(`CHAOS_ENABLED=true`, 메모리 256Mi)과 **관련 있음** → lab Ingress 금지로 해결. ADR 0004(Tailscale ACL은 80·443을 막음)와 부딪힘 없음 — 공개는 Tailscale이 아니라 Tunnel로 들어온다

### 3.7 "Ingress = 공개" 검사기 **[사용자: 관리 UI Ingress 금지] [제안: 범위]**

기존 `scripts/check_rendered.py`(렌더링 결과 검사, static-checks에서 실행)에 규칙을 더한다. TDD: `test_check_rendered.py`에 실패하는 경우를 먼저 쓴다.

- **공개 리소스로 보는 종류**: `Ingress`, Traefik `IngressRoute`·`IngressRouteTCP`·`IngressRouteUDP`, `Gateway`·`HTTPRoute`, `Service`의 `type: LoadBalancer`·`NodePort`
- `argocd`·`monitoring`·`cloudflared` 렌더링 결과: 공개 리소스가 하나라도 있으면 실패(Helm values로 `server.ingress.enabled` 등을 켜는 실수를 막음)
- 직접 만든 앱 overlay: chaos가 켜진 overlay(`CHAOS_ENABLED=true`)는 공개 리소스 금지. prod overlay는 `Ingress`만 허용
- 허용된 Ingress의 Host는 **정확히 `<도메인>`이거나 `<도메인>` 아래 한 단계 이름**이어야 하고 `*`를 쓸 수 없다(무료 인증서 범위, 오타 방지). 도메인은 검사기 설정 상수 하나
- `ingressClassName: traefik` 필수
- **검사 범위의 한계** **[리뷰 반영]**: Git에 있는 매니페스트의 렌더링 결과만 본다. 다음은 보지 못한다
  - 8단계 오퍼레이터가 실행 중에 만드는 Ingress → 8단계 설계에서 오퍼레이터 쪽 Host 검증(또는 Traefik 쪽 제한)을 반목표로 다룬다
  - Ansible이 관리하는 Traefik `HelmChartConfig` → 7-7 확인의 "알 수 없는 Host 404·대시보드 없음"으로 실측
  - Cloudflare 쪽 Tunnel 규칙 변경 → §3.6 NetworkPolicy
- 대조: 기존 `check_app(chaos)`의 "chaos는 lab에서만"과 같은 축이라 그 함수에 붙인다. 부딪힘 없음. ADR 0010의 "렌더 검사가 강제" 방식과 같다

### 3.8 cloudflared 배포 **[제안]**
- 앱 `cloudflared`(`gitops/platform/cloudflared/`, Kustomize + KSOPS), 이미지 `cloudflare/cloudflared` 버전 + digest 고정
- replicas 1(단일 노드). 업데이트는 `maxUnavailable: 0`·`maxSurge: 1`로 새 파드가 연결된 뒤 옛 파드 종료
- requests 32Mi/limits 128Mi(실측 후 조정), `readOnlyRootFilesystem`·`runAsNonRoot`, 지표 포트 → monitoring 앱의 ServiceMonitor
- Prometheus 규칙 `CloudflaredTunnelDown`(연결 수 0이 5분, **또는 지표 자체가 없음**(`absent`, 파드가 없을 때)) → Discord, promtool 테스트에 두 경우 모두 **[제안]**. 공개 사이트가 죽었는지는 Prometheus가 원인으로 알린다. CloudWatch 알람은 만들지 않는다(§3.3 원칙)
- 메모리 예산 표의 "cloudflared ~50Mi" 줄을 실측으로 갱신
- 대조: CLAUDE.md "모든 차트 requests/limits"·ADR 0008(KSOPS) 일치. ADR 0010 "ServiceMonitor는 monitoring 앱에" 일치

### 3.9 Tailscale ACL Terraform 이관 **[사용자: 범위]**
- 지금 콘솔 정책을 그대로 옮긴다: `tagOwners`(`tag:server` → `autogroup:admin`), grants 2개(member→tag:server `tcp:22`·`tcp:6443`·`icmp:*`, member→self 전부)
- `tests`: member → tag:server `22`·`6443` 허용, `10250`·`80`·`443` 거부. tag:server → 사람 기기 거부(ADR 0004 결과 절). **Tailscale이 적용 전에 tests를 돌려 실패하면 거부**하므로 실수로 ACL을 넓히는 변경이 막힌다
- 첫 적용은 기존 정책 **파일 전체**를 덮어쓴다. 그래서 먼저 콘솔 정책 전체(JSON)를 받아 Terraform으로 **그대로** 옮기고 `tests`만 더한다 **[제안]**
  - 문서에 없는 섹션(시각 편집기 기본 `ssh` 규칙, `nodeAttrs`, 옛 `acls` 등)이 있어도 7-1에서는 지우지 않는다. 필요한지는 따로 PR로 판단한다(접근 축소는 잠김 위험이 있어 한 번에 하나씩)
  - 확인: 옮긴 정책과 콘솔 정책의 diff가 `tests` 추가뿐인지(runbook)
- 적용 직후 기존 SSH 세션을 유지한 채 새 세션으로 접속 확인 + `make verify-k3s` **[CLAUDE.md 작업 규칙]**
- OAuth 클라이언트: 정책 파일 쓰기 권한만, Bitwarden 보관 **[사용자]**
- 대조: ADR 0004 결정("4단계에서 Terraform으로 옮기면서 tests")을 그대로 이행. runbook 남은 작업 항목 해소

### 3.10 실험: 백업 장기 키를 SSM 임시 자격 증명으로 **[사용자: 미정 사항]**
- 가설: SSM Agent가 임시 자격 증명을 root의 공유 자격 증명 파일에 쓴다. k3s는 `etcd-s3-access-key`를 비우면 기본 자격 증명 경로를 쓴다(→ 그 파일을 읽을 수 있음)
- 방법 **[제안]**
  - 권한은 **Terraform PR로** 붙이고, 실패하면 되돌리는 PR을 낸다(Git이 유일한 변경 경로). 콘솔에서 손으로 붙이지 않는다
  - 정기 스냅샷 설정(`config.yaml`의 키)은 건드리지 않는다. 그래서 실험 중에도 정기 스냅샷이 계속 돌고 스냅샷 지연 알림이 울리지 않는다
  - ① root로 `aws s3 cp`(키 없이, 공유 자격 증명 파일만)를 실행해 자격 증명이 통하는지 본다
  - ② 수동 스냅샷을 키를 비우는 명령줄 인자로 1회 실행한다(`k3s etcd-snapshot save --etcd-s3-access-key= …`, 정확한 인자는 구현 때 확인). S3에 올라가는지 본다
  - ③ 자격 증명 만료(1시간)를 넘긴 뒤 ②를 한 번 더 한다
- 성공하면 별도 PR로 진행한다
  - k3s 설정에서 키를 빼고, 하이브리드 역할에 백업 버킷 정책을 붙인다
  - `site.yml`에서 `aws_observability` 역할을 `k3s` **앞으로** 옮긴다. k3s와 `etcd-restore.yml`이 SSM 자격 증명에 기대게 되기 때문이다
  - `homelab-k3s-backup` 키를 비활성 → 일주일 정기 스냅샷 확인 → 삭제. 되돌아갈 길은 `scripts/aws-bootstrap.sh`로 사용자를 다시 만드는 것(장기 키를 예비로 남기지 않음)
  - 재구축 순서: OS → `terraform apply -replace`(활성화) → `make host`(SSM 등록 → k3s) → 복원. §3.2 재구축 줄과 runbook seed 절차에 쓴다
- 실패하면: 장기 키를 유지하고 교체 주기(1년)를 runbook에 정한다. 실험용 권한은 되돌린다
- 대조: CLAUDE.md 미정 사항 마지막 줄을 해소. ADR 0003(호스트 시크릿 SOPS)과 관련 있음 — 성공하면 SOPS에서 키 항목이 빠진다

### 3.11 AWS 권한 세트 `homelab-terraform` **[사용자: 콘솔 생성] [제안: 정책 내용]**
- 세션 1시간. 인라인 정책 JSON은 7-2 PR에 `docs/aws/homelab-terraform-policy.json`으로 두고 콘솔에 붙여 넣는다
- **허용 목록으로만** 쓴다 **[리뷰 반영]**. 이름 제한만으로는 권한 상승을 못 막는다
  (`homelab-x` 역할을 만들어 신뢰 주체를 자기로 두고 `AdministratorAccess`를 붙이면 관리자가 됨)
  - IAM 역할: `iam:CreateRole`은 **권한 경계(permissions boundary) 강제** 조건(`iam:PermissionsBoundary` = `homelab-boundary`)과 이름 `homelab-*`
  - `iam:PutRolePolicy`·`iam:AttachRolePolicy`: 대상 역할 `homelab-*`만, Attach는 `iam:PolicyARN` 조건으로 허용한 정책만(인라인 최소 정책이면 Attach 자체가 불필요)
  - 경계 정책 `homelab-boundary` 자체는 `scripts/aws-bootstrap.sh`(CloudShell, 사람이 실행)로 만들고 이 권한 세트로는 수정·삭제 못 하게 한다
  - `iam:PassRole`: `homelab-ssm-hybrid`만, `iam:PassedToService = ssm.amazonaws.com`
  - SSM: 활성화 생성·삭제·조회, 관리형 인스턴스 조회·등록 해제
  - SNS·CloudWatch 알람·Budgets: 이름 `homelab-*`만
- **넣지 않는 것**: `ssm:SendCommand`, `ssm:StartSession`, `ssm:CreateDocument`, IAM 사용자·액세스 키·정책(관리형) 생성, 경계 정책 수정, 위 목록 밖의 IAM 전부
- tfstate 접근은 기존 `homelab-tfstate` 프로필(backend)을 그대로 쓴다. 로그인 두 번은 `make` 대상이 처리
- 대조: CLAUDE.md "AWS 접근: SSO 프로필, 장기 키 없음"과 일치. §3.2의 Run Command 경로 완화와 연결

## 4. 진행 순서와 확인 기준 **[제안]**

도메인 구매를 기다리는 동안 AWS·Tailscale을 먼저 한다. PR마다 검사기·테스트를 먼저(TDD).

| PR | 내용 | 사용자 준비 | 확인 기준 |
|---|---|---|---|
| 7-1 | `terraform/tailscale` + tests | OAuth 클라이언트 | plan diff가 "내용 같음", tests 포함 적용, 새 SSH 세션·`make verify-k3s` 통과 |
| 7-2 | `terraform/aws-observability` + 권한 정책 JSON | 권한 세트 생성·할당, SSO 프로필, SNS 구독 확인 클릭 | Budgets 알림 설정 확인, SNS 구독 확인됨 |
| 7-3 | Ansible `aws_observability` + `make aws-register` | `make host` 실행 | 콘솔에 지표 도착(10개 이하), 재실행 changed=0, **에이전트 정지 → 하트비트 이메일**(감지 시간 기록), 재시작 → OK 이메일 |
| 7-4 | 백업 키 대체 실험(결과에 따라 PR 또는 기록만) | 실험 중 권한 적용 | §3.10 |
| 7-5 | 검사기 "Ingress = 공개" | — | 실패 사례 테스트 → 통과 |
| 7-6 | `terraform/cloudflare` | 도메인, API 토큰 | DNS·리다이렉트·WAF 규칙 plan 확인 |
| 7-7 | cloudflared 앱 + portfolio prod Ingress + ServiceMonitor·규칙 | 토큰 SOPS 암호화(`make cloudflared-secret`) | 외부망(핫스팟)에서 `https://<도메인>` 접속, `www` → 301, `/metrics` → 403, 알 수 없는 Host → 404, lab은 공개 안 됨, 공유기·ufw 인바운드 변경 0 |
| 7-8 | 문서: 검증 기록·ADR 2개·CLAUDE.md/runbook 변경안(승인 후) | 승인 | — |

- 검증 기록: `docs/verification/2026-11-xx-external-observability.md`(6단계 형식: 재현·기대·실제·감지/복구 시간)
- 최종 전체 리뷰: 새 서브에이전트

## 5. ADR
- **0011 호스트를 SSM 하이브리드 활성화로 인증한다** — 장기 키 없음, 대가: 활성화 코드가 state에, AWS 관리자 = 호스트 root(Run Command), 재설치 때 재활성화
- **0012 공개는 Cloudflare Tunnel로, Ingress = 공개** — 인바운드 0, CloudFront·Funnel·포트 포워딩과 비교, 구름 색 구분, 검사기
- ADR 0004에 "SSM 경로는 0011 참고", ADR 0006 결과 절에 웹훅 결론(폴링 유지), ADR 0010 결과 절 보완(CloudWatch 알람은 하트비트만)
- 9단계 전원 차단 검증에 추가: 오래 꺼졌다 켜져도 하이브리드 등록이 유지되고 자격 증명이 자동 갱신되는지

## 6. 구현자에게 맡기는 것
- provider·에이전트·cloudflared 버전(2주 넘은 것), CloudWatch Agent 서명 확인 방법(AWS 공개 GPG 키)
- 지표 최종 목록(10개 이하), `CloudWatchAgentServerPolicy`를 인라인 최소 정책으로 줄일지
- Cloudflare API 토큰에 더 필요한 권한(리다이렉트 규칙·WAF 사용자 규칙·영역 설정 편집) — 공식 문서로 확인해 사용자 준비 목록에 추가
- AWS 무료 한도·가격 재확인(§3.4)
- cloudflared 실측 메모리로 limits 조정

## 7. 사용자 준비 (필요한 시점에 안내)
1. Tailscale OAuth 클라이언트(정책 파일 쓰기만) — 7-1 전
2. IAM Identity Center 권한 세트 `homelab-terraform` + `aws configure sso --profile homelab-terraform` — 7-2 전. SNS 구독 확인 메일 클릭 — 7-2 적용 직후
3. 도메인(Cloudflare Registrar) — 7-6 전. 지금 사 두면 DNS 전파를 기다리지 않아도 됨
4. Cloudflare API 토큰(Custom, 그 도메인만): Account·Cloudflare Tunnel Edit, Zone·DNS Edit, Zone·Zone Read + §6에서 확인할 권한 — 7-6 전. Cloudflare 계정 2FA 켜기
5. 권한 경계 정책 `homelab-boundary` — `scripts/aws-bootstrap.sh` 갱신분을 CloudShell에서 실행, 7-2 전
