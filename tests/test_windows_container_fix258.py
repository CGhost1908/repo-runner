"""Fix #258: Windows konteyner yeniden denemesinde saglik bekleme suresi servisin konteyner catisina gore belirlenir.

Kanit (tam trial-log, backend a51d73f/875a024): cloudcmd/deepword, kromatv/kroma, openwaka/openwaka, pretalx/pretalx
icin `[RETRY] Windows imzasi (...)` yazildi ve `docker run` basladi; konteyner `npm install`/`pnpm install`/`pip install .`
calisirken ilk saglik kontrolu 40 sn'de bitti (`Process spawned ... Awaiting port`), arkasindan 300 sn ek izleme geldi
(`[ERROR] 300 sn ek beklemeye ragmen`). Neden: tek servis gecince `stack_info.framework` algilanan `node`/`django` kaldi,
`node_docker` degil; `_health_timeout` 40 sn verdi. Testler surec, Docker ya da ag kullanmaz.
"""
import json

import pytest

from backend.api import routes
from backend.services import windows_container as wc, node_pm


@pytest.mark.parametrize("fw", ["node_docker", "django_docker", "python_docker", "dockerfile"])
def test_container_service_gets_the_container_budget_even_if_detected_stack_is_local(fw):
    base = routes._health_timeout("node")  # algilanan yerel cati: 40 sn
    assert base == 40.0
    assert routes._single_service_health_timeout(base, fw) == routes.CONTAINER_HEALTH_TIMEOUT_S


@pytest.mark.parametrize("fw", ["node", "django", "nextjs", "", "dotnet"])
def test_non_container_service_keeps_the_base_budget(fw):
    for base in (40.0, 90.0):
        assert routes._single_service_health_timeout(base, fw) == base


def test_base_larger_than_container_budget_is_never_reduced():
    assert routes._single_service_health_timeout(2000.0, "node_docker") == 2000.0


def test_windows_retry_service_framework_is_a_container_framework(monkeypatch, tmp_path):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    (tmp_path / "package.json").write_text(json.dumps({"name": "x"}), encoding="utf-8")
    svc = {"framework": "node", "install_command": "npm install", "run_command": "PORT=8301 npm start",
           "port": 8301, "working_dir": "."}
    out, _ = wc.plan_retry({}, ["'bin' is not recognized as an internal or external command,"], svc, tmp_path)
    assert routes._single_service_health_timeout(40.0, out["framework"]) == routes.CONTAINER_HEALTH_TIMEOUT_S
