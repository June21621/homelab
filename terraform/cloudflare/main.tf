# 공개: Cloudflare Tunnel(인바운드 포트 0) + DNS + 엣지 규칙. 7단계 설계 §3.5·§3.6, ADR 0012(7-8)
#   방문자 → Cloudflare 엣지(HTTPS·WAF·리다이렉트) → Tunnel → cloudflared 파드 → Traefik → 앱 Ingress
# 공개할 주소는 이 모듈이 아니라 앱의 Ingress(Git, scripts/check_rendered.py가 검사)가 정한다
data "cloudflare_zone" "this" {
  filter = { name = var.zone_name }
}

locals {
  zone_id = data.cloudflare_zone.this.zone_id
  # Tunnel의 유일한 규칙. 클러스터 안 Traefik(ClusterIP, 호스트 포트 없음)
  traefik_url = "http://traefik.kube-system.svc.cluster.local:80"
}
