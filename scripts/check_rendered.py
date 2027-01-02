# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml==6.0.3"]
# ///
"""렌더링된 매니페스트(helm template · kustomize 결과)를 표준 입력으로 받아 규칙을 검사한다.

사용: helm template ... | uv run --script scripts/check_rendered.py argocd
통과하면 0, 아니면 위반 목록을 출력하고 1.
"""

import base64
import ipaddress
import re
import sys

import yaml

WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "Job"}
# 5단계에서 끈 ArgoCD 컴포넌트 (설계 §3.2)
DISABLED_ARGOCD_PARTS = ("dex", "notifications", "applicationset")


def workloads(docs):
    return [d for d in docs if d.get("kind") in WORKLOAD_KINDS]


def containers(workload):
    spec = workload["spec"]["template"]["spec"]
    return spec.get("initContainers", []) + spec.get("containers", [])


def check_resources(docs):
    errors = []
    for w in workloads(docs):
        for c in containers(w):
            res = c.get("resources") or {}
            if not (res.get("limits") or {}).get("memory"):
                errors.append(f"{w['metadata']['name']}/{c['name']}: limits.memory 없음")
            if not (res.get("requests") or {}).get("memory"):
                errors.append(f"{w['metadata']['name']}/{c['name']}: requests.memory 없음")
    return errors


# 6-3a: 지표 Service만 켠다. ServiceMonitor는 monitoring 앱이 만든다 (6단계 설계 §3.6)
ARGOCD_METRICS_SERVICES = ("argocd-application-controller-metrics", "argocd-server-metrics", "argocd-repo-server-metrics")


def check_argocd_metrics(docs):
    errors = []
    # Terraform argocd-bootstrap이 같은 values로 빈 클러스터에 설치한다. ServiceMonitor CRD가 없어 첫 apply가 실패한다
    for d in docs:
        if d.get("kind") == "ServiceMonitor":
            errors.append(f"ServiceMonitor/{d['metadata']['name']}: ArgoCD 차트에서 만들면 안 됨 (빈 클러스터 재구축 실패)")
    services = {d["metadata"]["name"] for d in docs if d.get("kind") == "Service"}
    for name in ARGOCD_METRICS_SERVICES:
        if name not in services:
            errors.append(f"지표 Service {name} 없음 (metrics.enabled)")
    return errors


INGRESS_HEALTH = "resource.customizations.health.networking.k8s.io_Ingress"


def check_ingress_health(docs):
    """Tunnel로 공개하면 Ingress에 외부 주소가 안 생긴다. 기본 판정은 그 주소를 기다려 앱이 계속 Progressing이다"""
    cm = next((d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "argocd-cm"), {})
    if "Healthy" in (cm.get("data") or {}).get(INGRESS_HEALTH, ""):
        return []
    return [f"argocd-cm: {INGRESS_HEALTH} 필요 (없으면 Ingress가 있는 앱이 영원히 Progressing)"]


def check_argocd(docs):
    errors = check_resources(docs) + check_argocd_metrics(docs)
    for w in workloads(docs):
        name = w["metadata"]["name"]
        # applicationset은 차트에 끄는 옵션이 없어 replicas 0으로 끈다 (파드 없음 = 메모리 0)
        if any(part in name for part in DISABLED_ARGOCD_PARTS) and w["spec"].get("replicas", 1) != 0:
            errors.append(f"꺼야 할 컴포넌트가 떠 있음: {w['kind']}/{name}")
    return errors + check_ksops(docs) + check_no_public(docs) + check_ingress_health(docs)


def check_ksops(docs):
    """repo-server가 KSOPS로 gitops/의 SOPS 파일을 풀 수 있는지 (5-2)"""
    errors = []
    repo = [w for w in workloads(docs) if w["metadata"]["name"] == "argocd-repo-server"]
    if len(repo) != 1:
        return ["argocd-repo-server Deployment가 없음"]
    spec = repo[0]["spec"]["template"]["spec"]
    if not any(c.get("image", "").startswith("viaductoss/ksops:") for c in spec.get("initContainers", [])):
        errors.append("repo-server: KSOPS init 컨테이너 없음")
    main = next((c for c in spec["containers"] if c["name"] == "repo-server"), {})
    env = {e["name"]: e.get("value") for e in main.get("env", [])}
    if not env.get("SOPS_AGE_KEY_FILE"):
        errors.append("repo-server: SOPS_AGE_KEY_FILE 없음")
    mounts = {m["mountPath"] for m in main.get("volumeMounts", [])}
    if "/usr/local/bin/ksops" not in mounts:
        errors.append("repo-server: /usr/local/bin/ksops 마운트 없음")
    secret_vols = {v.get("secret", {}).get("secretName") for v in spec.get("volumes", [])}
    if "sops-age" not in secret_vols:
        errors.append("repo-server: sops-age Secret 볼륨 없음")
    cms = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "argocd-cm"]
    opts = ((cms[0].get("data") or {}) if cms else {}).get("kustomize.buildOptions", "")
    if "--enable-exec" not in opts or "--enable-alpha-plugins" not in opts:
        errors.append("argocd-cm: kustomize.buildOptions에 --enable-alpha-plugins --enable-exec 필요")
    return errors


def check_root(docs):
    """gitops/root/root.yaml: 루트 앱이 자기 폴더(gitops/root)를 main에서 자동 동기화"""
    roots = [d for d in docs if d.get("kind") == "Application" and d["metadata"]["name"] == "root"]
    if len(docs) != 1 or len(roots) != 1:
        return ["루트 Application(root) 하나만 있어야 함"]
    spec = roots[0]["spec"]
    errors = []
    auto = (spec.get("syncPolicy") or {}).get("automated") or {}
    if not (auto.get("prune") and auto.get("selfHeal")):
        errors.append("루트 앱: automated.prune·selfHeal 필요")
    if spec.get("source", {}).get("path") != "gitops/root":
        errors.append("루트 앱: source.path는 gitops/root")
    if spec.get("source", {}).get("targetRevision") != "main":
        errors.append("루트 앱: targetRevision은 main")
    return errors


