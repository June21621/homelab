# 콘솔에서 손으로 넣은 정책(2026-10-18)을 Terraform 관리로 가져온다.
# 덮어쓰기 옵션(overwrite_existing_content) 대신 import를 써서, 첫 plan에서 콘솔과 다른 점을 먼저 본다
import {
  to = tailscale_acl.this
  id = "acl"
}
