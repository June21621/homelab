# cloudflare 모듈 검사 (가짜 provider, 자격 증명 없이). 실행: terraform -chdir=terraform/cloudflare test
# 7단계 설계 §3.5(Tunnel·DNS)·§3.6(공개 주소와 거기서 할 수 있는 것)의 값을 고정한다.
# == 비교는 타입까지 같아야 참이라 list·set은 tolist·toset으로 맞춘다.
mock_provider "cloudflare" {
  mock_data "cloudflare_zone" {
    defaults = { zone_id = "0123456789abcdef0123456789abcdef" }
  }
  mock_resource "cloudflare_zero_trust_tunnel_cloudflared" {
    defaults = { id = "11111111-2222-3333-4444-555555555555" }
  }
}

variables {
  zone_name  = "example.com"
  account_id = "fedcba9876543210fedcba9876543210"
}

run "cloudflare" {
  command = apply

  # 원격 관리형 Tunnel: 규칙은 Cloudflare 쪽에 한 줄 "전부 Traefik으로". 어느 주소가 어느 앱인지는 앱의 Ingress(Git)가 정한다
  assert {
    condition     = cloudflare_zero_trust_tunnel_cloudflared.homelab.config_src == "cloudflare"
    error_message = "tunnel_remote_managed: config_src는 cloudflare(원격 관리형)"
  }
  assert {
    condition = (length(cloudflare_zero_trust_tunnel_cloudflared_config.homelab.config.ingress) == 1
      && cloudflare_zero_trust_tunnel_cloudflared_config.homelab.config.ingress[0].service == "http://traefik.kube-system.svc.cluster.local:80"
    && cloudflare_zero_trust_tunnel_cloudflared_config.homelab.config.ingress[0].hostname == null)
    error_message = "tunnel_single_rule_to_traefik: 규칙은 hostname 없는 한 줄, 대상은 Traefik"
  }

  # 레코드는 도메인과 www 두 개, 둘 다 Tunnel로·주황 구름(Tunnel은 프록시가 꺼지면 동작하지 않는다). 와일드카드 없음(8단계)
  assert {
    condition = (toset([for r in cloudflare_dns_record.tunnel : r.name]) == toset(["example.com", "www.example.com"])
      && alltrue([for r in cloudflare_dns_record.tunnel : r.proxied && r.type == "CNAME"
    && r.content == "11111111-2222-3333-4444-555555555555.cfargotunnel.com"]))
    error_message = "records_proxied: 도메인·www만, CNAME → <tunnel>.cfargotunnel.com, proxied"
  }

  # www → 도메인 301 (경로·쿼리 유지). Tunnel까지 가지 않는다
  assert {
    condition = (cloudflare_ruleset.redirect.phase == "http_request_dynamic_redirect"
      && length(cloudflare_ruleset.redirect.rules) == 1
      && cloudflare_ruleset.redirect.rules[0].action == "redirect"
      && cloudflare_ruleset.redirect.rules[0].expression == "(http.host eq \"www.example.com\")"
      && cloudflare_ruleset.redirect.rules[0].action_parameters.from_value.status_code == 301
      && cloudflare_ruleset.redirect.rules[0].action_parameters.from_value.preserve_query_string
    && cloudflare_ruleset.redirect.rules[0].action_parameters.from_value.target_url.expression == "concat(\"https://example.com\", http.request.uri.path)")
    error_message = "www_redirect_301: www.example.com → https://example.com + 원래 경로, 301, 쿼리 유지"
  }

  # /metrics(요청 경로별 횟수·지연 → 정찰에 쓰일 수 있음)를 모든 호스트에서 403. 대소문자·퍼센트 인코딩·//metrics 변형을 한 식으로
  assert {
    condition = (cloudflare_ruleset.waf.phase == "http_request_firewall_custom"
      && length(cloudflare_ruleset.waf.rules) == 2
      && cloudflare_ruleset.waf.rules[0].action == "block"
      && strcontains(cloudflare_ruleset.waf.rules[0].expression, "lower(url_decode(http.request.uri.path))")
      && strcontains(cloudflare_ruleset.waf.rules[0].expression, "contains \"/metrics\"")
    && !strcontains(cloudflare_ruleset.waf.rules[0].expression, "http.host"))
    error_message = "waf_blocks_metrics_variants: lower(url_decode(경로)) contains \"/metrics\" → block, 호스트 조건 없음"
  }

  # 보기(GET·HEAD)만. 글쓰기·전송 요청은 집까지 오기 전에 막는다
  assert {
    condition = (cloudflare_ruleset.waf.rules[1].action == "block"
    && cloudflare_ruleset.waf.rules[1].expression == "(not http.request.method in {\"GET\" \"HEAD\"})")
    error_message = "waf_read_only_methods: GET·HEAD가 아니면 모든 호스트에서 block"
  }

  # 항상 HTTPS, 최소 TLS 1.2
  assert {
    condition = (cloudflare_zone_setting.always_use_https.setting_id == "always_use_https"
      && cloudflare_zone_setting.always_use_https.value == "on"
      && cloudflare_zone_setting.min_tls_version.setting_id == "min_tls_version"
    && cloudflare_zone_setting.min_tls_version.value == "1.2")
    error_message = "zone_https_tls12: always_use_https on, min_tls_version 1.2"
  }

  # cloudflared에 넘길 토큰은 화면에 나오지 않게
  assert {
    condition     = output.tunnel_id == "11111111-2222-3333-4444-555555555555"
    error_message = "outputs: tunnel_id"
  }
}
