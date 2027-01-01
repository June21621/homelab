# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml==6.0.3"]
# ///
"""gitops/ 폴더의 파일 구조 검사. 렌더링 검사(check_rendered.py)가 못 보는 길을 막는다:
ArgoCD만 읽는 파일, 나중에 내용이 바뀔 수 있는 인터넷 리소스, CI가 풀 수 없는 암호화 파일.

사용: uv run --script scripts/check_gitops_tree.py [gitops 폴더]
통과하면 0, 아니면 위반 목록을 출력하고 1.
"""

import sys
from pathlib import Path

import yaml

OVERLAYS = {"prod", "lab"}  # verify-argocd.sh가 app-prod·app-lab으로 검사
KUSTOMIZE_KEYS = {"apiVersion", "kind", "namespace", "labels", "resources", "patches", "images"}
GENERATORS = ["./ksops-generator.yaml"]
KSOPS_FUNCTION = {"exec": {"path": "ksops"}}


def load_all(path):
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]


def check_kustomization(path, gitops):
    errors, platform = [], "platform" in path.relative_to(gitops).parts
    for doc in load_all(path):
        extra = set(doc) - KUSTOMIZE_KEYS - ({"generators"} if platform else set())
        if extra:
            errors.append(f"{path}: 쓸 수 없는 설정 {sorted(extra)}")
        if doc.get("generators", GENERATORS) != GENERATORS:
            errors.append(f"{path}: generators는 {GENERATORS}만")
        for ref in doc.get("resources") or []:
            target = (path.parent / ref).resolve()
            if not target.exists() or not target.is_relative_to(gitops.resolve()):
                errors.append(f"{path}: resources는 gitops/ 안의 파일만 ({ref})")
    return errors


def check_secrets(path):
    """KSOPS는 암호화 파일에 든 것을 그대로 클러스터에 만든다. 종류는 암호화되지 않으므로 Secret인지 볼 수 있다"""
    errors = []
    for doc in load_all(path):
        if doc.get("kind") == "ksops":
            function = yaml.safe_load(doc["metadata"]["annotations"]["config.kubernetes.io/function"])
            if doc.get("files") != ["./secrets.sops.yaml"] or function != KSOPS_FUNCTION:
                errors.append(f"{path}: ksops로 ./secrets.sops.yaml만 풀어야 함")
        elif path.name != "secrets.sops.yaml" or doc.get("kind") != "Secret":
            errors.append(f"{path}: {doc.get('kind')} 금지")
    return errors


def check(gitops):
    gitops, errors = Path(gitops), []
    for path in sorted(gitops.rglob("*")):
        if path.name.startswith(".argocd-source"):
            errors.append(f"{path}: 금지 (ArgoCD가 이 파일로 앱 설정을 덮어쓰지만 검사에는 보이지 않음)")
        elif path.parent == gitops / "root" and (path.is_dir() or path.suffix != ".yaml"):
            errors.append(f"{path}: gitops/root에는 .yaml 파일만 (그 밖의 파일은 검사하지 않음)")
        elif path.name in ("kustomization.yml", "Kustomization"):
            errors.append(f"{path}: 이름은 kustomization.yaml로")
        elif path.name == "kustomization.yaml":
            errors += check_kustomization(path, gitops)
        elif path.name in ("ksops-generator.yaml", "secrets.sops.yaml"):
            errors += check_secrets(path)
    for app in sorted(p for p in (gitops / "apps").iterdir()):
        overlays = {p.name for p in (app / "overlays").iterdir()} if (app / "overlays").is_dir() else set()
        if not overlays or overlays - OVERLAYS:
            errors.append(f"{app}: overlays/에는 {sorted(OVERLAYS)}만 하나 이상 (지금 {sorted(overlays)})")
    return errors


if __name__ == "__main__":
    found = check(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "gitops")
    print("\n".join(found))
    sys.exit(1 if found else 0)
