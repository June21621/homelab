# cwagent-schema-1.300074.1.json

CloudWatch Agent 설정 JSON의 공식 스키마. `scripts/test_cwagent_config.py`가 우리 설정을 이것으로 검사한다.

- 출처: https://raw.githubusercontent.com/aws/amazon-cloudwatch-agent/v1.300074.1/translator/config/schema.json
- 라이선스: MIT (aws/amazon-cloudwatch-agent 저장소 LICENSE)
- 받은 날: 2026-11-29. 에이전트 버전(`cwagent_version`)을 올리면 같은 태그의 스키마로 바꾼다
- 이유: 첫 설치에서 `drop_original_metrics`를 기본 지표(cpu·mem·disk·net)에 쓸 수 있다고 보고 넣었다가
  호스트의 `fetch-config`가 "configuration validation first phase failed"로 실패했다. 스키마에서 그 항목은
  collectd·statsd·ethtool·EFA에만 있다. PR 단계에서 잡도록 스키마 검사를 둔다
