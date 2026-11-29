#!/usr/bin/env bash
# Terraform 출력에서 SSM 활성화 코드를 가린다 (표준 입력 → 표준 출력, 줄마다 바로 내보냄).
# AWS provider는 activation_code를 sensitive로 표시하지 않아 -replace plan에 옛 코드가 평문으로 나온다(2026-11-29).
# 사용: terraform plan ... | bash scripts/mask-secrets.sh
set -euo pipefail

sed -u -E 's/(activation_code[[:space:]]*=[[:space:]]*)"[^"]*"/\1"(숨김)"/'