# --- "Ingress = 공개" (7단계 설계 §3.7, ADR 0012) ---
# Cloudflare Tunnel이 모든 요청을 Traefik으로 넘긴다. 그래서 아래 리소스를 하나 만들면 곧 인터넷 공개다.
# 관리 UI(argocd·monitoring)·chaos가 켜진 앱(lab)·cloudflared에는 금지, prod는 Ingress만 허용한다
PUBLIC_KINDS = {"Ingress", "IngressRoute", "IngressRouteTCP", "IngressRouteUDP",
                "Gateway", "HTTPRoute", "TCPRoute", "TLSRoute", "UDPRoute", "GRPCRoute",
                "HelmChart", "HelmChartConfig"}  # 뒤의 둘은 k3s가 차트를 설치·수정하는 종류(내장 Traefik을 밖으로 열 수 있다)
# ExternalName: 다른 네임스페이스의 Service를 가리켜 Ingress가 관리 UI로 이어지게 할 수 있다
PUBLIC_SERVICE_TYPES = {"LoadBalancer", "NodePort", "ExternalName"}
# 공개 도메인. terraform/cloudflare/variables.tf의 zone_name과 같아야 한다(테스트가 확인). None이면 prod Ingress도 막는다
PUBLIC_DOMAIN: str | None = "june21621.dev"
# 인터넷에 여는 주소 전부. 여기 없는 Host·경로는 막는다. 공개를 넓히려면 이 표를 먼저 고친다
PUBLIC_PATHS = {"june21621.dev": {("/", "Exact"), ("/assets", "Prefix")}}


def public_resources(docs):
    """인터넷에서 닿을 수 있게 만드는 리소스: 라우팅 규칙 종류 + 노드 포트·외부 IP를 여는 Service"""
    return [d for d in docs if d.get("kind") in PUBLIC_KINDS
            or (d.get("kind") == "Service" and ((d.get("spec") or {}).get("type") in PUBLIC_SERVICE_TYPES
                                                or (d.get("spec") or {}).get("externalIPs")))]


def describe(doc):
    spec = doc.get("spec") or {}
    svc_type = "externalIPs" if spec.get("externalIPs") else spec.get("type")
    return f"{doc['kind']}{'(' + svc_type + ')' if doc['kind'] == 'Service' else ''}/{doc['metadata']['name']}"


def check_no_public(docs):
    return [f"공개 리소스 금지: {describe(d)} — 이 앱은 인터넷에 열면 안 됨 (Ingress = 공개)" for d in public_resources(docs)]


def allowed_public_host(host):
    """정확히 도메인이거나 그 한 단계 아래 이름. 무료 인증서(Universal SSL)가 덮는 범위, 와일드카드 금지"""
    if not PUBLIC_DOMAIN or not host:
        return False
    if host == PUBLIC_DOMAIN:
        return True
    label, dot, rest = host.partition(".")
    return bool(dot) and rest == PUBLIC_DOMAIN and label not in ("", "*") and "*" not in label


def check_prod_ingress(docs):
    errors = []
    for d in public_resources(docs):
        where = describe(d)
        if d["kind"] != "Ingress":
            errors.append(f"prod 공개는 Ingress만: {where}")
            continue
        if PUBLIC_DOMAIN is None:
            errors.append(f"{where}: 공개 도메인(PUBLIC_DOMAIN)을 정하기 전에는 Ingress 금지")
            continue
        spec = d.get("spec") or {}
        if spec.get("ingressClassName") != "traefik":
            errors.append(f"{where}: ingressClassName은 traefik")
        rules = spec.get("rules") or []
        if not rules or spec.get("defaultBackend"):
            errors.append(f"{where}: 모든 이름을 받는 규칙(Host 없음·defaultBackend) 금지")
        for r in rules:
            host = r.get("host")
            if not allowed_public_host(host):
                errors.append(f"{where}: Host {host!r}는 {PUBLIC_DOMAIN} 또는 그 한 단계 아래만 (와일드카드 금지)")
            paths = (r.get("http") or {}).get("paths") or []
            if not paths:
                errors.append(f"{where}: 열 경로(paths)를 적어야 함")
            for p in paths:
                if (p.get("path"), p.get("pathType")) not in PUBLIC_PATHS.get(host, set()):
                    errors.append(f"{where}: {host} {p.get('path')!r}({p.get('pathType')})는 공개 목록(PUBLIC_PATHS)에 없음")
    return errors


# 태그(:커밋 SHA)는 사람이 읽기 위한 것, 실제로 받는 이미지는 digest로 고정한다(태그는 덮어쓸 수 있다)
SHA_TAG = re.compile(r":[0-9a-f]{40}@sha256:[0-9a-f]{64}$")


# 직접 만든 앱이 만들 수 있는 종류. 아는 것만 허용해야 새 종류가 검사를 비켜 가지 않는다.
# 더 필요하면 그 종류가 무엇을 여는지 확인하고, 검사를 붙인 뒤 여기에 넣는다
APP_KINDS = {"Namespace", "Deployment", "Service", "NetworkPolicy"}
# 서비스 앱이 쓰면 안 되는 네임스페이스
PLATFORM_NAMESPACES = {"argocd", "monitoring", "cloudflared", "data-workflows", "default", "kube-system", "kube-public", "kube-node-lease"}


def check_kinds(docs, allowed):
    return [f"허용하지 않은 종류: {d.get('kind')}/{(d.get('metadata') or {}).get('name')}" for d in docs if d.get("kind") not in allowed]


def check_namespace(docs):
    """Namespace 하나를 앱 리소스로 포함(앱을 지우면 finalizer가 함께 정리)하고, 그 밖으로 나가지 않는다"""
    names = [d["metadata"]["name"] for d in docs if d.get("kind") == "Namespace"]
    if len(names) != 1:
        return [f"Namespace 리소스는 하나여야 함 (지금 {len(names)}개. CreateNamespace로 만든 네임스페이스는 앱을 지워도 남음)"]
    return [f"{d['kind']}/{d['metadata']['name']}: 다른 네임스페이스({d['metadata']['namespace']})에 만들 수 없음"
            for d in docs if (d.get("metadata") or {}).get("namespace") not in (None, names[0])]


def check_node_access(docs):
    """노드의 네트워크·포트·프로세스·폴더를 쓰면 NetworkPolicy와 공개 검사를 비켜 간다"""
    errors = []
    for w in workloads(docs):
        pod, name = w["spec"]["template"]["spec"], w["metadata"]["name"]
        errors += [f"{name}: {key} 금지" for key in ("hostNetwork", "hostPID", "hostIPC") if pod.get(key)]
        errors += [f"{name}: hostPath 볼륨 금지" for v in pod.get("volumes") or [] if "hostPath" in v]
        errors += [f"{name}/{c['name']}: hostPort 금지" for c in containers(w) for p in c.get("ports") or [] if p.get("hostPort")]
    return errors


