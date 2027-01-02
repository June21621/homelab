# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml==6.0.3", "pytest==8.4.2"]
# ///
"""check_rendered.py의 monitoring·apps·argocd 검사 테스트. 작은 가짜 매니페스트로 확인한다.

사용: uv run --script scripts/test_check_rendered.py
"""

import base64
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parent))
import check_rendered as cr  # noqa: E402

DISCORD_FILE = "/etc/alertmanager/secrets/alertmanager-receivers/discord-webhook-url"
HC_FILE = "/etc/alertmanager/secrets/alertmanager-receivers/healthchecks-ping-url"

RES = {"requests": {"memory": "32Mi"}, "limits": {"memory": "64Mi"}}


def am_config(**over):
    """정상 Alertmanager 설정. over로 일부를 바꾼다."""
    cfg = {
        "route": {
            "receiver": "discord",
            "group_by": ["alertname", "namespace"],
            "routes": [
                {
                    "matchers": ['alertname="Watchdog"'],
                    "receiver": "healthchecks",
                    "group_wait": "0s",
                    "group_interval": "1m",
                    "repeat_interval": "1m",
                },
            ],
        },
        "receivers": [
            {"name": "null"},
            {"name": "discord", "discord_configs": [{"webhook_url_file": DISCORD_FILE, "send_resolved": True}]},
            {"name": "healthchecks", "webhook_configs": [{"url_file": HC_FILE, "send_resolved": False}]},
        ],
        "inhibit_rules": [
            {"source_matchers": ["severity = critical"], "target_matchers": ["severity =~ warning|info"],
             "equal": ["namespace", "alertname"]},
            {"source_matchers": ["alertname = AlertmanagerDiscordFailing"], "target_matchers": ["alertname = Watchdog"]},
        ],
    }
    cfg.update(over)
    return cfg


def am_secret(cfg):
    raw = yaml.safe_dump(cfg).encode()
    return {
        "kind": "Secret",
        "metadata": {"name": "alertmanager-monitoring-kube-prometheus-alertmanager"},
        "data": {"alertmanager.yaml": base64.b64encode(raw).decode()},
    }


HISTOGRAM_DROP = {
    "action": "drop",
    "sourceLabels": ["__name__"],
    "regex": "(apiserver_request_duration_seconds|apiserver_request_sli_duration_seconds|apiserver_request_body_size_bytes"
             "|apiserver_response_sizes|apiserver_watch_list_duration_seconds|apiserver_watch_cache_read_wait_seconds"
             "|etcd_request_duration_seconds)_bucket",
}


def apiserver_sm(relabelings):
    return {"kind": "ServiceMonitor", "metadata": {"name": "monitoring-kube-prometheus-apiserver"},
            "spec": {"endpoints": [{"port": "https", "metricRelabelings": relabelings}]}}


KUBELET_DEDUP = {"action": "drop", "sourceLabels": ["__name__"], "regex": "(apiserver|etcd)_.+"}
CHART_KUBELET_DEFAULT = {"action": "drop", "sourceLabels": ["__name__", "le"],
                         "regex": "(csi_operations|storage_operation_duration)_seconds_bucket;(0.25|2.5|15|25|120|600)(\\.0)?"}


def kubelet_sm(relabelings):
    return {"kind": "ServiceMonitor", "metadata": {"name": "monitoring-kube-prometheus-kubelet"},
            "spec": {"endpoints": [
                {"port": "https-metrics", "path": "/metrics", "metricRelabelings": relabelings},
                {"port": "https-metrics", "path": "/metrics/cadvisor", "metricRelabelings": []},
            ]}}


def good_docs(cfg=None):
    return [
        apiserver_sm([HISTOGRAM_DROP]),
        kubelet_sm([CHART_KUBELET_DEFAULT, KUBELET_DEDUP]),
        {"kind": "Prometheus", "metadata": {"name": "monitoring-kube-prometheus-prometheus"},
         "spec": {"retention": "7d", "resources": RES}},
        {"kind": "Alertmanager", "metadata": {"name": "monitoring-kube-prometheus-alertmanager"},
         "spec": {"resources": RES}},
        {"kind": "Deployment", "metadata": {"name": "monitoring-grafana"},
         "spec": {"template": {"spec": {"containers": [{"name": "grafana", "resources": RES}]}}}},
        {"kind": "PrometheusRule", "metadata": {"name": "monitoring-kube-prometheus-node.rules"},
         "spec": {"groups": [{"name": "node.rules", "rules": []}]}},
        am_secret(cfg or am_config()),
    ]


def test_good_monitoring_passes():
    assert cr.check_monitoring(good_docs()) == []


@pytest.mark.parametrize("kind", ["Prometheus", "Alertmanager"])
def test_cr_resources_required(kind):
    docs = good_docs()
    next(d for d in docs if d["kind"] == kind)["spec"].pop("resources")
    errors = cr.check_monitoring(docs)
    assert any(kind in e and "limits.memory" in e for e in errors), errors


def test_cr_sidecar_override_needs_limits():
    docs = good_docs()
    prom = next(d for d in docs if d["kind"] == "Prometheus")
    prom["spec"]["containers"] = [{"name": "config-reloader", "resources": {"requests": {"memory": "16Mi"}}}]
    errors = cr.check_monitoring(docs)
    assert any("config-reloader" in e for e in errors), errors


@pytest.mark.parametrize("alert", ["AlertmanagerFailedToSendAlerts", "AlertmanagerClusterFailedToSendAlerts"])
def test_noisy_default_alertmanager_alerts_disabled(alert):
    """기본 규칙은 15분 창에서 실패 1%만 넘어도 울린다 → Watchdog 핑(1분 1회) 한 번 실패에 warning+critical.
    defaultRules.disabled로 끄고 rules/alertmanager.yaml의 AlertmanagerDiscordFailing으로 대신한다(2026-12-16)"""
    docs = good_docs() + [{"kind": "PrometheusRule", "metadata": {"name": "monitoring-kube-prometheus-alertmanager.rules"},
                           "spec": {"groups": [{"name": "alertmanager.rules", "rules": [{"alert": alert, "expr": "1"}]}]}}]
    errors = cr.check_monitoring(docs)
    assert any(alert in e for e in errors), errors


@pytest.mark.parametrize("name", [
    "monitoring-kube-prometheus-kube-etcd",
    "monitoring-kube-prometheus-kube-scheduler",
    "monitoring-kube-prometheus-kube-controller-manager",
    "monitoring-kube-prometheus-kube-proxy",
])
@pytest.mark.parametrize("kind", ["Service", "ServiceMonitor"])
def test_disabled_scrape_targets(kind, name):
    docs = good_docs() + [{"kind": kind, "metadata": {"name": name}}]
    errors = cr.check_monitoring(docs)
    assert any(name in e for e in errors), errors


