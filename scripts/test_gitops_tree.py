# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest==8.4.2", "pyyaml==6.0.3"]
# ///
"""check_gitops_tree.py 테스트. 실제 gitops/를 임시 폴더에 복사해 한 군데만 망가뜨린다.

사용: uv run --script scripts/test_gitops_tree.py
"""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import check_gitops_tree as tree  # noqa: E402

GITOPS = Path(__file__).resolve().parent.parent / "gitops"
PROD = "apps/portfolio/overlays/prod/kustomization.yaml"
MON = "platform/monitoring/"


@pytest.fixture
def copy(tmp_path):
    shutil.copytree(GITOPS, tmp_path / "gitops")
    return tmp_path / "gitops"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def append(path, text):
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8")


def replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_repo_passes():
    assert tree.check(GITOPS) == []


BREAKS = {
    "root의 json 파일": lambda g: put(g / "root/x.json", "{}"),
    "root의 yml 파일": lambda g: put(g / "root/x.yml", "kind: Ingress"),
    "root의 하위 폴더": lambda g: put(g / "root/sub/x.yaml", "kind: Ingress"),
    "ArgoCD 덮어쓰기 파일": lambda g: put(g / "apps/portfolio/overlays/prod/.argocd-source.yaml", "kustomize: {}"),
    "ArgoCD 앱별 덮어쓰기 파일": lambda g: put(g / "platform/cloudflared/.argocd-source-cloudflared.yaml", "{}"),
    "overlay 없는 앱": lambda g: put(g / "apps/new/kustomization.yaml", "resources: []"),
    "모르는 overlay": lambda g: put(g / "apps/portfolio/overlays/dev/kustomization.yaml", "resources: []"),
    "인터넷에서 받는 리소스": lambda g: replace(g / PROD, "- ../../base", "- https://example.com/x.yaml"),
    "git 주소 리소스": lambda g: replace(g / PROD, "- ../../base", "- github.com/other/repo//base?ref=v1"),
    "gitops 밖 리소스": lambda g: (put(g.parent / "out.yaml", "a: 1"), replace(g / PROD, "- ../../base", "- ../../../../../out.yaml")),
    "앱의 generator": lambda g: append(g / PROD, "generators:\n  - ./x.yaml\n"),
    "앱의 transformer": lambda g: append(g / PROD, "transformers:\n  - ./x.yaml\n"),
    "앱의 helmCharts": lambda g: append(g / PROD, "helmCharts:\n  - name: x\n"),
    "generator 추가": lambda g: replace(g / MON / "kustomization.yaml", "  - ./ksops-generator.yaml\n", "  - ./ksops-generator.yaml\n  - ./other.yaml\n"),
    "generator가 다른 파일도 풂": lambda g: append(g / MON / "ksops-generator.yaml", "  - ./other.sops.yaml\n"),
    "generator가 다른 프로그램 실행": lambda g: replace(g / MON / "ksops-generator.yaml", "path: ksops", "path: sh"),
    "암호화 파일에 Secret 아닌 것": lambda g: append(g / MON / "secrets.sops.yaml", "\n---\nkind: Ingress\nmetadata:\n  name: x\n"),
}


@pytest.mark.parametrize("name", BREAKS)
def test_rejects(copy, name):
    BREAKS[name](copy)
    assert tree.check(copy)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