def check_app(docs, chaos):
    """직접 만든 앱(kustomize overlay 렌더링 결과): 허용한 종류만, 자기 네임스페이스 안에서만, 노드 접근 금지,
    메모리 제한, 컨테이너 보안 설정, 이미지 태그는 커밋 SHA, 접속 제한, chaos는 lab에서만"""
    errors = (check_kinds(docs, APP_KINDS | (set() if chaos else {"Ingress"})) + check_namespace(docs) + check_node_access(docs)
              + check_resources(docs) + check_isolation_policy(docs) + check_app_policy(docs))
    errors += [f"Namespace/{d['metadata']['name']}: 플랫폼 네임스페이스라 앱이 쓸 수 없음" for d in docs
               if d.get("kind") == "Namespace" and d["metadata"]["name"] in PLATFORM_NAMESPACES]
    for w in workloads(docs):
        pod = w["spec"]["template"]["spec"]
        for c in containers(w):
            where = f"{w['metadata']['name']}/{c['name']}"
            sec = c.get("securityContext") or {}
            if not (sec.get("runAsNonRoot") or (pod.get("securityContext") or {}).get("runAsNonRoot")):
                errors.append(f"{where}: runAsNonRoot: true 필요")
            if not sec.get("readOnlyRootFilesystem"):
                errors.append(f"{where}: readOnlyRootFilesystem: true 필요")
            if not SHA_TAG.search(c.get("image", "")):
                errors.append(f"{where}: 이미지는 40자 커밋 SHA 태그 + sha256 digest ({c.get('image')})")
            env = {e["name"]: e.get("value") for e in c.get("env", [])}
            on = env.get("CHAOS_ENABLED") == "true"
            if not chaos and "CHAOS_ENABLED" in env and env["CHAOS_ENABLED"] != "false":  # 참조(valueFrom)면 값을 알 수 없어 막는다
                errors.append(f"{where}: prod에서는 CHAOS_ENABLED가 꺼져 있어야 함")
            if chaos and not on:
                errors.append(f"{where}: lab에서는 CHAOS_ENABLED=true 필요")
    # chaos가 켜진 앱은 공개하면 아무나 노드를 넘어뜨린다(/chaos/memory·/chaos/crash). prod는 Ingress만, 도메인 규칙대로
    return errors + (check_no_public(docs) if chaos else check_prod_ingress(docs))


# --- cloudflared (7단계 설계 §3.6·§3.8) ---
VERSION_DIGEST = re.compile(r":\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$")
# 인터넷(0.0.0.0/0)으로 나가는 규칙에서 빼야 하는 대역: 파드·서비스, 사설망(노드 주소), Tailscale, 링크 로컬
PRIVATE_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                                       "169.254.0.0/16")]


def reaches_private(block):
    """ipBlock이 사설 대역에 닿는지. except가 그 대역을 통째로 덮어야 안 닿는 것으로 본다"""
    cidr = ipaddress.ip_network(block["cidr"])
    excepts = [ipaddress.ip_network(e) for e in block.get("except") or []]
    return cidr.version == 6 or any(cidr.overlaps(n) and not any(n.subnet_of(e) for e in excepts) for n in PRIVATE_NETS)


def check_isolation_policy(docs):
    """파드가 뚫리거나(공개 앱) Tunnel 규칙이 Cloudflare 쪽에서 바뀌어도(cloudflared) 관리 API·집 안 기기로 못 가게"""
    policies = [d for d in docs if d.get("kind") == "NetworkPolicy"]
    errors = []
    if not any(p["spec"].get("podSelector") == {} and set(p["spec"].get("policyTypes") or []) == {"Ingress", "Egress"}
               for p in policies):
        errors.append("NetworkPolicy: 네임스페이스의 모든 파드에 Ingress·Egress를 둘 다 제한하는 정책이 없음")
    # 허용은 정책끼리 합쳐지므로 정책 전부를 본다
    for p in policies:
        if any(not rule.get("from") for rule in p["spec"].get("ingress") or []):
            errors.append(f"NetworkPolicy/{p['metadata']['name']}: ingress 규칙에 출처(from)가 필요 (없으면 아무나 들어옴)")
        for rule in p["spec"].get("egress") or []:
            if not rule.get("to") or not rule.get("ports"):
                errors.append(f"NetworkPolicy/{p['metadata']['name']}: egress 규칙에 대상(to)과 포트(ports)가 모두 필요")
            for to in rule.get("to") or []:
                if "ipBlock" in to and reaches_private(to["ipBlock"]):
                    errors.append(f"NetworkPolicy/{p['metadata']['name']}: {to['ipBlock']['cidr']}가 사설 대역에 닿음 (except 필요)")
    return errors


TRAEFIK_NAMESPACE = {"kubernetes.io/metadata.name": "kube-system"}
TRAEFIK_POD = {"app.kubernetes.io/name": "traefik"}


def picks_exactly(selector, labels):
    """라벨 선택자가 정확히 이 라벨만 요구하는지 (빈 선택자 = 전부, 더 넓은 선택자는 거부)"""
    want = {(k, (v,)) for k, v in labels.items()}
    got = {(k, (v,)) for k, v in ((selector or {}).get("matchLabels") or {}).items()}
    for e in (selector or {}).get("matchExpressions") or []:
        got.add((e["key"], tuple(e.get("values") or ()) if e["operator"] == "In" else (e["operator"],)))
    return got == want


def is_peer(peer, namespace, pod_labels):
    """출처·대상이 정확히 그 네임스페이스의 그 파드인지. pod_labels가 None이면 네임스페이스 전체"""
    if set(peer) != ({"namespaceSelector"} if pod_labels is None else {"namespaceSelector", "podSelector"}):
        return False
    return picks_exactly(peer["namespaceSelector"], namespace) and (pod_labels is None or picks_exactly(peer["podSelector"], pod_labels))


def policy_rules(docs, direction):
    """모든 정책의 규칙 (허용은 정책끼리 합쳐진다)"""
    return [r for d in docs if d.get("kind") == "NetworkPolicy" for r in d["spec"].get(direction) or []]