@pytest.mark.parametrize("group", [
    "etcd", "kube-scheduler.rules", "kubernetes-system-controller-manager", "kubernetes-system-scheduler",
    "kubernetes-system-kube-proxy", "kube-apiserver-burnrate.rules", "kube-apiserver-histogram.rules",
    "kube-apiserver-slos", "kube-apiserver-availability.rules", "windows.node.rules",
])
def test_disabled_rule_groups(group):
    docs = good_docs() + [{"kind": "PrometheusRule", "metadata": {"name": "x"},
                           "spec": {"groups": [{"name": group, "rules": []}]}}]
    errors = cr.check_monitoring(docs)
    assert any(group in e for e in errors), errors


def test_kept_rule_group_passes():
    docs = good_docs() + [{"kind": "PrometheusRule", "metadata": {"name": "x"},
                           "spec": {"groups": [{"name": "kubernetes-system-apiserver", "rules": []}]}}]
    assert cr.check_monitoring(docs) == []


@pytest.mark.parametrize("receiver", [
    {"name": "discord", "discord_configs": [{"webhook_url": "https://discord.com/api/webhooks/1/x"}]},
    {"name": "healthchecks", "webhook_configs": [{"url": "https://hc-ping.com/uuid"}]},
    {"name": "discord", "discord_configs": [{"webhook_url_file": "/etc/alertmanager/secrets/typo/discord"}]},
    {"name": "healthchecks", "webhook_configs": [{"url_file": "/tmp/hc"}]},
])
def test_alertmanager_urls_only_from_files(receiver):
    cfg = am_config()
    cfg["receivers"] = [r for r in cfg["receivers"] if r["name"] != receiver["name"]] + [receiver]
    errors = cr.check_monitoring(good_docs(cfg))
    assert errors, "URL 리터럴이나 잘못된 파일 경로를 통과시킴"


def test_discord_failure_stops_watchdog():
    """Discord가 막히면 그 사실도 Discord로는 못 알린다 → Watchdog 핑을 멈춰 healthchecks.io가 이메일을 보내게 한다"""
    cfg = am_config()
    cfg["inhibit_rules"] = cfg["inhibit_rules"][:1]
    assert any("Watchdog" in e for e in cr.check_monitoring(good_docs(cfg)))


def test_watchdog_inhibit_has_no_equal():
    """equal에 라벨을 적으면 두 알림의 값이 달라(namespace 등) 핑이 멈추지 않는다"""
    cfg = am_config()
    cfg["inhibit_rules"][1]["equal"] = ["namespace"]
    assert any("Watchdog" in e for e in cr.check_monitoring(good_docs(cfg)))


def test_default_inhibit_rules_kept():
    """inhibit_rules를 적으면 차트 기본 목록이 통째로 바뀐다 → critical이 같은 warning을 눌러 주는 규칙을 다시 적어야 한다"""
    cfg = am_config()
    cfg["inhibit_rules"] = cfg["inhibit_rules"][1:]
    assert any("critical" in e for e in cr.check_monitoring(good_docs(cfg)))


def test_alertmanager_config_missing():
    docs = [d for d in good_docs() if d["kind"] != "Secret"]
    assert any("alertmanager.yaml" in e for e in cr.check_monitoring(docs))


@pytest.mark.parametrize("key,value", [("group_interval", "5m"), ("repeat_interval", "4h"), ("group_wait", "30s")])
def test_watchdog_route_every_minute(key, value):
    cfg = am_config()
    cfg["route"]["routes"][0][key] = value
    errors = cr.check_monitoring(good_docs(cfg))
    assert any("Watchdog" in e for e in errors), errors


def test_watchdog_route_missing():
    cfg = am_config()
    cfg["route"]["routes"] = []
    assert any("Watchdog" in e for e in cr.check_monitoring(good_docs(cfg)))


def test_retention():
    docs = good_docs()
    next(d for d in docs if d["kind"] == "Prometheus")["spec"]["retention"] = "15d"
    assert any("retention" in e for e in cr.check_monitoring(docs))


def root_apps():
    """실제 gitops/root/의 앱 정의. 각 테스트가 한 군데만 바꾼다"""
    root = Path(__file__).parent.parent / "gitops/root"
    return {f.stem: yaml.safe_load(f.read_text(encoding="utf-8")) for f in sorted(root.glob("*.yaml"))}


def test_root_apps_pass():
    assert cr.check_apps(list(root_apps().values())) == []


def test_monitoring_app_no_finalizer():
    apps = root_apps()
    apps["monitoring"]["metadata"]["finalizers"] = [cr.FINALIZER]
    assert any("monitoring" in e for e in cr.check_apps(list(apps.values())))


def _inline_values(apps):
    apps["monitoring"]["spec"]["sources"][0]["helm"]["valuesObject"] = {"grafana": {"ingress": {"enabled": True}}}


ROOT_BREAKS = {
    "앱이 아닌 리소스": lambda a: a.update(x={"kind": "Ingress", "metadata": {"name": "x", "namespace": "monitoring"}}),
    "List로 감싼 리소스": lambda a: a.update(x={"kind": "List", "items": []}),
    "종류 없는 파일": lambda a: a.update(x={"name": "chart"}),
    "values를 앱 정의에 직접": _inline_values,
    "다른 values 파일": lambda a: a["argocd"]["spec"]["sources"][0]["helm"].update(valueFiles=["$values/other.yaml"]),
    "다른 차트": lambda a: a["monitoring"]["spec"]["sources"][0].update(chart="other"),
    "다른 차트 저장소": lambda a: a["argocd"]["spec"]["sources"][0].update(repoURL="https://example.com/charts"),
    "다른 Git 저장소": lambda a: a["portfolio-prod"]["spec"]["source"].update(repoURL="https://github.com/other/repo.git"),
    "다른 브랜치": lambda a: a["portfolio-prod"]["spec"]["source"].update(targetRevision="dev"),
    "검사하지 않는 폴더": lambda a: a["portfolio-lab"]["spec"]["source"].update(path="gitops/apps/new"),
    "플랫폼 폴더를 서비스 앱이": lambda a: a["portfolio-lab"]["spec"]["source"].update(path="gitops/platform/monitoring"),
    "앱 정의에서 kustomize 덮어쓰기": lambda a: a["portfolio-prod"]["spec"]["source"].update(kustomize={"images": ["x"]}),
    "관리 네임스페이스에 서비스 앱": lambda a: a["portfolio-lab"]["spec"]["destination"].update(namespace="argocd"),
    "다른 클러스터": lambda a: a["portfolio-lab"]["spec"]["destination"].update(server="https://10.0.0.1"),
    "source와 sources 함께": lambda a: a["argocd"]["spec"].update(source={"repoURL": "https://example.com", "path": "x"}),
}


@pytest.mark.parametrize("name", ROOT_BREAKS)
def test_root_folder_only_known_apps(name):
    """gitops/root에 넣은 것은 그대로 클러스터에 적용된다 → 검사하는 곳만 가리키는 Application만 둔다"""
    apps = root_apps()
    ROOT_BREAKS[name](apps)
    assert cr.check_apps(list(apps.values()))


