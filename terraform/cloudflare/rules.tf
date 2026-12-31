# 엣지 규칙. 요청이 집까지 오기 전에 Cloudflare에서 처리한다 (무료 요금제)

# www → 도메인 301, 경로·쿼리 유지
resource "cloudflare_ruleset" "redirect" {
  zone_id = local.zone_id
  name    = "homelab redirects"
  kind    = "zone"
  phase   = "http_request_dynamic_redirect"

  rules = [{
    description = "www → apex"
    action      = "redirect"
    expression  = "(http.host eq \"www.${var.zone_name}\")"
    action_parameters = {
      from_value = {
        status_code           = 301
        preserve_query_string = true
        target_url            = { expression = "concat(\"https://${var.zone_name}\", http.request.uri.path)" }
      }
    }
  }]
}

# /metrics 차단: portfolio가 Prometheus용으로 내놓는 경로(요청 경로별 횟수·지연 → 정찰에 쓰일 수 있음).
# 앱을 고치지 않고 엣지에서 막는다. 대소문자(/METRICS)·퍼센트 인코딩(/%6Detrics)·//metrics·/metrics/ 변형을 한 식으로.
# 모든 호스트에 적용. 근본 해법(지표를 Ingress가 가리키지 않는 별도 포트로)은 portfolio repo 몫(runbook)
resource "cloudflare_ruleset" "waf" {
  zone_id = local.zone_id
  name    = "homelab custom rules"
  kind    = "zone"
  phase   = "http_request_firewall_custom"

  rules = [{
    description = "block /metrics"
    action      = "block"
    expression  = "(lower(url_decode(http.request.uri.path)) contains \"/metrics\")"
    }, {
    # 지금 공개하는 것은 보기만 하는 화면이다. 글쓰기가 필요한 서비스를 열 때 그 주소만 예외로 둔다
    description = "read-only methods"
    action      = "block"
    expression  = "(not http.request.method in {\"GET\" \"HEAD\"})"
  }]
}

# 항상 HTTPS, 최소 TLS 1.2
resource "cloudflare_zone_setting" "always_use_https" {
  zone_id    = local.zone_id
  setting_id = "always_use_https"
  value      = "on"
}

resource "cloudflare_zone_setting" "min_tls_version" {
  zone_id    = local.zone_id
  setting_id = "min_tls_version"
  value      = "1.2"
}
