# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2", "pyyaml==6.0.3", "jsonschema==4.23.0"]
# ///
"""CloudWatch Agent 설정 검사 (7단계 설계 §3.3). 설정 파일만으로 보낼 지표 조합과 차원을 고정한다.

- 지표 조합(이름 × 차원 집합) 10개 이하 = CloudWatch 상시 무료 한도
- 차원: 모든 지표에 host=homelab(재등록 때 바뀌는 mi-… ID 대신). 하트비트 알람이 보는 mem_used_percent는
  host 하나뿐이어야 한다(알람은 차원 집합이 **정확히** 같아야 지표를 찾는다, terraform/aws-observability/alarm.tf)
- 에이전트 공식 스키마 통과 (testdata/cwagent-schema-*.json)
- cwagent 사용자로 실행, 로그 전송 없음

사용: uv run --script scripts/test_cwagent_config.py
"""

import json
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

ROLE = Path(__file__).resolve().parent.parent / "ansible/roles/aws_observability"
CONFIG = ROLE / "files/amazon-cloudwatch-agent.json"
SCHEMA = Path(__file__).resolve().parent / "testdata/cwagent-schema-1.300074.1.json"
HOST = {"host": "homelab"}
# 설계 §3.3 목록에서 load1은 뺐다(에이전트에 부하 평균 수집 항목이 없음, 원장 Ruling)
EXPECTED = {
    "cpu": {"usage_active"},
    "mem": {"used_percent"},
    "swap": {"used_percent"},
    "disk": {"used_percent", "inodes_free"},
    "net": {"bytes_recv", "bytes_sent"},
}


@pytest.fixture(scope="module")
def cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def measurements(section):
    """'cpu_usage_active'와 'usage_active' 두 표기를 모두 받는다"""
    return {m.split("_", 1)[1] if m.startswith(("cpu_", "mem_", "swap_", "disk_", "net_")) else m
            for m in section["measurement"]}


def test_expected_metrics_only(cfg):
    got = {name: measurements(sec) for name, sec in cfg["metrics"]["metrics_collected"].items()}
    assert got == EXPECTED


def test_metric_combinations_at_most_10(cfg):
    """조합 수 = 지표 × (경로·인터페이스 수). 원본 차원을 그대로 보내므로 묶기(aggregation)는 쓰지 않는다:
    기본 지표는 원본을 버릴 수 없어(drop_original_metrics 미지원) 묶으면 조합이 오히려 는다(12개)"""
    total = 0
    for sec in cfg["metrics"]["metrics_collected"].values():
        total += len(sec["measurement"]) * len(sec.get("resources", [None]))
    assert total <= 10
    assert "aggregation_dimensions" not in cfg["metrics"]


def test_schema_valid(cfg):
    """호스트의 fetch-config가 하는 첫 단계 검사와 같은 것 (2026-11-29 실패 재발 방지)"""
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    errors = [f"{'/'.join(map(str, e.path))}: {e.message}" for e in jsonschema.Draft7Validator(schema).iter_errors(cfg)]
    assert errors == []


def test_single_resource_per_device_metric(cfg):
    """여러 경로·인터페이스를 묶으면 값이 섞인다. 루트 파일 시스템과 유선 NIC 하나씩만"""
    mc = cfg["metrics"]["metrics_collected"]
    assert mc["disk"]["resources"] == ["/"]
    assert mc["net"]["resources"] == ["enp3s0"]
    assert mc["cpu"].get("totalcpu") is True and mc["cpu"].get("percpu") is False


def test_dimensions_host_only(cfg):
    m = cfg["metrics"]
    assert cfg["agent"]["omit_hostname"] is True, "기본 host(호스트 이름) 차원을 끈다"
    assert "append_dimensions" not in m, "전역 append_dimensions는 EC2 키(InstanceId 등)만 받는다"
    for name, sec in m["metrics_collected"].items():
        assert sec.get("append_dimensions") == HOST, name


def test_heartbeat_metric_has_host_dimension_only(cfg):
    """mem에는 에이전트가 붙이는 차원이 없다 → 보내지는 차원 집합 = append_dimensions = {host: homelab}"""
    mem = cfg["metrics"]["metrics_collected"]["mem"]
    assert set(mem) == {"measurement", "append_dimensions"}
    assert mem["append_dimensions"] == HOST


def test_runs_as_cwagent(cfg):
    assert cfg["agent"]["run_as_user"] == "cwagent"
    assert cfg["agent"]["metrics_collection_interval"] == 60


def test_no_logs_section(cfg):
    assert "logs" not in cfg


def test_region_file_next_to_credentials():
    """온프레미스 모드는 리전을 shared_credential_file과 **같은 폴더의 config**에서 읽는다
    (에이전트 소스 translator/util/sdkutil.go). 다른 곳(/root/.aws/config)에 두면 fetch-config가
    "credentials and region" 오류로 실패한다 (2026-11-29 첫 등록에서 실제로 실패)"""
    toml = (ROLE / "files/common-config.toml").read_text(encoding="utf-8")
    cred_file = next(line.split("=", 1)[1].strip().strip('"') for line in toml.splitlines()
                     if line.strip().startswith("shared_credential_file"))
    want = str(Path(cred_file).parent / "config")
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
    writers = [t for t in tasks for mod in ("ansible.builtin.copy", "ansible.builtin.blockinfile")
               if mod in t and (t[mod].get("dest") or t[mod].get("path")) == want]
    assert writers, f"{want}을 만드는 태스크가 없음"
    body = next(t[m].get("content") or t[m].get("block") for t in writers for m in t if m.startswith("ansible.builtin."))
    assert "[profile AmazonCloudWatchAgent]" in body and "region = {{ aws_region }}" in body


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