@pytest.mark.parametrize("relabelings", [
    [],  # drop 없음
    [{**HISTOGRAM_DROP, "action": "keep"}],  # drop이 아님
    [{**HISTOGRAM_DROP, "regex": "(apiserver_request_duration_seconds)_bucket"}],  # 7종 중 1종만
    [{**HISTOGRAM_DROP, "sourceLabels": ["__name__", "le"]}],  # 차트 기본처럼 일부 구간(le)만 버림
])
def test_apiserver_histograms_dropped(relabelings):
    """6-4: API 서버·etcd 응답 시간 히스토그램 7종(시계열의 53%)은 아무 규칙도 안 쓴다 → 수집 단계에서 통째로 버린다"""
    docs = [d for d in good_docs() if d["kind"] != "ServiceMonitor"] + [apiserver_sm(relabelings)]
    errors = cr.check_monitoring(docs)
    assert any("히스토그램" in e for e in errors), errors


def test_apiserver_servicemonitor_missing():
    docs = [d for d in good_docs() if d["metadata"]["name"] != "monitoring-kube-prometheus-apiserver"]
    assert any("apiserver" in e for e in cr.check_monitoring(docs))


def without_kubelet(docs):
    return [d for d in docs if d["metadata"]["name"] != "monitoring-kube-prometheus-kubelet"]


@pytest.mark.parametrize("relabelings", [
    [CHART_KUBELET_DEFAULT],  # 중복 drop 없음
    [CHART_KUBELET_DEFAULT, {**KUBELET_DEDUP, "regex": "apiserver_.+"}],  # etcd_ 중복이 남음
    [CHART_KUBELET_DEFAULT, {**KUBELET_DEDUP, "action": "keep"}],
])
def test_kubelet_duplicates_dropped(relabelings):
    """k3s는 kubelet 지표 주소가 같은 프로세스의 apiserver_·etcd_ 지표까지 내보낸다 → kubelet 쪽 사본은 버린다(원본은 apiserver job)"""
    docs = without_kubelet(good_docs()) + [kubelet_sm(relabelings)]
    errors = cr.check_monitoring(docs)
    assert any("중복" in e for e in errors), errors


def test_kubelet_dedup_keeps_kubelet_metrics():
    """너무 넓게 버리면 kubelet 고유 지표(노드·파드 상태)까지 사라진다"""
    wide = {**KUBELET_DEDUP, "regex": ".+"}
    docs = without_kubelet(good_docs()) + [kubelet_sm([CHART_KUBELET_DEFAULT, wide])]
    errors = cr.check_monitoring(docs)
    assert any("kubelet 고유" in e for e in errors), errors


def test_kubelet_chart_default_drop_kept():
    """kubelet metricRelabelings를 values에 쓰면 차트 기본 목록을 대체한다 → 기본 drop(저장소 작업 히스토그램)도 함께 있어야 함"""
    docs = without_kubelet(good_docs()) + [kubelet_sm([KUBELET_DEDUP])]
    errors = cr.check_monitoring(docs)
    assert any("csi_operations" in e for e in errors), errors


def test_argocd_has_no_servicemonitor():
    """ArgoCD 차트는 ServiceMonitor를 만들면 안 된다: Terraform이 같은 values로 빈 클러스터(CRD 없음)에 설치한다 (§3.6)"""
    sm = {"kind": "ServiceMonitor", "metadata": {"name": "argocd-application-controller"}}
    errors = cr.check_argocd([sm])
    assert any("ServiceMonitor" in e for e in errors), errors


def test_argocd_metrics_services_required():
    """지표 수집(6-3b)은 ArgoCD 차트가 만든 지표 Service를 고른다"""
    errors = cr.check_argocd([])
    for name in cr.ARGOCD_METRICS_SERVICES:
        assert any(name in e for e in errors), errors


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


# --- 7-5 "Ingress = 공개" (7단계 설계 §3.7) ---
# Tunnel이 모든 요청을 Traefik으로 넘기므로, 공개 리소스를 하나 만들면 곧 인터넷 공개다

OPEN_PATHS = {("/", "Exact"), ("/assets", "Prefix")}


def use_example_domain(monkeypatch):
    monkeypatch.setattr(cr, "PUBLIC_DOMAIN", "example.com")
    monkeypatch.setattr(cr, "PUBLIC_PATHS", {"example.com": OPEN_PATHS, "www.example.com": OPEN_PATHS}, raising=False)


def public_doc(kind, name="x", **spec):
    api = {"Ingress": "networking.k8s.io/v1", "Service": "v1",
           "Gateway": "gateway.networking.k8s.io/v1", "HTTPRoute": "gateway.networking.k8s.io/v1"}.get(kind, "traefik.io/v1alpha1")
    return {"apiVersion": api, "kind": kind, "metadata": {"name": name}, "spec": spec}


def ingress(*hosts, cls="traefik", name="portfolio", paths=(("/", "Exact"),)):
    http = {"paths": [{"path": p, "pathType": t} for p, t in paths]}
    spec = {"rules": [({"host": h} if h is not None else {}) | {"http": http} for h in hosts]}
    if cls is not None:
        spec["ingressClassName"] = cls
    return public_doc("Ingress", name, **spec)


PUBLIC_DOCS = [
    public_doc("Ingress"),
    public_doc("IngressRoute"),
    public_doc("IngressRouteTCP"),
    public_doc("IngressRouteUDP"),
    public_doc("Gateway"),
    public_doc("HTTPRoute"),
    public_doc("Service", type="LoadBalancer"),
    public_doc("Service", type="NodePort"),
    public_doc("Service", type="ExternalName", externalName="argocd-server.argocd.svc.cluster.local"),
    public_doc("Service", externalIPs=["192.168.35.235"]),
    public_doc("TCPRoute"),
    public_doc("TLSRoute"),
    public_doc("UDPRoute"),
    public_doc("GRPCRoute"),
    public_doc("HelmChart"),
    public_doc("HelmChartConfig"),
]


@pytest.mark.parametrize("doc", PUBLIC_DOCS, ids=lambda d: d["kind"] + d["spec"].get("type", "") + ("externalIPs" if "externalIPs" in d["spec"] else ""))
def test_public_kinds_forbidden_in_admin_apps(doc):
    """Helm values 한 줄(server.ingress.enabled 등)로 ArgoCD·Grafana가 공개되는 실수를 막는다"""
    assert any("공개 리소스" in e for e in cr.check_argocd([doc])), "argocd"
    assert any("공개 리소스" in e for e in cr.check_monitoring(good_docs() + [doc])), "monitoring"


@pytest.mark.parametrize("svc_type", [None, "ClusterIP"])
def test_clusterip_service_allowed(svc_type):
    doc = public_doc("Service", **({"type": svc_type} if svc_type else {}))
    assert cr.check_no_public([doc]) == []


