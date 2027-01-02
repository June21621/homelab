# 홈랩 진입점. 관리 PC(WSL)에서 실행한다.
SHELL := /usr/bin/env bash
.SHELLFLAGS := -euo pipefail -c

# repo가 Windows 폴더(/mnt/c)에 있어 권한이 어긋나면 Ansible이 ansible.cfg를 무시하므로 경로를 명시한다.
export ANSIBLE_CONFIG := $(CURDIR)/ansible/ansible.cfg

.PHONY: help workstation hooks lint deps agent host host-check kubeconfig verify-k3s etcd-restore \
	argocd-bootstrap verify-argocd argocd-ui github-plan github-apply tailscale-plan tailscale-apply aws-plan aws-apply aws-register cloudflare-plan cloudflare-apply cloudflared-secret verify-isolation grafana-ui prometheus-ui alertmanager-ui workflows-ui alert-test

# ADDR=<LAN IP>를 주면 Tailscale 대신 그 주소로 접속한다 (재구축 첫 실행, Tailscale 버전 올리기)
ANSIBLE := cd ansible && ansible-playbook $(if $(ADDR),-e ansible_host=$(ADDR))
TF_ARGOCD := terraform -chdir=terraform/argocd-bootstrap
AWS_TFSTATE_PROFILE := homelab-tfstate

help: ## 사용 가능한 명령 목록
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-14s %s\n", $$1, $$2}'

workstation: ## 관리 PC 도구 설치 (버전 고정)
	bash scripts/bootstrap-workstation.sh

hooks: ## pre-commit 훅 설치
	pre-commit install

lint: ## 전체 파일 검사
	pre-commit run --all-files

deps: ## Ansible 컬렉션 설치 (requirements.yml 버전 고정)
	cd ansible && ansible-galaxy collection install -r requirements.yml

agent: ## SSH 키가 agent에 없으면 1시간 동안 올림 (passphrase 입력)
	@ssh-add -l >/dev/null 2>&1 || ssh-add -t 1h

host: deps agent ## 미니 PC 호스트 구성 적용 (sudo 비밀번호 입력)
	$(ANSIBLE) site.yml --diff

host-check: deps agent ## 바뀔 내용만 미리 보기 (적용 안 함)
	$(ANSIBLE) site.yml --check --diff

kubeconfig: deps agent ## 관리 PC에 kubeconfig 가져오기 (~/.kube/homelab.yaml)
	$(ANSIBLE) kubeconfig.yml

verify-k3s: ## k3s 설치 결과 확인 (노드·파드·DNS·포트)
	bash scripts/verify-k3s.sh

etcd-restore: deps agent ## etcd를 S3 스냅샷으로 복원 (SNAPSHOT=<파일명> 필수, 되돌릴 수 없음)
	@test -n "$(SNAPSHOT)" || { echo "SNAPSHOT=<파일명>을 지정하세요" >&2; exit 1; }
	SNAPSHOT="$(SNAPSHOT)" $(ANSIBLE) etcd-restore.yml

argocd-bootstrap: ## ArgoCD 첫 설치 (Terraform, 재구축 때만. SSO 로그인 필요)
	@# WSL은 브라우저를 직접 못 열어서 코드 입력 방식으로 로그인한다
	@aws sts get-caller-identity --profile $(AWS_TFSTATE_PROFILE) >/dev/null 2>&1 || aws sso login --profile $(AWS_TFSTATE_PROFILE) --use-device-code
	$(TF_ARGOCD) init -input=false
	$(TF_ARGOCD) apply

github-plan: ## GitHub repo 설정·main 보호 규칙 변경 미리보기 (Terraform, 토큰 입력)
	bash scripts/tf-run.sh github plan

github-apply: ## GitHub repo 설정·main 보호 규칙 적용 (Terraform, 토큰 입력)
	bash scripts/tf-run.sh github apply

tailscale-plan: ## Tailscale ACL 변경 미리보기 (Terraform, OAuth 클라이언트 입력)
	bash scripts/tf-run.sh tailscale plan

tailscale-apply: ## Tailscale ACL 적용 (적용 전 Tailscale이 tests를 돌려 실패하면 거부)
	bash scripts/tf-run.sh tailscale apply

aws-plan: ## AWS 밖의 관측(SSM 활성화·하트비트 알람·SNS·Budgets) 변경 미리보기 (SSO 로그인 2개)
	bash scripts/tf-run.sh aws-observability plan

