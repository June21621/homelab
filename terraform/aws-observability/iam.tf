# 미니 PC가 SSM 하이브리드 등록 뒤 쓰는 역할. SSM Agent가 이 역할의 임시 자격 증명을 1시간마다 갱신한다 (설계 §3.2)
resource "aws_iam_role" "ssm_hybrid" {
  name = "homelab-ssm-hybrid"

  # SSM 서비스만, 그리고 이 계정의 SSM 요청일 때만 이 역할을 쓴다 (다른 계정이 SSM을 통해 쓰는 혼동된 대리인 방지)
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ssm.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ssm:ap-northeast-2:${local.account_id}:*" }
      }
    }]
  })

  # 경계(scripts/aws-bootstrap.sh가 만듦)가 이 역할이 가질 수 있는 최대 권한이다. 경계에는 명령 전달 통로가 없다
  permissions_boundary = "arn:aws:iam::${local.account_id}:policy/homelab-boundary"
}

# 인라인 최소 정책 (AWS 관리형 AmazonSSMManagedInstanceCore 대신)
# 넣지 않는 것: ec2messages·ssmmessages(Run Command·세션 전달 통로), ssm:GetParameter(s)(Parameter Store 전체 읽기), 로그 쓰기
# 이 정책으로 등록·자격 증명 갱신·지표 전송이 되는지, SendCommand가 호스트에 닿지 않는지는 7-3에서 실측한다
resource "aws_iam_role_policy" "ssm_hybrid" {
  name = "homelab-ssm-hybrid-minimal"
  role = aws_iam_role.ssm_hybrid.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "AgentStatus"
        Effect   = "Allow"
        Action   = ["ssm:UpdateInstanceInformation", "ssm:ListAssociations", "ssm:ListInstanceAssociations"]
        Resource = "*"
      },
      {
        Sid       = "Metrics"
        Effect    = "Allow"
        Action    = "cloudwatch:PutMetricData"
        Resource  = "*"
        Condition = { StringEquals = { "cloudwatch:namespace" = "CWAgent" } }
      },
    ]
  })
}
