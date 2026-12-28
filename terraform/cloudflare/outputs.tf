# scripts/cloudflared-secret.sh(7-7)가 terraform output -raw로 읽어 SOPS 암호화로 바로 넘긴다 (화면에 찍지 않음)
output "tunnel_token" {
  value     = data.cloudflare_zero_trust_tunnel_cloudflared_token.homelab.token
  sensitive = true
}

output "tunnel_id" {
  value = cloudflare_zero_trust_tunnel_cloudflared.homelab.id
}