def check_app_policy(docs):
    """앱에는 Traefik만 들어오고, 앱은 아무 데로도 나가지 않는다"""
    errors = []
    peers = [f for r in policy_rules(docs, "ingress") for f in r.get("from") or []]
    allowed = [is_peer(f, TRAEFIK_NAMESPACE, TRAEFIK_POD) for f in peers]
    if not any(allowed):
        errors.append("NetworkPolicy: Traefik(kube-system)에서 들어오는 요청이 막혀 있음 — 라벨이 렌더링에서 바뀌지 않았는지 확인")
    if not all(allowed):
        errors.append("NetworkPolicy: 들어오는 출처는 Traefik 파드만 (더 넓거나 다른 출처가 있음)")
    if policy_rules(docs, "egress"):
        errors.append("NetworkPolicy: 앱은 밖으로 나가지 않는 것이 기본 — 필요하면 대상·포트를 정해 검사기에 먼저 추가")
    return errors


def ports_of(rule):
    """포트 목록을 비교할 수 있는 모양으로. 범위(endPort)나 그 밖의 설정이 있으면 어느 기대값과도 같지 않다"""
    return {(p.get("protocol", "TCP"), p.get("port"), *(k for k in p if k not in ("protocol", "port"))) for p in rule.get("ports") or []}


def is_internet(peer):
    return set(peer) == {"ipBlock"} and peer["ipBlock"]["cidr"] == "0.0.0.0/0"


# cloudflared가 쓸 수 있는 길 전부: (방향, 상대, 포트). 정확히 이것과 같아야 한다
CLOUDFLARED_RULES = (
    ("ingress", "monitoring(지표 수집)", lambda p: is_peer(p, {"kubernetes.io/metadata.name": "monitoring"}, None), {("TCP", 2000)}),
    ("egress", "DNS", lambda p: is_peer(p, TRAEFIK_NAMESPACE, {"k8s-app": "kube-dns"}), {("UDP", 53), ("TCP", 53)}),
    ("egress", "Traefik", lambda p: is_peer(p, TRAEFIK_NAMESPACE, TRAEFIK_POD), {("TCP", 8000)}),
    ("egress", "Cloudflare", is_internet, {("UDP", 7844), ("TCP", 7844), ("TCP", 443)}),
)


def check_policy_rules(docs, label, rules):
    """모든 정책의 규칙을 합친 것이 rules와 정확히 같은지 (더 넓어도, 빠져도 오류)"""
    errors = []
    for direction, side in (("ingress", "from"), ("egress", "to")):
        want = [r for r in rules if r[0] == direction]
        found = set()
        for rule in policy_rules(docs, direction):
            peers = rule.get(side) or []
            name = next((n for _, n, match, ports in want
                         if peers and all(match(p) for p in peers) and ports_of(rule) == ports), None)
            if name is None:
                errors.append(f"NetworkPolicy: {label} {direction}에 정해지지 않은 규칙: {rule}")
            found.add(name)
        errors += [f"NetworkPolicy: {label} {direction} {n} 규칙이 없거나 다름" for _, n, _, _ in want if n not in found]
    return errors


def check_cloudflared(docs):
    errors = (check_kinds(docs, APP_KINDS) + check_namespace(docs) + check_node_access(docs) + check_resources(docs)
              + check_no_public(docs) + check_isolation_policy(docs)
              + check_policy_rules(docs, "cloudflared", CLOUDFLARED_RULES))
    for w in workloads(docs):
        name, pod = w["metadata"]["name"], w["spec"]["template"]["spec"]
        if ((w["spec"].get("strategy") or {}).get("rollingUpdate") or {}).get("maxUnavailable") != 0:
            errors.append(f"{name}: maxUnavailable: 0 필요 (새 파드가 연결된 뒤 옛 파드를 내림)")
        if pod.get("automountServiceAccountToken") is not False:
            errors.append(f"{name}: automountServiceAccountToken: false 필요")
        for c in containers(w):
            sec = c.get("securityContext") or {}
            if not (sec.get("runAsNonRoot") or (pod.get("securityContext") or {}).get("runAsNonRoot")):
                errors.append(f"{name}/{c['name']}: runAsNonRoot: true 필요")
            if not sec.get("readOnlyRootFilesystem"):
                errors.append(f"{name}/{c['name']}: readOnlyRootFilesystem: true 필요")
            if not VERSION_DIGEST.search(c.get("image", "")):
                errors.append(f"{name}/{c['name']}: 이미지는 버전 태그 + sha256 digest ({c.get('image')})")
    return errors


FINALIZER = "resources-finalizer.argocd.argoproj.io"
# finalizer를 달면 안 되는 플랫폼 앱. argocd·root: 지우면 ArgoCD 자신이 통째로 삭제됨.
# monitoring: 지우면 prometheus-operator CRD와 함께 모든 ServiceMonitor·PrometheusRule·지표 데이터가 사라짐 (6단계 §3.2)
# argo-workflows: 지우면 CRD와 함께 모든 작업 정의와 실행 기록이 사라짐 (7.5단계 §3.1)
PROTECTED_APPS = {"argocd", "root", "monitoring", "argo-workflows"}


HOMELAB_REPO = "https://github.com/June21621/homelab.git"
CLUSTER = "https://kubernetes.default.svc"
# 플랫폼 앱: 네임스페이스, 이 repo에서 읽는 폴더, Helm 차트(저장소, 이름). 여기 적힌 폴더·차트는 verify-argocd.sh가 렌더링해 검사한다
PLATFORM_APPS = {
    "root": ("argocd", "gitops/root", None),
    "argocd": ("argocd", None, ("https://argoproj.github.io/argo-helm", "argo-cd")),
    "cloudflared": ("cloudflared", "gitops/platform/cloudflared", None),
    "monitoring": ("monitoring", "gitops/platform/monitoring",
                   ("https://prometheus-community.github.io/helm-charts", "kube-prometheus-stack")),
    "argo-workflows": ("data-workflows", "gitops/platform/argo-workflows",
                       ("https://argoproj.github.io/argo-helm", "argo-workflows")),
}
# 서비스 앱이 읽을 수 있는 폴더. verify-argocd.sh가 같은 모양의 폴더를 모두 찾아 검사한다
SERVICE_PATH = re.compile(r"gitops/apps/[a-z0-9-]+/overlays/(prod|lab)")