aws-apply: ## AWS 밖의 관측 적용 (첫 적용 뒤 SNS 구독 확인 메일의 링크를 눌러야 함)
	bash scripts/tf-run.sh aws-observability apply

aws-register: ## 미니 PC SSM 하이브리드 등록 (Online이면 아무것도 안 함, 아니면 활성화 교체 → 등록 → 옛 등록 해제)
	bash scripts/aws-register.sh

cloudflare-plan: ## Cloudflare(Tunnel·DNS·www 리다이렉트·/metrics 차단·HTTPS) 변경 미리보기 (API 토큰 입력)
	bash scripts/tf-run.sh cloudflare plan

cloudflare-apply: ## Cloudflare 적용 (cloudflared가 연결되기 전까지 사이트는 Cloudflare 오류 페이지가 정상)
	bash scripts/tf-run.sh cloudflare apply

cloudflared-secret: ## Tunnel 토큰을 Terraform 출력에서 SOPS 파일로 (화면에 찍지 않음, 같으면 그대로)
	bash scripts/cloudflared-secret.sh

verify-isolation: ## 공개된 파드·배치 작업 파드에서 관리 주소·집 안 기기로 못 가는지 확인 (sudo 비밀번호 입력, 아무것도 바꾸지 않음)
	bash scripts/verify-isolation.sh

verify-argocd: ## ArgoCD 확인: 모든 Application이 Synced·Healthy (STATIC=1이면 repo 파일만 검사)
	bash scripts/verify-argocd.sh $(if $(STATIC),--static)

argocd-ui: ## ArgoCD 웹 UI 터널 (출력된 주소를 Windows 브라우저에서 열기, Ctrl+C로 종료)
	@# 이 PC는 WSL의 localhost가 Windows로 전달되지 않아 WSL 가상 NIC 주소에도 연다(LAN에서는 안 보임)
	@ip="$$(hostname -I | awk '{print $$1}')"; \
	echo "Windows 브라우저: https://$${ip}:8080   (WSL 안: https://localhost:8080)"; \
	KUBECONFIG=$(HOME)/.kube/homelab.yaml kubectl -n argocd port-forward --address "127.0.0.1,$${ip}" svc/argocd-server 8080:443

grafana-ui: ## Grafana 웹 UI 터널 (사용자 admin, 비밀번호는 Bitwarden "homelab-grafana-admin", Ctrl+C로 종료)
	@# argocd-ui와 같은 이유로 WSL 가상 NIC 주소에도 연다(LAN에서는 안 보임)
	@ip="$$(hostname -I | awk '{print $$1}')"; \
	echo "Windows 브라우저: http://$${ip}:3000   (WSL 안: http://localhost:3000)"; \
	KUBECONFIG=$(HOME)/.kube/homelab.yaml kubectl -n monitoring port-forward --address "127.0.0.1,$${ip}" svc/monitoring-grafana 3000:80

prometheus-ui: ## Prometheus 웹 UI 터널 (규칙 상태 Alerts, 수집 대상 Status → Targets, Ctrl+C로 종료)
	@ip="$$(hostname -I | awk '{print $$1}')"; \
	echo "Windows 브라우저: http://$${ip}:9090   (WSL 안: http://localhost:9090)"; \
	KUBECONFIG=$(HOME)/.kube/homelab.yaml kubectl -n monitoring port-forward --address "127.0.0.1,$${ip}" svc/monitoring-kube-prometheus-prometheus 9090:9090

alertmanager-ui: ## Alertmanager 웹 UI 터널 (묶인 알림·silence 확인, Ctrl+C로 종료)
	@ip="$$(hostname -I | awk '{print $$1}')"; \
	echo "Windows 브라우저: http://$${ip}:9093   (WSL 안: http://localhost:9093)"; \
	KUBECONFIG=$(HOME)/.kube/homelab.yaml kubectl -n monitoring port-forward --address "127.0.0.1,$${ip}" svc/monitoring-kube-prometheus-alertmanager 9093:9093

workflows-ui: ## Argo Workflows 관리 화면 터널 (1시간 토큰을 클립보드에 넣음, 작업 실행·승인, Ctrl+C로 종료)
	@bash scripts/workflows-ui.sh

alert-test: ## Alertmanager 테스트 (CMD=fire: 가짜 알림 → Discord / CMD=silence-watchdog: 감시자 감시 확인)
	@test -n "$(CMD)" || { echo "CMD=fire 또는 CMD=silence-watchdog" >&2; exit 1; }
	bash scripts/alert-test.sh $(CMD)
