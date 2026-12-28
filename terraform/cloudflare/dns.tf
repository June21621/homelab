# 도메인과 www만. 둘 다 Tunnel로, 프록시 켬(주황 구름) — Tunnel은 프록시가 꺼지면 동작하지 않는다.
# www는 rules.tf의 리다이렉트가 Tunnel에 닿기 전에 처리하지만, 엣지 규칙이 돌려면 프록시된 레코드가 있어야 한다.
# 와일드카드(프리뷰 주소)는 8단계에서. 9단계 뒤 정적 포트폴리오를 CloudFront로 옮기면 도메인 레코드만 회색 구름으로
resource "cloudflare_dns_record" "tunnel" {
  for_each = toset([var.zone_name, "www.${var.zone_name}"])

  zone_id = local.zone_id
  name    = each.value
  type    = "CNAME"
  content = "${cloudflare_zero_trust_tunnel_cloudflared.homelab.id}.cfargotunnel.com"
  proxied = true
  ttl     = 1 # 프록시된 레코드는 자동(1)
  comment = "homelab Tunnel (Terraform terraform/cloudflare)"
}
