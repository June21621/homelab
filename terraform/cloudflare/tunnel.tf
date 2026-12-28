# 원격 관리형 Tunnel: 설정은 Cloudflare 쪽에 있고, cloudflared는 토큰 하나만 받는다(make cloudflared-secret → KSOPS).
# 토큰은 state에도 남는다(S3, SSE·퍼블릭 차단, SSO로만 읽힘 — 설계 §3.5). 클러스터를 지워도 Tunnel은 남는다
resource "cloudflare_zero_trust_tunnel_cloudflared" "homelab" {
  account_id = var.account_id
  name       = "homelab"
  config_src = "cloudflare"
}

# 규칙은 한 줄: 들어온 요청은 전부 Traefik으로. hostname을 두지 않아 이 한 줄이 마지막(기본) 규칙이 된다.
# Cloudflare 계정·토큰을 가진 사람이 여기를 argocd-server 등으로 바꾸면 Git 검사를 건너뛰므로,
# cloudflared NetworkPolicy가 클러스터 안에서 두 번째로 막는다(7-7)
resource "cloudflare_zero_trust_tunnel_cloudflared_config" "homelab" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.homelab.id

  config = {
    ingress = [{ service = local.traefik_url }]
  }
}

data "cloudflare_zero_trust_tunnel_cloudflared_token" "homelab" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.homelab.id
}