def test_lab_ingressroute_rejected():
    """lab은 chaos(/chaos/memory·/chaos/crash)가 켜져 있어 공개하면 아무나 노드를 넘어뜨린다"""
    assert any("공개 리소스" in e for e in cr.check_app([public_doc("IngressRoute", "lab")], chaos=True))


def test_prod_without_ingress_passes(monkeypatch):
    use_example_domain(monkeypatch)
    assert cr.check_prod_ingress([]) == []


def test_prod_ingress_without_domain_rejected(monkeypatch):
    """도메인을 정하기 전(PUBLIC_DOMAIN = None)에는 prod Ingress도 막는다 — 안전한 기본값"""
    monkeypatch.setattr(cr, "PUBLIC_DOMAIN", None)
    assert cr.check_prod_ingress([ingress("example.com")])


@pytest.mark.parametrize("host", ["example.com", "www.example.com"])
def test_prod_ingress_allowed_hosts(monkeypatch, host):
    use_example_domain(monkeypatch)
    assert cr.check_prod_ingress([ingress(host)]) == []


@pytest.mark.parametrize("host", ["a.b.example.com", "*.example.com", "example.com.evil.net", "evilexample.com", None])
def test_prod_ingress_bad_hosts(monkeypatch, host):
    """무료 인증서는 도메인과 한 단계 아래까지. 와일드카드·다른 도메인·Host 없음(모든 이름 받음) 금지"""
    use_example_domain(monkeypatch)
    assert cr.check_prod_ingress([ingress(host)])


@pytest.mark.parametrize("cls", [None, "nginx"])
def test_prod_ingress_class_required(monkeypatch, cls):
    use_example_domain(monkeypatch)
    assert cr.check_prod_ingress([ingress("example.com", cls=cls)])


@pytest.mark.parametrize("doc", [public_doc("IngressRoute"), public_doc("Service", type="NodePort")], ids=["IngressRoute", "NodePort"])
def test_prod_other_public_kinds_rejected(monkeypatch, doc):
    """prod도 Ingress만. Traefik 전용 IngressRoute 등은 검사 우회 통로가 된다"""
    use_example_domain(monkeypatch)
    assert cr.check_prod_ingress([doc])


def test_prod_check_wired_into_app(monkeypatch):
    monkeypatch.setattr(cr, "PUBLIC_DOMAIN", None)
    assert any("Ingress" in e for e in cr.check_app([ingress("example.com")], chaos=False))


# --- 7-7 cloudflared (7단계 설계 §3.6·§3.8) ---
PRIVATE_RANGES = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16"]


def ns_peer(namespace, pod_labels=None):
    peer = {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": namespace}}}
    return peer | ({"podSelector": {"matchLabels": pod_labels}} if pod_labels else {})


def cloudflared_docs():
    """정상 배포. 각 테스트가 한 군데만 망가뜨린다"""
    return [
        {"kind": "Namespace", "metadata": {"name": "cloudflared"}},
        {"kind": "Deployment", "metadata": {"name": "cloudflared"}, "spec": {
            "strategy": {"rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}},
            "template": {"spec": {
                "automountServiceAccountToken": False,
                "securityContext": {"runAsNonRoot": True},
                "containers": [{"name": "cloudflared", "resources": RES,
                                "image": "cloudflare/cloudflared:2026.12.0@sha256:" + "a" * 64,
                                "securityContext": {"readOnlyRootFilesystem": True}}]}}}},
        {"kind": "Service", "metadata": {"name": "cloudflared-metrics"}, "spec": {"type": "ClusterIP"}},
        {"kind": "NetworkPolicy", "metadata": {"name": "cloudflared"}, "spec": {
            "podSelector": {}, "policyTypes": ["Ingress", "Egress"],
            "ingress": [{"from": [ns_peer("monitoring")], "ports": [{"protocol": "TCP", "port": 2000}]}],
            "egress": [
                {"to": [ns_peer("kube-system", {"app.kubernetes.io/name": "traefik"})], "ports": [{"protocol": "TCP", "port": 8000}]},
                {"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": list(PRIVATE_RANGES)}}],
                 "ports": [{"protocol": "UDP", "port": 7844}, {"protocol": "TCP", "port": 7844}, {"protocol": "TCP", "port": 443}]},
                {"to": [ns_peer("kube-system", {"k8s-app": "kube-dns"})],
                 "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]},
            ]}},
    ]


def by_kind(docs, kind):
    return next(d for d in docs if d["kind"] == kind)


def test_cloudflared_good_passes():
    assert cr.check_cloudflared(cloudflared_docs()) == []


def _container(docs):
    return by_kind(docs, "Deployment")["spec"]["template"]["spec"]["containers"][0]


CLOUDFLARED_BREAKS = {
    "limits 없음": (lambda d: _container(d).pop("resources"), "limits.memory"),
    "공개 리소스": (lambda d: d.append(public_doc("Ingress")), "공개 리소스"),
    "NetworkPolicy 없음": (lambda d: d.remove(by_kind(d, "NetworkPolicy")), "NetworkPolicy"),
    "root 실행": (lambda d: by_kind(d, "Deployment")["spec"]["template"]["spec"].pop("securityContext"), "runAsNonRoot"),
    "쓰기 가능한 루트": (lambda d: _container(d).pop("securityContext"), "readOnlyRootFilesystem"),
    "digest 없음": (lambda d: _container(d).update(image="cloudflare/cloudflared:2026.12.0"), "digest"),
    "latest 태그": (lambda d: _container(d).update(image="cloudflare/cloudflared:latest@sha256:" + "a" * 64), "digest"),
    "maxUnavailable": (lambda d: by_kind(d, "Deployment")["spec"].pop("strategy"), "maxUnavailable"),
    "API 토큰 마운트": (lambda d: by_kind(d, "Deployment")["spec"]["template"]["spec"].pop("automountServiceAccountToken"), "automount"),
    "Namespace 없음": (lambda d: d.remove(by_kind(d, "Namespace")), "Namespace"),
}


@pytest.mark.parametrize("name", CLOUDFLARED_BREAKS)
def test_cloudflared_checks(name):
    breaker, expected = CLOUDFLARED_BREAKS[name]
    docs = cloudflared_docs()
    breaker(docs)
    errors = cr.check_cloudflared(docs)
    assert any(expected in e for e in errors), errors


