# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2", "pyyaml==6.0.3"]
# ///
"""호스트 AWS 자격 증명 검사 (7단계 설계 §3.10, 7-4b).
etcd S3 스냅샷·복원은 장기 키(homelab-k3s-backup) 대신 SSM 하이브리드 임시 자격 증명(/root/.aws/credentials)을 쓴다.

사용: uv run --script scripts/test_host_aws_creds.py
"""

import configparser
import subprocess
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


ROLE = ANSIBLE / "roles/aws_observability"


def role_tasks():
    return yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))


def test_role_works_on_fresh_os():
    """blockinfile은 파일이 없으면 지울 것이 없어도 실패한다. 새 OS에는 /root/.aws/config가 없다"""
    for t in role_tasks():
        block = t.get("ansible.builtin.blockinfile")
        assert not (block and block["path"].startswith("/root/.aws/")), t["name"]


def test_cwagent_running_after_config_applied():
    """설정 적용(핸들러)을 먼저 끝내고 에이전트가 켜져 있는지 확인한다. 꺼진 채 성공으로 끝나지 않게"""
    tasks = role_tasks()
    start = next(i for i, t in enumerate(tasks)
                 if (t.get("ansible.builtin.systemd_service") or {}).get("name") == "amazon-cloudwatch-agent.service")
    assert tasks[start]["ansible.builtin.systemd_service"].get("state") == "started"
    assert tasks[start - 1].get("ansible.builtin.meta") == "flush_handlers"


def test_unapplied_config_is_retried():
    """적용이 중간에 실패하면 파일은 그대로라 알림(notify)이 다시 오지 않는다 → 적용 기록과 비교해 다시 적용"""
    checks = [t for t in role_tasks() if "applied.sha256" in str(t.get("ansible.builtin.command", ""))]
    assert checks and checks[0]["notify"] == "CloudWatch Agent 설정 적용"
    handlers = yaml.safe_load((ROLE / "handlers/main.yml").read_text(encoding="utf-8"))
    apply = next(h for h in handlers if h["name"] == "CloudWatch Agent 설정 적용")
    assert "applied.sha256" in apply.get("ansible.builtin.shell", "")


@pytest.mark.parametrize("script,code,restarted", [
    ("echo changed", 0, True), ("true", 0, False), ("echo 고장 >&2; exit 1", 1, False)])
def test_creds_service_reports_copy_failure(tmp_path, script, code, restarted):
    """복사가 실패하면 서비스도 실패로 남아야 systemctl에서 원인이 보인다"""
    unit = configparser.ConfigParser(interpolation=None)
    unit.optionxform = str
    unit.read(ROLE / "files/homelab-cwagent-creds.service", encoding="utf-8")
    line = unit["Service"]["ExecStart"]
    body = line.split("-c '", 1)[1].rsplit("'", 1)[0].replace("$$", "$")  # systemd에서 $$ = $
    copy, systemctl = tmp_path / "copy", tmp_path / "systemctl"
    copy.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    systemctl.write_text(f"#!/bin/sh\ntouch {tmp_path}/restarted\n")
    copy.chmod(0o755)
    systemctl.chmod(0o755)
    body = body.replace("/usr/local/sbin/homelab-cwagent-creds", str(copy))
    done = subprocess.run(["/bin/sh", "-c", body], env={"PATH": f"{tmp_path}:/usr/bin:/bin"}, capture_output=True)
    assert done.returncode == code
    assert (tmp_path / "restarted").exists() == restarted


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
