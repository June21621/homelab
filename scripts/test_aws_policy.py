# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2"]
# ///
"""AWS 정책 검사: 권한 세트 homelab-terraform(docs/aws/) + 권한 경계 homelab-boundary(aws-bootstrap.sh).
7단계 설계 §3.11. 이름 제한만으로는 권한 상승을 못 막으므로 허용 목록과 경계를 고정한다.

사용: uv run --script scripts/test_aws_policy.py
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PERMISSION_SET = ROOT / "docs/aws/homelab-terraform-policy.json"
BOUNDARY_ARN = "arn:aws:iam::*:policy/homelab-boundary"
# iam:PermissionsBoundary는 ARN 타입 조건 키라 ArnLike로 비교한다 (IAM Access Analyzer 경고, 2026-11-29)


def allows(policy):
    """Allow 문장마다 (Action 목록, 문장)"""
    for s in policy["Statement"]:
        if s["Effect"] == "Allow":
            acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
            yield acts, s


def all_actions(policy):
    return [a for acts, _ in allows(policy) for a in acts]


@pytest.fixture(scope="module")
def perm():
    return json.loads(PERMISSION_SET.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def boundary():
    out = subprocess.run(["bash", str(ROOT / "scripts/aws-bootstrap.sh"), "print-boundary"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_no_command_channel(perm):
    """사람(Terraform) 권한으로 미니 PC에 명령을 보내거나 세션을 열 수 없다"""
    bad = {"ssm:SendCommand", "ssm:StartSession", "ssm:CreateDocument", "ssm:*"}
    assert bad.isdisjoint(all_actions(perm))


def test_create_role_requires_boundary(perm):
    stmts = [s for acts, s in allows(perm) if "iam:CreateRole" in acts]
    assert stmts, "iam:CreateRole 문장 없음"
    for s in stmts:
        assert s["Resource"] == "arn:aws:iam::*:role/homelab-*"
        assert s["Condition"]["ArnLike"]["iam:PermissionsBoundary"] == BOUNDARY_ARN


def test_role_policy_write_requires_boundary(perm):
    """경계 없는 homelab-* 역할에 인라인 정책을 붙여 경계를 피하는 길을 막는다"""
    for acts, s in allows(perm):
        if {"iam:PutRolePolicy", "iam:AttachRolePolicy"} & set(acts):
            assert s["Condition"]["ArnLike"]["iam:PermissionsBoundary"] == BOUNDARY_ARN


def test_cannot_remove_or_change_boundary(perm):
    acts = set(all_actions(perm))
    assert {"iam:DeleteRolePermissionsBoundary", "iam:PutRolePermissionsBoundary"}.isdisjoint(acts)
    assert {"iam:CreatePolicy", "iam:CreatePolicyVersion", "iam:DeletePolicy",
            "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion"}.isdisjoint(acts)


def test_passrole_scoped(perm):
    stmts = [s for acts, s in allows(perm) if "iam:PassRole" in acts]
    assert stmts
    for s in stmts:
        assert s["Resource"] == "arn:aws:iam::*:role/homelab-ssm-hybrid"
        assert s["Condition"]["StringEquals"]["iam:PassedToService"] == "ssm.amazonaws.com"


def test_no_iam_users_or_keys(perm):
    acts = set(all_actions(perm))
    assert {"iam:CreateUser", "iam:CreateAccessKey", "iam:CreateLoginProfile", "iam:AttachUserPolicy"}.isdisjoint(acts)


def test_no_wildcard_actions(perm):
    for a in all_actions(perm):
        assert a != "*" and not a.endswith(":*"), a


def test_boundary_has_no_command_channel(boundary):
    """관리형 정책으로 물러나도 경계가 Run Command·세션·State Manager(GetDocument로 작업을 받음) 통로를 막는다(경계를 바꾸려면 CloudShell에서 사람이)"""
    for a in all_actions(boundary):
        assert not a.startswith(("ec2messages:", "ssmmessages:", "ssm:GetParameter", "ssm:GetDocument", "iam:")), a
        assert a != "*" and not a.endswith(":*"), a


def test_boundary_metrics_namespace_only(boundary):
    for acts, s in allows(boundary):
        if "cloudwatch:PutMetricData" in acts:
            assert s["Condition"]["StringEquals"]["cloudwatch:namespace"] == "CWAgent"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