# Tunnel 규칙은 Cloudflare 쪽에 있어 Git 검사를 건너뛰고 바뀔 수 있다. NetworkPolicy가 두 번째 벽이다
POLICY_BREAKS = {
    "일부 파드만": lambda s: s.update(podSelector={"matchLabels": {"app": "other"}}),
    "Egress 제한 없음": lambda s: s.update(policyTypes=["Ingress"]),
    "Ingress 제한 없음": lambda s: s.update(policyTypes=["Egress"]),
    "대상 없는 egress": lambda s: s["egress"].append({"ports": [{"port": 443}]}),
    "포트 없는 egress": lambda s: s["egress"][0].pop("ports"),
    "사설 대역 허용": lambda s: s["egress"][1]["to"][0]["ipBlock"].update({"except": PRIVATE_RANGES[:2]}),
    "모든 파드의 8080": lambda s: s["egress"].append({"to": [{"namespaceSelector": {}}], "ports": [{"port": 8080}]}),
    "Traefik 말고 argocd로": lambda s: s["egress"][0].update(to=[ns_peer("argocd")]),
    "포트 범위": lambda s: s["egress"][0]["ports"][0].update(endPort=65535),
    "인터넷 포트 추가": lambda s: s["egress"][1]["ports"].append({"port": 22}),
    "아무 파드나 들어옴": lambda s: s["ingress"].append({"from": [{"namespaceSelector": {}}]}),
    "클라우드 메타데이터 주소": lambda s: s["egress"][1]["to"][0]["ipBlock"]["except"].remove("169.254.0.0/16"),
    "사설 대역 직접 허용": lambda s: s["egress"][1]["to"][0].update(ipBlock={"cidr": "192.168.35.0/24"}),
}


@pytest.mark.parametrize("name", POLICY_BREAKS)
def test_cloudflared_policy_checks(name):
    docs = cloudflared_docs()
    POLICY_BREAKS[name](by_kind(docs, "NetworkPolicy")["spec"])
    errors = cr.check_cloudflared(docs)
    assert any("NetworkPolicy" in e for e in errors), errors


def test_public_domain_matches_terraform():
    """검사기의 도메인과 Cloudflare 모듈의 도메인이 어긋나면 엉뚱한 Host가 허용된다"""
    tf = (Path(__file__).parent.parent / "terraform/cloudflare/variables.tf").read_text(encoding="utf-8")
    assert f'default     = "{cr.PUBLIC_DOMAIN}"' in tf


# 공개하는 앱이 뚫려도 파드 안에서 ArgoCD·kube API·집 안 기기로 못 넘어가게 (7-7)
def traefik_peer(pod_selector):
    return {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}}, "podSelector": pod_selector}


def app_policy(**over):
    spec = {"podSelector": {}, "policyTypes": ["Ingress", "Egress"],
            "ingress": [{"from": [traefik_peer({"matchLabels": {"app.kubernetes.io/name": "traefik"}})],
                         "ports": [{"port": 8000}]}]}
    spec.update(over)
    return {"kind": "NetworkPolicy", "metadata": {"name": "portfolio"}, "spec": spec}


@pytest.mark.parametrize("chaos", [False, True], ids=["prod", "lab"])
def test_app_needs_isolation_policy(chaos):
    assert any("NetworkPolicy" in e for e in cr.check_app([], chaos=chaos))
    assert not any("NetworkPolicy" in e for e in cr.check_app([app_policy()], chaos=chaos))


@pytest.mark.parametrize("over", [
    {"ingress": [{"from": [traefik_peer({"matchLabels": {"app.kubernetes.io/name": "traefik"}}), {"namespaceSelector": {}}]}]},
    {"ingress": [{"from": [traefik_peer({})]}]},
    {"egress": [{"to": [{"namespaceSelector": {}}], "ports": [{"port": 8080}]}]},
    {"ingress": [{"ports": [{"port": 8000}]}]},
    {"egress": [{}]},
    {"policyTypes": ["Ingress"]},
], ids=["Traefik과 모든 파드", "kube-system 모든 파드", "다른 파드로 나감", "아무나 들어옴", "어디로든 나감", "나가는 제한 없음"])
def test_app_policy_must_restrict(over):
    assert any("NetworkPolicy" in e for e in cr.check_app([app_policy(**over)], chaos=False))


@pytest.mark.parametrize("selector,ok", [
    ({"matchLabels": {"app.kubernetes.io/name": "traefik"}}, True),
    ({"matchExpressions": [{"key": "app.kubernetes.io/name", "operator": "In", "values": ["traefik"]}]}, True),
    ({"matchLabels": {"app.kubernetes.io/name": "portfolio"}}, False),
], ids=["라벨", "식", "라벨이 앱 이름으로 바뀜"])
def test_app_policy_lets_traefik_in(selector, ok):
    """kustomize labels(includeSelectors)가 출처의 matchLabels까지 앱 이름으로 덮어써 Traefik이 막힌다(2026-12-31 병합 전 발견)"""
    docs = [app_policy(ingress=[{"from": [traefik_peer(selector)], "ports": [{"port": 8000}]}])]
    assert any("Traefik" in e for e in cr.check_app(docs, chaos=False)) is not ok


@pytest.mark.parametrize("paths,ok", [
    ([("/", "Exact")], True),
    ([("/", "Exact"), ("/assets", "Prefix")], True),
    ([("/", "Prefix")], False),
    ([("/", "Exact"), ("/", "Prefix")], False),
    ([("/", "ImplementationSpecific")], False),
    ([("/", "Exact"), ("/version", "Exact")], False),
    ([("/metrics", "Prefix")], False),
    ([("/assets", "Exact")], False),
    ([(None, "Prefix")], False),
    ([], False),
], ids=["첫 화면만", "첫 화면+자산 폴더", "전부", "섞어서 전부", "해석이 컨트롤러 마음대로", "버전 주소", "지표 주소", "표와 방식이 다름", "경로 없음", "규칙에 경로 없음"])
def test_prod_ingress_opens_listed_paths_only(monkeypatch, paths, ok):
    """앱의 모든 주소가 아니라 화면에 필요한 주소만 연다(사용자 2026-12-31). /version·/healthz 등은 밖에서 404"""
    use_example_domain(monkeypatch)
    assert (cr.check_prod_ingress([ingress("example.com", paths=paths)]) == []) is ok


def test_argocd_ingress_health_override():
    """Tunnel 방식은 Ingress에 외부 주소가 생기지 않아, 기본 판정이면 앱이 영원히 Progressing이다(2026-12-31 공개 직후 발견)"""
    key = "resource.customizations.health.networking.k8s.io_Ingress"
    cm = {"kind": "ConfigMap", "metadata": {"name": "argocd-cm"}, "data": {}}
    assert any(key in e for e in cr.check_argocd([cm]))
    cm["data"][key] = 'hs = {}\nhs.status = "Healthy"\nreturn hs\n'
    assert not any(key in e for e in cr.check_argocd([cm]))


# --- 7-9b 앱이 만들 수 있는 것 (7단계 최종 리뷰) ---
def app_docs(chaos=False):
    """정상 앱. 각 테스트가 한 군데만 망가뜨린다"""
    env = [{"name": "CHAOS_ENABLED", "value": "true"}] if chaos else []
    return [
        {"kind": "Namespace", "metadata": {"name": "portfolio"}},
        {"kind": "Service", "metadata": {"name": "portfolio", "namespace": "portfolio"}, "spec": {}},
        {"kind": "Deployment", "metadata": {"name": "portfolio", "namespace": "portfolio"}, "spec": {"template": {"spec": {
            "securityContext": {"runAsNonRoot": True},
            "containers": [{"name": "app", "resources": RES, "env": env, "ports": [{"containerPort": 8000}],
                            "image": "ghcr.io/x/y:" + "a" * 40 + "@sha256:" + "b" * 64,
                            "securityContext": {"readOnlyRootFilesystem": True}}]}}}},
        app_policy(),
    ]