def source_ok(name, src):
    """검사하는 폴더·차트만 읽고, 검사하지 않는 값(앱 정의 안의 values·kustomize 설정)은 쓰지 않는지"""
    _, path, chart = PLATFORM_APPS.get(name, (None, None, None))
    if "chart" in src:
        helm = src.get("helm") or {}
        return (set(src) == {"repoURL", "chart", "targetRevision", "helm"} and (src["repoURL"], src["chart"]) == chart
                and set(helm) == {"releaseName", "valueFiles"}
                and helm["valueFiles"] == [f"$values/gitops/platform/{name}/values.yaml"])
    if src.get("repoURL") != HOMELAB_REPO or src.get("targetRevision") != "main":
        return False
    if set(src) == {"repoURL", "targetRevision", "ref"}:
        return src["ref"] == "values"
    if set(src) != {"repoURL", "targetRevision", "path"}:
        return False
    return src["path"] == path if name in PLATFORM_APPS else bool(SERVICE_PATH.fullmatch(src["path"]))


def check_apps(docs):
    """gitops/root/에 있는 것은 그대로 클러스터에 적용된다 → 검사하는 곳만 가리키는 Application만.
    서비스 앱은 Git에서 지우면 리소스까지 정리(finalizer), PROTECTED_APPS는 실수로 지워도 살아남게(finalizer 금지)"""
    errors = []
    for app in docs:
        name = (app.get("metadata") or {}).get("name")
        if app.get("kind") != "Application":
            errors.append(f"gitops/root에는 Application만: {app.get('kind')}/{name}")
            continue
        has = FINALIZER in (app["metadata"].get("finalizers") or [])
        if name in PROTECTED_APPS and has:
            errors.append(f"{name}: {FINALIZER} 금지 (지우면 CRD·데이터나 ArgoCD까지 삭제됨)")
        elif name not in PROTECTED_APPS and not has:
            errors.append(f"{name}: {FINALIZER} 필요 (없으면 앱을 지워도 리소스가 남음)")
        spec = app.get("spec") or {}
        if ("source" in spec) == ("sources" in spec):
            errors.append(f"{name}: source와 sources 중 하나만")
        for src in spec.get("sources") or [spec.get("source") or {}]:
            if not source_ok(name, src):
                errors.append(f"{name}: 검사하지 않는 소스 {src} — 정해진 폴더·차트·values 파일만 (PLATFORM_APPS·SERVICE_PATH)")
        dest = spec.get("destination") or {}
        ns = dest.get("namespace")
        if set(dest) != {"server", "namespace"} or dest["server"] != CLUSTER:
            errors.append(f"{name}: destination은 이 클러스터({CLUSTER})와 namespace만")
        if name in PLATFORM_APPS and ns != PLATFORM_APPS[name][0]:
            errors.append(f"{name}: 네임스페이스는 {PLATFORM_APPS[name][0]}")
        if name not in PLATFORM_APPS and ns in PLATFORM_NAMESPACES:
            errors.append(f"{name}: 플랫폼 네임스페이스({ns})에 서비스 앱 금지")
    return errors


# --- monitoring (kube-prometheus-stack, 6단계 설계 §3) ---

# operator가 StatefulSet으로 펼치는 CR. helm template 결과에는 워크로드가 아니라 CR로 나온다
MONITORING_CRS = {"Prometheus", "Alertmanager"}
# k3s는 이것들을 k3s server 한 프로세스에 넣어 따로 수집할 주소가 없다 (§3.1)
DISABLED_SCRAPE = ("kube-etcd", "kube-scheduler", "kube-controller-manager", "kube-proxy")
# k3s에 안 맞거나(오탐) 단일 노드에 쓸모없는(API SLO) 기본 규칙 그룹 (§3.4)
DISABLED_RULE_GROUP = re.compile(
    r"^(etcd|kube-scheduler|kubernetes-system-(controller-manager|scheduler|kube-proxy)"
    r"|kube-apiserver-(burnrate|histogram|slos|availability)|windows)"
)
# 기본 규칙 중 이름으로 끈 것(defaultRules.disabled). 15분 창에서 실패 1%만 넘어도 울려서 Watchdog 핑(1분 1회)
# 한 번 실패에 warning+critical이 함께 왔다(2026-12-16). rules/alertmanager.yaml의 AlertmanagerDiscordFailing이 대신한다
DISABLED_DEFAULT_ALERTS = ("AlertmanagerFailedToSendAlerts", "AlertmanagerClusterFailedToSendAlerts")
# 비밀값은 KSOPS Secret을 파일로 마운트해 경로로만 참조한다 (§3.3)
RECEIVER_FILES = {
    ("discord_configs", "webhook_url_file"): "/etc/alertmanager/secrets/alertmanager-receivers/discord-webhook-url",
    ("webhook_configs", "url_file"): "/etc/alertmanager/secrets/alertmanager-receivers/healthchecks-ping-url",
}
URL_KEYS = {"discord_configs": "webhook_url", "webhook_configs": "url"}
WATCHDOG_TIMING = {"group_wait": "0s", "group_interval": "1m", "repeat_interval": "1m"}


def custom_resources(docs):
    return [d for d in docs if d.get("kind") in MONITORING_CRS]


def check_cr_resources(docs):
    errors = []
    for d in custom_resources(docs):
        where = f"{d['kind']}/{d['metadata']['name']}"
        spec = d.get("spec") or {}
        if not ((spec.get("resources") or {}).get("limits") or {}).get("memory"):
            errors.append(f"{where}: spec.resources.limits.memory 없음")
        # spec.containers는 operator가 만드는 컨테이너(사이드카 포함)를 덮어쓴다. 덮어쓸 때도 제한 필요
        for c in spec.get("containers") or []:
            res = c.get("resources") or {}
            if not (res.get("limits") or {}).get("memory"):
                errors.append(f"{where}/{c['name']}: limits.memory 없음")
    return errors


def alertmanager_config(docs):
    for d in docs:
        if d.get("kind") == "Secret" and "alertmanager.yaml" in (d.get("data") or {}):
            return yaml.safe_load(base64.b64decode(d["data"]["alertmanager.yaml"]))
    return None


def walk_routes(route):
    yield route
    for child in route.get("routes") or []:
        yield from walk_routes(child)


def is_watchdog(route):
    matchers = " ".join(route.get("matchers") or [])
    return "Watchdog" in matchers or (route.get("match") or {}).get("alertname") == "Watchdog"


