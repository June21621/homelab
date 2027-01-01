# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2", "pyyaml==6.0.3"]
# ///
"""미니 PC의 Tailscale 주소를 한 곳(host_vars의 tailscale_ip)에만 적는지 검사.
OS를 다시 설치하면 주소가 바뀐다. 여러 곳에 적혀 있으면 k3s 인증서나 확인 스크립트가 옛 주소로 남는다.

사용: uv run --script scripts/test_host_address.py
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
HOST_VARS = ROOT / "ansible/inventory/host_vars/homelab/main.yml"


def load(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def test_address_written_once():
    address = load(HOST_VARS).get("tailscale_ip")
    assert address, "host_vars에 tailscale_ip 없음"
    files = [HOST_VARS, ROOT / "ansible/inventory/hosts.yml", ROOT / "scripts/verify-k3s.sh",
             *(ROOT / "ansible").glob("*.yml"), *(ROOT / "ansible/roles").rglob("*.*")]
    found = [f.name for f in files for _ in re.findall(re.escape(address), f.read_text(encoding="utf-8", errors="ignore"))]
    assert found == ["main.yml"], found


def test_everything_follows_tailscale_ip():
    assert load("ansible/inventory/hosts.yml")["all"]["hosts"]["homelab"]["ansible_host"] == "{{ tailscale_ip }}"
    assert "{{ tailscale_ip }}" in load(HOST_VARS)["k3s_tls_san"]


def test_wrong_address_stops_before_k3s():
    """새로 등록해 주소가 바뀌었으면 k3s 인증서를 만들기 전에 멈추고 새 주소를 알려 준다"""
    tasks = load("ansible/roles/tailscale/tasks/main.yml")
    names = [t["name"] for t in tasks]
    check = next(t for t in tasks if "tailscale_ip" in str(t.get("ansible.builtin.assert", {}).get("that")))
    assert names.index("Tailscale 등록") < names.index(check["name"])
    roles = [r if isinstance(r, str) else r["role"] for r in load("ansible/site.yml")[0]["roles"]]
    assert roles.index("tailscale") < roles.index("k3s")


@pytest.mark.parametrize("target", ["host", "host-check"])
def test_make_host_can_use_lan_address(target):
    """Tailscale이 없을 때(재구축 첫 실행)는 파일을 고치지 않고 ADDR로 LAN 주소를 준다"""
    def dry_run(*args):
        env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "ADDR")}
        return subprocess.run(["make", "-n", target, *args], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout
    assert "-e ansible_host=192.168.35.235 site.yml" in dry_run("ADDR=192.168.35.235")
    assert "ansible_host" not in dry_run()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