@pytest.mark.parametrize("chaos", [False, True], ids=["prod", "lab"])
def test_app_good_passes(chaos):
    assert cr.check_app(app_docs(chaos), chaos=chaos) == []


def _pod(docs):
    return by_kind(docs, "Deployment")["spec"]["template"]["spec"]


APP_BREAKS = {
    "단독 Pod": lambda d: d.append({"kind": "Pod", "metadata": {"name": "p"}, "spec": {"containers": []}}),
    "CronJob": lambda d: d.append({"kind": "CronJob", "metadata": {"name": "p"}, "spec": {}}),
    "권한 부여": lambda d: d.append({"kind": "ClusterRoleBinding", "metadata": {"name": "p"}}),
    "다른 앱 정의": lambda d: d.append({"kind": "Application", "metadata": {"name": "p"}}),
    "노드 네트워크": lambda d: _pod(d).update(hostNetwork=True),
    "노드 프로세스": lambda d: _pod(d).update(hostPID=True),
    "노드 포트": lambda d: _container(d)["ports"][0].update(hostPort=8000),
    "노드 폴더": lambda d: _pod(d).update(volumes=[{"name": "h", "hostPath": {"path": "/"}}]),
    "다른 네임스페이스": lambda d: by_kind(d, "Service")["metadata"].update(namespace="monitoring"),
    "관리 네임스페이스": lambda d: by_kind(d, "Namespace")["metadata"].update(name="kube-system"),
}


@pytest.mark.parametrize("chaos", [False, True], ids=["prod", "lab"])
@pytest.mark.parametrize("name", APP_BREAKS)
def test_app_allowed_resources_only(name, chaos):
    docs = app_docs(chaos)
    APP_BREAKS[name](docs)
    assert cr.check_app(docs, chaos=chaos)


def test_prod_chaos_from_reference_rejected():
    """값을 ConfigMap 참조로 넣으면 켜졌는지 알 수 없다"""
    docs = app_docs()
    _container(docs)["env"] = [{"name": "CHAOS_ENABLED", "valueFrom": {"configMapKeyRef": {"name": "c", "key": "k"}}}]
    assert any("CHAOS_ENABLED" in e for e in cr.check_app(docs, chaos=False))


@pytest.mark.parametrize("kind,ok", [("ServiceMonitor", True), ("PrometheusRule", True), ("Ingress", False), ("Service", False), ("Deployment", False)])
def test_monitoring_extras(kind, ok):
    """monitoring 앱의 Kustomize 소스(차트 밖)에는 수집 설정과 알림 규칙만"""
    assert (cr.CHECKS["monitoring-extras"]([{"kind": kind, "metadata": {"name": "x"}, "spec": {}}]) == []) is ok


# --- 7.5 Argo Workflows (7.5단계 설계 §3) ---
ARGO_CTRL = {"app.kubernetes.io/name": "argo-workflows-workflow-controller"}


def argo_chart_docs():
    """차트 렌더링 결과 중 검사에 필요한 부분. 각 테스트가 한 군데만 망가뜨린다"""
    config = {"parallelism": 2, "executor": {"resources": RES}, "workflowRestrictions": {"templateReferencing": "Strict"}}

    def deploy(name, args):
        return {"kind": "Deployment", "metadata": {"name": name, "namespace": "data-workflows"}, "spec": {"template": {"spec": {
            "containers": [{"name": name, "resources": RES, "args": args}]}}}}
    return [
        {"kind": "ConfigMap", "metadata": {"name": "argo-workflows-workflow-controller-configmap", "namespace": "data-workflows"},
         "data": {"config": yaml.safe_dump(config)}},
        {"kind": "CustomResourceDefinition", "metadata": {"name": "workflows.argoproj.io"}},
        {"kind": "Role", "metadata": {"name": "argo-workflows-server", "namespace": "data-workflows"}, "rules": []},
        {"kind": "Service", "metadata": {"name": "argo-workflows-server", "namespace": "data-workflows"}, "spec": {"type": "ClusterIP"}},
        deploy("argo-workflows-workflow-controller", ["--loglevel", "info", "--namespaced"]),
        deploy("argo-workflows-server", ["server", "--auth-mode=client", "--secure=false", "--namespaced"]),
    ]


def named(docs, kind, name):
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


def _argo_args(docs, name):
    return named(docs, "Deployment", name)["spec"]["template"]["spec"]["containers"][0]["args"]


def _argo_config(change):
    def apply(docs):
        data = by_kind(docs, "ConfigMap")["data"]
        config = yaml.safe_load(data["config"])
        change(config)
        data["config"] = yaml.safe_dump(config)
    return apply


ARGO_CHART_BREAKS = {
    "클러스터 전체 권한": (lambda d: d.append({"kind": "ClusterRole", "metadata": {"name": "x"}}), "ClusterRole"),
    "클러스터 전체 권한 연결": (lambda d: d.append({"kind": "ClusterRoleBinding", "metadata": {"name": "x"}}), "ClusterRoleBinding"),
    "화면 공개": (lambda d: d.append(public_doc("Ingress")), "공개 리소스"),
    "노드 포트": (lambda d: by_kind(d, "Service")["spec"].update(type="NodePort"), "공개 리소스"),
    "다른 네임스페이스": (lambda d: by_kind(d, "Role")["metadata"].update(namespace="argocd"), "argocd"),
    "controller가 전체를 봄": (lambda d: _argo_args(d, "argo-workflows-workflow-controller").remove("--namespaced"), "--namespaced"),
    "server가 전체를 봄": (lambda d: _argo_args(d, "argo-workflows-server").remove("--namespaced"), "--namespaced"),
    "토큰 없이 로그인": (lambda d: _argo_args(d, "argo-workflows-server").append("--auth-mode=server"), "auth-mode"),
    "로그인 방식 없음": (lambda d: _argo_args(d, "argo-workflows-server").remove("--auth-mode=client"), "auth-mode"),
    "아무 작업이나 실행": (_argo_config(lambda c: c.pop("workflowRestrictions")), "templateReferencing"),
    "동시 실행 제한 없음": (_argo_config(lambda c: c.pop("parallelism")), "parallelism"),
    "executor 제한 없음": (_argo_config(lambda c: c.pop("executor")), "executor"),
    "설정 없음": (lambda d: d.remove(by_kind(d, "ConfigMap")), "templateReferencing"),
    "메모리 상한 없음": (lambda d: _container(d).pop("resources"), "limits.memory"),
    "노드 네트워크": (lambda d: _pod(d).update(hostNetwork=True), "hostNetwork"),
}


def test_argo_chart_good_passes():
    assert cr.CHECKS["argo-workflows"](argo_chart_docs()) == []