def check_alertmanager(cfg):
    if cfg is None:
        return ["alertmanager.yaml을 담은 Secret이 없음"]
    errors = []
    for r in cfg.get("receivers") or []:
        for kind, url_key in URL_KEYS.items():
            for conf in r.get(kind) or []:
                if url_key in conf:
                    errors.append(f"receiver {r['name']}: {kind}.{url_key}에 URL을 직접 쓰면 안 됨 (*_file 사용)")
                file_key = next(fk for (k, fk) in RECEIVER_FILES if k == kind)
                want = RECEIVER_FILES[(kind, file_key)]
                if conf.get(file_key) != want:
                    errors.append(f"receiver {r['name']}: {kind}.{file_key}는 {want}")
    text = yaml.safe_dump(cfg)
    for literal in ("discord.com", "hc-ping.com", "https://"):
        if literal in text:
            errors.append(f"Alertmanager 설정에 URL 리터럴 '{literal}'")
    watchdog = [r for r in walk_routes(cfg.get("route") or {}) if is_watchdog(r)]
    if not watchdog:
        errors.append("Watchdog route 없음 (healthchecks.io 핑)")
    for r in watchdog:
        for key, want in WATCHDOG_TIMING.items():
            if r.get(key) != want:
                errors.append(f"Watchdog route: {key}는 {want} (지금 {r.get(key)})")
    inhibits = [(" ".join(r.get("source_matchers") or []).replace('"', "").replace(" ", ""),
                 " ".join(r.get("target_matchers") or []).replace('"', "").replace(" ", ""), r.get("equal"))
                for r in cfg.get("inhibit_rules") or []]
    if ("alertname=AlertmanagerDiscordFailing", "alertname=Watchdog", None) not in inhibits:
        errors.append("inhibit_rules: AlertmanagerDiscordFailing이 Watchdog을 멈추는 규칙 없음(equal 없이) — Discord 고장을 이메일로 못 알림")
    if not any(s == "severity=critical" and t == "severity=~warning|info" for s, t, _ in inhibits):
        errors.append("inhibit_rules: 차트 기본 규칙(critical이 같은 warning을 누름)이 빠짐")
    return errors


# 6-4: 아무 규칙도 쓰지 않는 API 서버·etcd 응답 시간 히스토그램. 24시간 기준 전체 시계열의 53%(63,444/120,637)
DROPPED_HISTOGRAMS = (
    "apiserver_request_duration_seconds_bucket",
    "apiserver_request_sli_duration_seconds_bucket",
    "apiserver_request_body_size_bytes_bucket",
    "apiserver_response_sizes_bucket",
    "apiserver_watch_list_duration_seconds_bucket",
    "apiserver_watch_cache_read_wait_seconds_bucket",
    "etcd_request_duration_seconds_bucket",
)


def check_apiserver_drop(docs):
    """API 서버 ServiceMonitor가 히스토그램 7종을 이름만으로(구간 le와 상관없이) 통째로 버리는지"""
    sms = [d for d in docs if d.get("kind") == "ServiceMonitor" and d["metadata"]["name"].endswith("-apiserver")]
    if not sms:
        return ["apiserver ServiceMonitor 없음"]
    drops = []
    for ep in sms[0]["spec"].get("endpoints") or []:
        for r in ep.get("metricRelabelings") or []:
            if r.get("action") == "drop" and r.get("sourceLabels") == ["__name__"]:
                drops.append(re.compile(r["regex"]))  # Prometheus relabel 정규식은 전체 일치
    return [f"히스토그램 {n}을 버리지 않음 (apiserver metricRelabelings)"
            for n in DROPPED_HISTOGRAMS if not any(p.fullmatch(n) for p in drops)]


# k3s는 API 서버·kubelet·etcd가 한 프로세스(k3s server)라 kubelet 지표 주소(/metrics)가 apiserver_·etcd_ 지표까지 내보낸다.
# 원본은 apiserver job에 있으니 kubelet 쪽 사본은 버린다(2026-11-18 실측: kubelet job 61,746 중 중복 51,103)
KUBELET_DUPLICATES = ("apiserver_request_total", "apiserver_watch_events_total",
                      "etcd_request_duration_seconds_bucket", "etcd_bookmark_counts")
KUBELET_OWN = ("kubelet_running_pods", "kubelet_volume_stats_used_bytes", "workqueue_depth",
               "process_cpu_seconds_total", "csi_operations_seconds_bucket")
# 차트가 kubelet /metrics에 기본으로 넣는 drop. values에 metricRelabelings를 쓰면 이 목록이 대체되므로 함께 있어야 한다
CHART_KUBELET_DEFAULT_REGEX = "(csi_operations|storage_operation_duration)_seconds_bucket"


def name_drops(relabelings):
    return [re.compile(r["regex"]) for r in relabelings or []
            if r.get("action") == "drop" and r.get("sourceLabels") == ["__name__"]]


def check_kubelet_dedup(docs):
    sms = [d for d in docs if d.get("kind") == "ServiceMonitor" and d["metadata"]["name"].endswith("-kubelet")]
    if not sms:
        return ["kubelet ServiceMonitor 없음"]
    eps = [ep for ep in sms[0]["spec"].get("endpoints") or [] if ep.get("path", "/metrics") == "/metrics"]
    if not eps:
        return ["kubelet /metrics 수집 설정 없음"]
    rels = eps[0].get("metricRelabelings") or []
    drops = name_drops(rels)
    errors = [f"kubelet 쪽 중복 {n}을 버리지 않음 (원본은 apiserver job)"
              for n in KUBELET_DUPLICATES if not any(p.fullmatch(n) for p in drops)]
    errors += [f"kubelet 고유 지표 {n}까지 버림 (drop 정규식이 너무 넓음)"
               for n in KUBELET_OWN if any(p.fullmatch(n) for p in drops)]
    if not any(CHART_KUBELET_DEFAULT_REGEX in (r.get("regex") or "") for r in rels):
        errors.append(f"차트 기본 kubelet drop({CHART_KUBELET_DEFAULT_REGEX})이 빠짐 — values가 기본 목록을 대체함")
    return errors


def check_monitoring(docs):
    errors = check_resources(docs) + check_cr_resources(docs) + check_apiserver_drop(docs) + check_kubelet_dedup(docs)
    for d in docs:
        name = d.get("metadata", {}).get("name", "")
        if d.get("kind") in ("Service", "ServiceMonitor") and any(t in name for t in DISABLED_SCRAPE):
            errors.append(f"끈 수집 대상이 있음: {d['kind']}/{name}")
        if d.get("kind") == "PrometheusRule":
            for g in (d.get("spec") or {}).get("groups") or []:
                if DISABLED_RULE_GROUP.match(g.get("name", "")):
                    errors.append(f"끈 기본 규칙 그룹이 있음: {g['name']} ({name})")
                for r in g.get("rules") or []:
                    if r.get("alert") in DISABLED_DEFAULT_ALERTS:
                        errors.append(f"끈 기본 알림이 있음: {r['alert']} ({name}) — defaultRules.disabled")
    for p in (d for d in docs if d.get("kind") == "Prometheus"):
        if (p.get("spec") or {}).get("retention") != "7d":
            errors.append(f"Prometheus/{p['metadata']['name']}: retention은 7d")
    return errors + check_alertmanager(alertmanager_config(docs)) + check_no_public(docs)


