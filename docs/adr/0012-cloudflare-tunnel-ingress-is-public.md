# 0012. 공개는 Cloudflare Tunnel로 하고, "Ingress를 만든다 = 인터넷에 공개한다"로 본다

- 상태: 채택 (2026-12-31)

## 맥락

포트폴리오를 인터넷에 열어야 한다. 그런데 같은 노드에 ArgoCD, Grafana, k3s API, 장애 실험용 엔드포인트(lab의 `/chaos/*`)가 함께 있다.
집 네트워크라 공유기 포트를 열면 집 공인 IP가 드러나고, 스캔이 바로 들어온다.
한번 열린 것은 나중에 좁히기 어려우니 처음부터 최소로 열고 싶다.

## 결정

- **Cloudflare Tunnel.** 클러스터 안 cloudflared가 바깥으로 연결을 열고, 방문자 요청은 그 연결로 들어온다. 인바운드 포트는 0개다
- **Tunnel 규칙은 한 줄**(전부 Traefik으로)이다. 어느 주소가 어느 앱으로 가는지는 앱의 Ingress가 정한다.
  그래서 **Ingress를 만드는 것이 곧 공개**이고, 공개 여부가 Git PR 한 곳에서 보인다
- **검사기가 PR에서 막는다**(`scripts/check_rendered.py`·`check_gitops_tree.py`): 아는 것만 허용한다.
  - 열 수 있는 주소는 `PUBLIC_PATHS` 표에 적힌 도메인과 경로뿐이다. ArgoCD·모니터링·lab은 공개 리소스 금지
  - 앱은 정해진 종류의 리소스만 자기 네임스페이스에 만들고, 노드의 네트워크·포트·폴더를 쓰지 못한다
  - `gitops/root`에는 검사하는 폴더와 차트를 가리키는 Application만 둔다. 새 앱 폴더는 자동으로 검사한다
  - 실수를 막는 장치다. PR이 검사기 자체를 바꾸면 막지 못하므로 `scripts/check_*`가 바뀌는 PR은 사람이 본다
- **막는 벽은 세 겹**이고, 한 겹이 뚫려도 다음 겹이 남는다

| 벽 | 막는 것 |
|---|---|
| Cloudflare | `/metrics`와 그 변형, 보기(GET·HEAD)가 아닌 요청, HTTP(→ HTTPS) |
| Ingress | 첫 화면 `/`와 `/assets` 말고 전부. `/version`·상태 확인 주소는 밖에서 404 |
| NetworkPolicy | 공개한 파드에서 안쪽으로 가는 길. cloudflared는 DNS·Traefik·Cloudflare만, portfolio는 나가는 것 전부 막음 |

- NetworkPolicy가 필요한 이유: Tunnel 규칙은 Cloudflare 쪽에 있다. Cloudflare 계정이 뚫리면 규칙을 ArgoCD로 바꿔 Git 검사를 건너뛸 수 있다.
  그때도 클러스터 안에서 막힌다
- 관리 화면은 공개하지 않는다. 지금처럼 `make argocd-ui` 등 port-forward로만 연다

## 검토한 대안

| 대안 | 장점 | 버린 이유 |
|---|---|---|
| 공유기 포트 포워딩 + Let's Encrypt | 외부 서비스 의존 없음 | 인바운드 개방, 집 공인 IP 노출 |
| CloudFront(원본 = 집 서버) | AWS로 통일 | 원본이 밖에서 접속 가능해야 해 결국 포트를 열어야 함 |
| Tailscale Funnel | 이미 쓰는 도구 | 내 도메인과 와일드카드 불가 |
| Tunnel 설정을 gitops 파일로 | 규칙이 Git에 보임 | 주소 규칙을 Traefik과 두 곳에서 관리. 더 큰 자격 증명이 필요 |
| Tunnel용 Ingress 컨트롤러 | 앱마다 DNS까지 자동 | 파드가 늘고 DNS를 클러스터가 만들어 "DNS는 Terraform"과 충돌 |

## 결과

- 검증(`docs/verification/2026-12-31-external-observability.md`): 열린 주소만 200, 공개한 파드에서 안쪽 접속 시도 23개 판정 모두 기대와 같음
- **대가 1 — Cloudflare를 믿어야 한다.** HTTPS가 Cloudflare에서 풀리므로 Cloudflare는 내용을 볼 수 있고, HTML에 스크립트를 끼우기도 한다.
  Cloudflare가 멈추면 사이트도 멈춘다. 로그인이나 개인정보를 받는 서비스를 열 때 다시 검토한다
- **대가 2 — 집 인터넷·전원이 끊기면 사이트도 내려간다.** 정적 포트폴리오는 9단계 뒤 S3 + CloudFront로 옮길 계획이다.
  그때 그 주소만 Cloudflare 프록시를 끈다(회색 구름)
- **함정 1 — Kustomize `labels`(`includeSelectors`)는 NetworkPolicy의 출처 `matchLabels`까지 덮어쓴다.** Traefik을 허용한 규칙이 앱 자신을 허용하는 규칙으로 바뀌었다.
  출처는 `matchExpressions`로 쓰고, 렌더링 결과를 검사한다
- **함정 2 — ArgoCD는 외부 주소가 없는 Ingress를 계속 `Progressing`으로 본다.** `argocd-cm`에서 만들어지면 정상으로 판정하게 했다.
  대신 실제로 열리는지는 알려 주지 않으므로 `CloudflaredTunnelDown` 알림이 Tunnel 연결을 본다
- 8단계 프리뷰에서 와일드카드 주소를 만들면 Ingress만으로 바로 공개된다. 그때 검사기의 허용 주소를 함께 정한다