@pytest.mark.parametrize("name", ARGO_CHART_BREAKS)
def test_argo_chart_breaks(name):
    breaker, expected = ARGO_CHART_BREAKS[name]
    docs = argo_chart_docs()
    breaker(docs)
    errors = cr.CHECKS["argo-workflows"](docs)
    assert any(expected in e for e in errors), errors


def smoke_template():
    return {"kind": "WorkflowTemplate", "metadata": {"name": "smoke"}, "spec": {
        "entrypoint": "main", "serviceAccountName": "workflow-runner",
        "synchronization": {"mutexes": [{"name": "smoke"}]},
        "securityContext": {"runAsNonRoot": True, "runAsUser": 65534},
        "templates": [
            {"name": "main", "steps": [[{"name": "run", "template": "run"}], [{"name": "approve", "template": "approve"}]]},
            {"name": "approve", "suspend": {}},
            {"name": "run", "activeDeadlineSeconds": 600, "container": {
                "image": "docker.io/library/busybox:1.37.0@sha256:" + "a" * 64, "command": ["sh", "-c"], "args": ["true"],
                "resources": RES, "securityContext": {"readOnlyRootFilesystem": True}}},
        ]}}


def smoke_cron():
    return {"kind": "CronWorkflow", "metadata": {"name": "smoke"}, "spec": {
        "schedules": ["0 9 * * *"], "timezone": "Asia/Seoul", "concurrencyPolicy": "Forbid",
        "workflowSpec": {"workflowTemplateRef": {"name": "smoke"}}}}


def argo_extras_docs():
    def rules(name):
        return [{"apiGroups": [g], "resources": [r], "verbs": sorted(v)} for (g, r), v in cr.ARGO_ROLES[name].items()]
    docs = [{"kind": "Namespace", "metadata": {"name": "data-workflows", "labels": {"pod-security.kubernetes.io/enforce": "baseline"}}}]
    for name in ("workflow-runner", "workflow-operator"):
        docs += [
            {"kind": "ServiceAccount", "metadata": {"name": name, "namespace": "data-workflows"}},
            {"kind": "Role", "metadata": {"name": name}, "rules": rules(name)},
            {"kind": "RoleBinding", "metadata": {"name": name}, "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": name},
             "subjects": [{"kind": "ServiceAccount", "name": name, "namespace": "data-workflows"}]},
        ]
    return docs + [
        {"kind": "NetworkPolicy", "metadata": {"name": "default"}, "spec": {
            "podSelector": {}, "policyTypes": ["Ingress", "Egress"],
            "egress": [
                {"to": [ns_peer("kube-system", {"k8s-app": "kube-dns"})],
                 "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]},
                {"to": [{"ipBlock": {"cidr": "192.168.35.235/32"}}], "ports": [{"protocol": "TCP", "port": 6443}]},
            ]}},
        {"kind": "NetworkPolicy", "metadata": {"name": "controller-metrics"}, "spec": {
            "podSelector": {"matchLabels": dict(ARGO_CTRL)}, "policyTypes": ["Ingress"],
            "ingress": [{"from": [ns_peer("monitoring")], "ports": [{"protocol": "TCP", "port": 9090}]}]}},
        smoke_template(),
        smoke_cron(),
    ]


def _policy(docs, name):
    return named(docs, "NetworkPolicy", name)["spec"]


def _binding(docs):
    return named(docs, "RoleBinding", "workflow-operator")


def _operator_can_edit_templates(docs):
    for r in named(docs, "Role", "workflow-operator")["rules"]:
        if r["resources"] == ["workflowtemplates"]:
            r["verbs"].append("update")


INTERNET = {"to": [{"ipBlock": {"cidr": "0.0.0.0/0", "except": PRIVATE_RANGES}}], "ports": [{"protocol": "TCP", "port": 443}]}
ARGO_EXTRAS_BREAKS = {
    "다른 네임스페이스 이름": (lambda d: by_kind(d, "Namespace")["metadata"].update(name="other"), "data-workflows"),
    "Pod Security 없음": (lambda d: by_kind(d, "Namespace")["metadata"].pop("labels"), "pod-security"),
    "기본 차단 없음": (lambda d: d.remove(named(d, "NetworkPolicy", "default")), "NetworkPolicy"),
    "나가는 제한 없음": (lambda d: _policy(d, "default").update(policyTypes=["Ingress"]), "NetworkPolicy"),
    "인터넷으로 나감": (lambda d: _policy(d, "default")["egress"].append(INTERNET), "NetworkPolicy"),
    "어디로든 나감": (lambda d: _policy(d, "default")["egress"].append({}), "NetworkPolicy"),
    "노드의 다른 포트": (lambda d: _policy(d, "default")["egress"][1]["ports"][0].update(port=10250), "NetworkPolicy"),
    "노드 주소 대역": (lambda d: _policy(d, "default")["egress"][1]["to"][0]["ipBlock"].update(cidr="192.168.35.0/24"), "NetworkPolicy"),
    "모든 파드에 들어옴": (lambda d: _policy(d, "controller-metrics").update(podSelector={}), "controller"),
    "아무나 들어옴": (lambda d: _policy(d, "controller-metrics")["ingress"][0].pop("from"), "NetworkPolicy"),
    "비밀값 읽기": (lambda d: named(d, "Role", "workflow-runner")["rules"].append(
        {"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"]}), "Role/workflow-runner"),
    "화면에서 작업 정의 변경": (_operator_can_edit_templates, "Role/workflow-operator"),
    "모르는 Role": (lambda d: d.append({"kind": "Role", "metadata": {"name": "x"}, "rules": []}), "Role/x"),
    "특정 이름만 적은 규칙": (lambda d: named(d, "Role", "workflow-runner")["rules"][0].update(resourceNames=["x"]), "Role/workflow-runner"),
    "관리자 권한 연결": (lambda d: _binding(d)["roleRef"].update(kind="ClusterRole", name="cluster-admin"), "RoleBinding/workflow-operator"),
    "차트 Role 연결": (lambda d: _binding(d)["roleRef"].update(name="argo-workflows-server"), "RoleBinding/workflow-operator"),
    "다른 네임스페이스 계정": (lambda d: _binding(d)["subjects"][0].update(namespace="argocd"), "RoleBinding/workflow-operator"),
    "그룹 전체에 연결": (lambda d: _binding(d)["subjects"].append({"kind": "Group", "name": "system:authenticated"}), "RoleBinding/workflow-operator"),
    "Secret": (lambda d: d.append({"kind": "Secret", "metadata": {"name": "x"}}), "Secret"),
    "직접 만든 파드": (lambda d: d.append({"kind": "Pod", "metadata": {"name": "x"}}), "Pod"),
}


def test_argo_extras_good_passes():
    assert cr.CHECKS["argo-workflows-extras"](argo_extras_docs()) == []


