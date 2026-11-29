# policy.json 검사 (가짜 provider, 자격 증명 없이). 실행: terraform -chdir=terraform/tailscale test
# 실제 적용 때는 Tailscale 서버가 policy.json 안의 tests를 다시 돌려, 하나라도 틀리면 정책 전체를 거부한다.
mock_provider "tailscale" {}

# imports.tf의 import는 가짜 provider로 할 수 없어 이 리소스만 가짜 값으로 바꾼다 (acl은 설정 파일 값 그대로)
override_resource {
  target = tailscale_acl.this
}

run "policy" {
  command = plan

  # 관리 PC → 미니 PC SSH·k3s API는 반드시 열려 있어야 한다 (잠김 방지)
  assert {
    condition = anytrue([for t in try(jsondecode(tailscale_acl.this.acl).tests, []) :
    contains(try(t.accept, []), "tag:server:22") && contains(try(t.accept, []), "tag:server:6443")])
    error_message = "tests_keep_ssh_and_api: tag:server:22·6443 accept 테스트가 없음"
  }

  # ACL이 넓어지면(kubelet·웹 포트 개방) 적용이 거부되게
  assert {
    condition = anytrue([for t in try(jsondecode(tailscale_acl.this.acl).tests, []) :
    length(setsubtract(["tag:server:10250", "tag:server:80", "tag:server:443"], try(t.deny, []))) == 0])
    error_message = "tests_deny_unlisted_ports: tag:server:10250·80·443 deny 테스트가 없음"
  }

  # 미니 PC가 털려도 사람 기기로 못 넘어가게 (ADR 0004 결과 절)
  assert {
    condition = anytrue([for t in try(jsondecode(tailscale_acl.this.acl).tests, []) :
    t.src == "tag:server" && length(try(t.deny, [])) > 0])
    error_message = "tests_server_cannot_reach_people: src tag:server인 deny 테스트가 없음"
  }

  # 7-1은 정책 내용을 바꾸지 않는다: grants는 2026-10-18 콘솔 정책 그대로 (설계 §3.9)
  assert {
    condition = jsondecode(tailscale_acl.this.acl).grants == [
      { src = ["autogroup:member"], dst = ["tag:server"], ip = ["tcp:22", "tcp:6443", "icmp:*"] },
      { src = ["autogroup:member"], dst = ["autogroup:self"], ip = ["*"] },
    ]
    error_message = "grants_unchanged: grants가 설계 §3.9 두 개와 다름"
  }
}