def check_monitoring_extras(docs):
    """monitoring 앱의 Kustomize 소스(차트 밖): 수집 설정과 알림 규칙만. 비밀값은 check_gitops_tree.py가 본다"""
    return check_kinds(docs, {"ServiceMonitor", "PrometheusRule"})


# --- Argo Workflows (7.5단계 설계 §3) ---
ARGO_NAMESPACE = "data-workflows"
# 쿠버네티스 API의 실제 주소(= 노드). NetworkPolicy는 서비스 주소가 아니라 이 주소를 본다. verify-k3s.sh의 LAN_IP와 같아야 한다
NODE_API = "192.168.35.235/32"
ARGO_CHART_KINDS = {"ServiceAccount", "ConfigMap", "CustomResourceDefinition", "Role", "RoleBinding", "Service", "Deployment"}
ARGO_EXTRA_KINDS = {"Namespace", "ServiceAccount", "Role", "RoleBinding", "NetworkPolicy", "WorkflowTemplate", "CronWorkflow"}
ARGO_CONTROLLER = {"app.kubernetes.io/name": "argo-workflows-workflow-controller"}
ARGO_RULES = (
    ("ingress", "monitoring(지표 수집)", lambda p: is_peer(p, {"kubernetes.io/metadata.name": "monitoring"}, None), {("TCP", 9090)}),
    ("egress", "DNS", lambda p: is_peer(p, TRAEFIK_NAMESPACE, {"k8s-app": "kube-dns"}), {("UDP", 53), ("TCP", 53)}),
    ("egress", "쿠버네티스 API", lambda p: p == {"ipBlock": {"cidr": NODE_API}}, {("TCP", 6443)}),
)
# 직접 만든 계정의 권한 전부. 정확히 이것과 같아야 한다. runner: 작업 파드(결과 보고만), operator: 관리 화면
ARGO_ROLES = {
    "workflow-runner": {("argoproj.io", "workflowtaskresults"): {"create", "patch"}},
    "workflow-operator": {
        ("argoproj.io", "workflows"): {"get", "list", "watch", "create", "update", "patch"},
        ("argoproj.io", "workflowtemplates"): {"get", "list", "watch"},
        ("argoproj.io", "cronworkflows"): {"get", "list", "watch"},
        ("", "pods"): {"get", "list", "watch"},
        ("", "pods/log"): {"get"},
        ("", "events"): {"get", "list", "watch"},
    },
}
# 작업 정의에 쓸 수 있는 설정. 아는 것만 허용한다 — 재시도·노드 폴더·podSpecPatch·script는 여기 없어서 막힌다
TEMPLATE_SPEC_KEYS = {"entrypoint", "serviceAccountName", "arguments", "synchronization", "securityContext", "ttlStrategy", "templates"}
TEMPLATE_KEYS = {"name", "inputs", "steps", "container", "suspend", "activeDeadlineSeconds"}
STEP_KEYS = {"name", "template", "arguments", "when", "continueOn"}
STEP_CONTAINER_KEYS = {"image", "imagePullPolicy", "command", "args", "env", "resources", "securityContext"}


def check_argo_workflows(docs):
    """차트 렌더링 결과: 권한은 네임스페이스 안에서만, 화면은 비공개·토큰 로그인, Git의 템플릿만 실행"""
    errors = check_kinds(docs, ARGO_CHART_KINDS) + check_resources(docs) + check_node_access(docs) + check_no_public(docs)
    errors += [f"{d['kind']}/{d['metadata']['name']}: 네임스페이스는 {ARGO_NAMESPACE} (지금 {d['metadata']['namespace']})"
               for d in docs if (d.get("metadata") or {}).get("namespace") not in (None, ARGO_NAMESPACE)]
    for w in workloads(docs):
        name = w["metadata"]["name"]
        args = [a for c in containers(w) for a in c.get("args") or []]
        if "--namespaced" not in args:
            errors.append(f"{name}: --namespaced 필요 (없으면 모든 네임스페이스를 다룸. singleNamespace)")
        modes = [a for a in args if a.startswith("--auth-mode")]
        if name.endswith("-server") and modes != ["--auth-mode=client"]:
            errors.append(f"{name}: --auth-mode=client만 (지금 {modes}. server면 로그인 없이 쓸 수 있음)")
    cm = next((d for d in docs if d.get("kind") == "ConfigMap"
               and d["metadata"]["name"].endswith("workflow-controller-configmap")), {})
    config = yaml.safe_load((cm.get("data") or {}).get("config") or "{}")
    if (config.get("workflowRestrictions") or {}).get("templateReferencing") != "Strict":
        errors.append("controller 설정: templateReferencing: Strict 필요 (없으면 화면에서 아무 이미지나 실행)")
    if not config.get("parallelism"):
        errors.append("controller 설정: parallelism 필요 (동시 실행 상한)")
    if not (((config.get("executor") or {}).get("resources") or {}).get("limits") or {}).get("memory"):
        errors.append("controller 설정: executor.resources.limits.memory 없음")
    return errors


def unknown_keys(where, got, allowed):
    return [f"{where}: 허용하지 않은 설정 {k}" for k in sorted(set(got) - allowed)]