def test_argo_extras_without_workflows_passes():
    """설치 PR에는 작업이 아직 없다"""
    docs = [d for d in argo_extras_docs() if d["kind"] not in ("WorkflowTemplate", "CronWorkflow")]
    assert cr.CHECKS["argo-workflows-extras"](docs) == []


@pytest.mark.parametrize("name", ARGO_EXTRAS_BREAKS)
def test_argo_extras_breaks(name):
    breaker, expected = ARGO_EXTRAS_BREAKS[name]
    docs = argo_extras_docs()
    breaker(docs)
    errors = cr.CHECKS["argo-workflows-extras"](docs)
    assert any(expected in e for e in errors), errors


def _run(spec):
    return next(t for t in spec["templates"] if t["name"] == "run")


WORKFLOW_BREAKS = {
    "script 템플릿": (lambda s: s["templates"].append({"name": "x", "script": {"image": "x", "source": "x"}}), "script"),
    "리소스를 만드는 템플릿": (lambda s: s["templates"].append({"name": "x", "resource": {"action": "create"}}), "resource"),
    "podSpecPatch": (lambda s: s.update(podSpecPatch="{}"), "podSpecPatch"),
    "템플릿의 podSpecPatch": (lambda s: _run(s).update(podSpecPatch="{}"), "podSpecPatch"),
    "initContainers": (lambda s: _run(s).update(initContainers=[{"name": "x"}]), "initContainers"),
    "sidecars": (lambda s: _run(s).update(sidecars=[{"name": "x"}]), "sidecars"),
    "노드 폴더": (lambda s: s.update(volumes=[{"name": "h", "hostPath": {"path": "/"}}]), "volumes"),
    "노드 네트워크": (lambda s: s.update(hostNetwork=True), "hostNetwork"),
    "전체 재시도": (lambda s: s.update(retryStrategy={"limit": 3}), "retryStrategy"),
    "단계 재시도": (lambda s: _run(s).update(retryStrategy={"limit": 3}), "retryStrategy"),
    "다른 템플릿에 숨긴 단계": (lambda s: s["templates"][0]["steps"][0][0].update(templateRef={"name": "x", "template": "y"}), "templateRef"),
    "단계 안에 직접 쓴 템플릿": (lambda s: s["templates"][0]["steps"][0][0].update(inline={"script": {}}), "inline"),
    "잠금 없음": (lambda s: s.pop("synchronization"), "mutex"),
    "계정 없음": (lambda s: s.pop("serviceAccountName"), "workflow-runner"),
    "다른 계정": (lambda s: s.update(serviceAccountName="argo-workflows-server"), "workflow-runner"),
    "메모리 상한 없음": (lambda s: _run(s)["container"].pop("resources"), "limits.memory"),
    "root 실행": (lambda s: s.pop("securityContext"), "runAsNonRoot"),
    "컨테이너가 root로 덮어씀": (lambda s: _run(s)["container"]["securityContext"].update(runAsNonRoot=False), "runAsNonRoot"),
    "특권 컨테이너": (lambda s: _run(s)["container"]["securityContext"].update(privileged=True), "privileged"),
    "쓰기 가능한 루트": (lambda s: _run(s)["container"].pop("securityContext"), "readOnlyRootFilesystem"),
    "다이제스트 없음": (lambda s: _run(s)["container"].update(image="busybox:1.37.0"), "digest"),
    "시간 제한 없음": (lambda s: _run(s).pop("activeDeadlineSeconds"), "activeDeadlineSeconds"),
}


@pytest.mark.parametrize("name", WORKFLOW_BREAKS)
def test_workflow_template_breaks(name):
    """WorkflowTemplate은 파드를 만들지만 Deployment가 아니라서 기존 검사에 안 보인다"""
    breaker, expected = WORKFLOW_BREAKS[name]
    docs = argo_extras_docs()
    breaker(by_kind(docs, "WorkflowTemplate")["spec"])
    errors = cr.CHECKS["argo-workflows-extras"](docs)
    assert any(expected in e for e in errors), errors


CRON_BREAKS = {
    "겹쳐 실행": (lambda s: s.update(concurrencyPolicy="Allow"), "Forbid"),
    "시간대 없음": (lambda s: s.pop("timezone"), "timezone"),
    "작업을 직접 작성": (lambda s: s["workflowSpec"].update(templates=[]), "workflowTemplateRef"),
    "클러스터 템플릿": (lambda s: s["workflowSpec"]["workflowTemplateRef"].update(clusterScope=True), "workflowTemplateRef"),
    "없는 템플릿": (lambda s: s["workflowSpec"]["workflowTemplateRef"].update(name="nope"), "nope"),
}


@pytest.mark.parametrize("name", CRON_BREAKS)
def test_cron_workflow_breaks(name):
    breaker, expected = CRON_BREAKS[name]
    docs = argo_extras_docs()
    breaker(by_kind(docs, "CronWorkflow")["spec"])
    errors = cr.CHECKS["argo-workflows-extras"](docs)
    assert any(expected in e for e in errors), errors


def argo_app():
    git = {"repoURL": cr.HOMELAB_REPO, "targetRevision": "main"}
    return {"kind": "Application", "metadata": {"name": "argo-workflows", "namespace": "argocd"}, "spec": {
        "sources": [
            {"repoURL": "https://argoproj.github.io/argo-helm", "chart": "argo-workflows", "targetRevision": "2.0.22",
             "helm": {"releaseName": "argo-workflows", "valueFiles": ["$values/gitops/platform/argo-workflows/values.yaml"]}},
            git | {"ref": "values"},
            git | {"path": "gitops/platform/argo-workflows"},
        ],
        "destination": {"server": cr.CLUSTER, "namespace": "data-workflows"}}}


def test_argo_app_good_passes():
    assert cr.check_apps([argo_app()]) == []


@pytest.mark.parametrize("breaker", [
    lambda a: a["metadata"].update(finalizers=[cr.FINALIZER]),
    lambda a: a["spec"]["destination"].update(namespace="argocd"),
    lambda a: a["spec"]["sources"][0].update(chart="argo-cd"),
    lambda a: a["spec"]["sources"][2].update(path="gitops/platform/monitoring"),
], ids=["finalizer", "다른 네임스페이스", "다른 차트", "다른 폴더"])
def test_argo_app_rules(breaker):
    app = argo_app()
    breaker(app)
    assert cr.check_apps([app])


def test_service_app_cannot_use_data_workflows():
    apps = root_apps()
    apps["portfolio-lab"]["spec"]["destination"]["namespace"] = "data-workflows"
    assert any("플랫폼 네임스페이스" in e for e in cr.check_apps(list(apps.values())))


def test_node_api_address_matches_verify_k3s():
    """NetworkPolicy의 API 주소가 노드 주소와 어긋나면 Argo가 통째로 멈춘다"""
    text = (Path(__file__).parent / "verify-k3s.sh").read_text(encoding="utf-8")
    assert f"LAN_IP:-{cr.NODE_API.removesuffix('/32')}}}" in text
