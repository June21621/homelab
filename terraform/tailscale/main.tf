# Tailscale ACL(정책 파일 전체). 7단계 설계 §3.9, ADR 0004
# 이 리소스는 정책 파일 **전체**를 덮어쓴다. 2026-11-29 콘솔 정책을 그대로 옮기고 tests만 더했다.
# policy.json은 terraform test가 jsondecode로 읽도록 주석 없는 JSON이다. 각 항목의 뜻:
#   grants[0]  내 기기 → 미니 PC: SSH(22)·k3s API(6443)·ping만 (LAN은 ufw, Tailscale은 여기서 제한 — ufw를 거치지 않음)
#   grants[1]  같은 사용자의 기기끼리는 전부 허용 (개인 PC ↔ 휴대폰 등)
#   ssh        콘솔 시각 편집기의 기본 Tailscale SSH 규칙(자기 기기만, check 모드). 7-1에서는 지우지 않는다(설계 §3.9)
#   tagOwners  tag:server(24시간 서버, key expiry 꺼짐)는 관리자만 붙일 수 있다
#   tests      적용 전에 Tailscale 서버가 돌린다. 하나라도 틀리면 정책 전체가 거부된다
#              - 22·6443은 열려 있어야 한다(잠김 방지), 10250(kubelet)·80·443은 닫혀 있어야 한다
#              - 미니 PC(tag:server)가 털려도 사람 기기로 넘어가지 못한다
#              src의 June21621@github는 Tailscale 로그인 ID(GitHub 계정, 이미 공개된 이름)
resource "tailscale_acl" "this" {
  acl = file("${path.module}/policy.json")
}