def check_workflow_template(doc):
    spec, name = doc["spec"], f"WorkflowTemplate/{doc['metadata']['name']}"
    errors = unknown_keys(name, spec, TEMPLATE_SPEC_KEYS)
    if not (spec.get("synchronization") or {}).get("mutexes"):
        errors.append(f"{name}: synchronization.mutexes 필요 (Forbid는 예약 실행끼리만 막아 직접 실행과 겹침. mutex)")
    if spec.get("serviceAccountName") != "workflow-runner":
        errors.append(f"{name}: serviceAccountName은 workflow-runner")
    for t in spec.get("templates") or []:
        where = f"{name}/{t['name']}"
        errors += unknown_keys(where, t, TEMPLATE_KEYS)
        for step in (s for group in t.get("steps") or [] for s in group):
            errors += unknown_keys(f"{where}/{step.get('name')}", step, STEP_KEYS)
        if "container" not in t:
            continue
        c = t["container"]
        sec = (spec.get("securityContext") or {}) | (c.get("securityContext") or {})  # 컨테이너 설정이 우선
        errors += unknown_keys(where, c, STEP_CONTAINER_KEYS)
        if not t.get("activeDeadlineSeconds"):
            errors.append(f"{where}: activeDeadlineSeconds 필요 (멈춘 작업이 잠금을 계속 잡음)")
        for key in ("limits", "requests"):
            if not ((c.get("resources") or {}).get(key) or {}).get("memory"):
                errors.append(f"{where}: {key}.memory 없음")
        if sec.get("runAsNonRoot") is not True:
            errors.append(f"{where}: runAsNonRoot: true 필요")
        if not sec.get("readOnlyRootFilesystem"):
            errors.append(f"{where}: readOnlyRootFilesystem: true 필요")
        if sec.get("privileged") or (sec.get("capabilities") or {}).get("add"):
            errors.append(f"{where}: privileged·capabilities.add 금지")
        if not (VERSION_DIGEST.search(c.get("image", "")) or SHA_TAG.search(c.get("image", ""))):
            errors.append(f"{where}: 이미지는 버전(또는 커밋 SHA) 태그 + sha256 digest ({c.get('image')})")
    return errors


def check_cron_workflow(doc, templates):
    spec, name = doc["spec"], f"CronWorkflow/{doc['metadata']['name']}"
    workflow = spec.get("workflowSpec") or {}
    ref = workflow.get("workflowTemplateRef") or {}
    errors = []
    if spec.get("concurrencyPolicy") != "Forbid":
        errors.append(f"{name}: concurrencyPolicy: Forbid 필요")
    if not spec.get("timezone"):
        errors.append(f"{name}: timezone 필요 (없으면 UTC)")
    if set(workflow) != {"workflowTemplateRef"} or set(ref) != {"name"}:
        errors.append(f"{name}: workflowSpec에는 workflowTemplateRef.name만")
    elif ref["name"] not in templates:
        errors.append(f"{name}: 템플릿 {ref['name']}이 이 폴더에 없음")
    return errors


def check_argo_rbac(docs):
    errors = []
    for d in docs:
        name = (d.get("metadata") or {}).get("name")
        if d.get("kind") == "Role":
            got = {}
            for r in d.get("rules") or []:
                extra = set(r) - {"apiGroups", "resources", "verbs"}
                for key in ((g, res) for g in r.get("apiGroups") or [] for res in r.get("resources") or []):
                    got.setdefault(key, set()).update(r.get("verbs") or [], extra)
            if got != ARGO_ROLES.get(name):
                errors.append(f"Role/{name}: 권한이 정해진 것(ARGO_ROLES)과 다름")
        elif d.get("kind") == "RoleBinding":
            ref = d.get("roleRef") or {}
            if (name not in ARGO_ROLES or (ref.get("kind"), ref.get("name")) != ("Role", name)
                    or d.get("subjects") != [{"kind": "ServiceAccount", "name": name, "namespace": ARGO_NAMESPACE}]):
                errors.append(f"RoleBinding/{name}: 같은 이름의 Role과 {ARGO_NAMESPACE}의 같은 이름 계정만 이을 수 있음")
    return errors


def check_argo_network(docs):
    """작업 파드는 DNS와 쿠버네티스 API로만 나가고, 들어오는 것은 controller 지표뿐"""
    errors = check_policy_rules(docs, "Argo Workflows", ARGO_RULES)
    policies = [d for d in docs if d.get("kind") == "NetworkPolicy"]
    if not any(p["spec"].get("podSelector") == {} and set(p["spec"].get("policyTypes") or []) == {"Ingress", "Egress"}
               for p in policies):
        errors.append("NetworkPolicy: 네임스페이스의 모든 파드에 Ingress·Egress를 둘 다 제한하는 정책이 없음")
    errors += [f"NetworkPolicy/{p['metadata']['name']}: 들어오는 규칙은 controller 파드에만" for p in policies
               if p["spec"].get("ingress") and not picks_exactly(p["spec"].get("podSelector"), ARGO_CONTROLLER)]
    return errors


def check_argo_workflows_extras(docs):
    """argo-workflows 앱의 Kustomize 소스(차트 밖): 네임스페이스·계정·네트워크·작업 정의"""
    errors = check_kinds(docs, ARGO_EXTRA_KINDS) + check_namespace(docs) + check_argo_rbac(docs) + check_argo_network(docs)
    for d in (d for d in docs if d.get("kind") == "Namespace"):
        if d["metadata"]["name"] != ARGO_NAMESPACE:
            errors.append(f"Namespace/{d['metadata']['name']}: 이름은 {ARGO_NAMESPACE}")
        if (d["metadata"].get("labels") or {}).get("pod-security.kubernetes.io/enforce") not in ("baseline", "restricted"):
            errors.append(f"Namespace/{d['metadata']['name']}: pod-security.kubernetes.io/enforce: baseline 필요")
    templates = {d["metadata"]["name"] for d in docs if d.get("kind") == "WorkflowTemplate"}
    for d in docs:
        if d.get("kind") == "WorkflowTemplate":
            errors += check_workflow_template(d)
        elif d.get("kind") == "CronWorkflow":
            errors += check_cron_workflow(d, templates)
    return errors


CHECKS = {
    "argocd": check_argocd,
    "argo-workflows": check_argo_workflows,
    "argo-workflows-extras": check_argo_workflows_extras,
    "cloudflared": check_cloudflared,
    "monitoring": check_monitoring,
    "monitoring-extras": check_monitoring_extras,
    "root": check_root,
    "apps": check_apps,
    "app-prod": lambda docs: check_app(docs, chaos=False),
    "app-lab": lambda docs: check_app(docs, chaos=True),
}


def main(argv):
    if len(argv) != 2 or argv[1] not in CHECKS:
        print(f"사용: check_rendered.py <{'|'.join(CHECKS)}>", file=sys.stderr)
        return 2
    docs = [d for d in yaml.safe_load_all(sys.stdin) if d]
    if not docs:
        print("입력 매니페스트가 비어 있음")
        return 1
    errors = CHECKS[argv[1]](docs)
    for e in errors:
        print(e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
