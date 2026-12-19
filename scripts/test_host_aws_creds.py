# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2", "pyyaml==6.0.3"]
# ///
"""호스트 AWS 자격 증명 검사 (7단계 설계 §3.10, 7-4b).
etcd S3 스냅샷·복원은 장기 키(homelab-k3s-backup) 대신 SSM 하이브리드 임시 자격 증명(/root/.aws/credentials)을 쓴다.

사용: uv run --script scripts/test_host_aws_creds.py
"""

import sys
from pathlib import Path

import pytest
import yaml

ANSIBLE = Path(__file__).resolve().parent.parent / "ansible"
CREDS_FILE = "/root/.aws/credentials"


def test_k3s_config_has_no_s3_keys():
    """config.yaml에 키가 있으면 k3s는 키를 먼저 쓴다(자격 증명 체인: 설정 키 → 파일 → IAM)"""
    text = (ANSIBLE / "roles/k3s/templates/config.yaml.j2").read_text(encoding="utf-8")
    for key in ("etcd-s3-access-key", "etcd-s3-secret-key", "etcd-s3-session-token"):
        assert not any(line.lstrip().startswith(key) for line in text.splitlines()), key


def test_aws_observability_runs_before_k3s():
    """백업·복원이 SSM 자격 증명에 기대므로 등록(aws_observability)이 k3s보다 먼저 (재구축 순서)"""
    play = yaml.safe_load((ANSIBLE / "site.yml").read_text(encoding="utf-8"))[0]
    names = [r if isinstance(r, str) else r["role"] for r in play["roles"]]
    assert names.index("aws_observability") < names.index("k3s")


def test_k3s_unit_points_to_ssm_credentials():
    unit = (ANSIBLE / "roles/k3s/templates/k3s.service.j2").read_text(encoding="utf-8")
    assert f"Environment=AWS_SHARED_CREDENTIALS_FILE={CREDS_FILE}" in unit


def test_restore_points_to_ssm_credentials():
    """복원(cluster-reset)도 config.yaml의 S3 설정으로 스냅샷을 받는다 → 같은 자격 증명 파일"""
    tasks = yaml.safe_load((ANSIBLE / "etcd-restore.yml").read_text(encoding="utf-8"))[0]["tasks"]
    reset = next(t for t in tasks if "--cluster-reset" in str(t.get("ansible.builtin.command", "")))
    assert (reset.get("environment") or {}).get("AWS_SHARED_CREDENTIALS_FILE") == CREDS_FILE


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
