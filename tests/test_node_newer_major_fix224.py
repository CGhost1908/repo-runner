"""Fix #224: bildirilen Node ana surumu yerel Node'dan yeniyse resmi node:<major> imaji.

Kanit: iloveitaly/python-starter-template (results.jsonl 952): web/ `engines {"node": "^26.14.0", "pnpm": "^11.29.0"}`,
yerel Node 24.19.0 -> `ERR_PNPM_UNSUPPORTED_ENGINE`. `docker manifest inspect node:26` mevcut (salt-okuma).
Hicbir test surec, Docker ya da ag kullanmaz.
"""
import json

import pytest

from backend.services import node_pm
from backend.services.detector import StackDetector

NATIVE = 24


def _pkg(d, engines=None, volta=None):
    data = {"name": "x"}
    if engines is not None:
        data["engines"] = engines
    if volta is not None:
        data["volta"] = volta
    (d / "package.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("spec,major", [
    ("^26.14.0", 26), ("26", 26), ("26.14", 26), ("26.x", 26), ("~26.1.0", 26), ("=26.0.0", 26),
    ("v26.1.0", 26), ("  26.14.0 ", 26),
])
def test_strict_forms_are_read(spec, major):
    assert node_pm._strict_node_major(spec) == major


@pytest.mark.parametrize("spec", [
    ">=26", ">=26.14.0", "<27", "26 || 28", ">=24 <27", "24 - 26", "*", "lts/*", "lts/iron", "latest", "node",
    "stable", "", "^", "26.14.0.1", "^26.x.y", None, 26, ["26"],
])
def test_ranges_aliases_and_junk_are_unreadable(spec):
    assert node_pm._strict_node_major(spec) is None


def test_engines_newer_than_native(tmp_path):
    _pkg(tmp_path, engines={"node": "^26.14.0", "pnpm": "^11.29.0"})
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_equal_older_or_unknown_native_unchanged(tmp_path):
    _pkg(tmp_path, engines={"node": "^24.19.0"})
    assert node_pm.newer_node_major(tmp_path, 24) is None
    assert node_pm.newer_node_major(tmp_path, 25) is None
    assert node_pm.newer_node_major(tmp_path, None) is None


def test_lower_bound_ranges_never_selected(tmp_path):
    _pkg(tmp_path, engines={"node": ">=26.0.0"})  # deepword benzeri `>=24.24.0`: yerel ana surum ayni, aralik okunmaz
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None


def test_nvmrc_and_node_version_come_first(tmp_path):
    _pkg(tmp_path, engines={"node": ">=26"})  # Madde 10ab: yerel Node'u karsilayan aralik .nvmrc'yi bastirir
    (tmp_path / ".nvmrc").write_text("v26.1.0\n", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26
    (tmp_path / ".nvmrc").unlink()
    (tmp_path / ".node-version").write_text("# comment\n27\n", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 27


def test_alias_nvmrc_falls_through_to_engines(tmp_path):
    (tmp_path / ".nvmrc").write_text("lts/*\n", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None
    _pkg(tmp_path, engines={"node": "26.x"})
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_volta_after_engines(tmp_path):
    _pkg(tmp_path, volta={"node": "26.2.0", "npm": "11.0.0"})
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26
    _pkg(tmp_path, engines={"node": ">=26"}, volta={"node": "26.2.0"})  # engines okunamaz -> volta
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_parent_nvmrc_is_found(tmp_path):
    (tmp_path / ".nvmrc").write_text("26\n", encoding="utf-8")
    sub = tmp_path / "web"
    sub.mkdir()
    _pkg(sub)
    assert node_pm.newer_node_major(sub, NATIVE) == 26


def test_missing_or_broken_package_json(tmp_path):
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None
    (tmp_path / "package.json").write_text("{not json", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None
    (tmp_path / "package.json").write_text("[1]", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None
    _pkg(tmp_path, engines="26")  # sozluk degil
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None


# --- _apply_node_era: servis akisi --------------------------------------------------------------

def _info(tmp_path, wd="web"):
    from backend.services.stack_info import StackInfo
    svc = {"id": "frontend", "framework": "vite", "working_dir": wd, "port": 5173,
           "install_command": "pnpm install", "run_command": "pnpm dev"}
    return StackInfo(framework="fastapi", is_standard=True, install_command="pip install .", run_command="uvicorn x",
                     has_dockerfile=False, services=[{"id": "backend", "framework": "fastapi", "working_dir": ".",
                                                      "port": 8308, "install_command": "pip install .",
                                                      "run_command": "uvicorn x"}, svc])


def _patch(monkeypatch, native=NATIVE, tag_ok=True):
    from backend.services import env_manager
    monkeypatch.setattr(node_pm, "native_node_major", lambda: native)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: tag_ok)
    monkeypatch.setattr(env_manager.EnvManager, "repo_commit_date", staticmethod(lambda _d: None))


def test_apply_node_era_containerizes_declared_newer_major(tmp_path, monkeypatch):
    (tmp_path / "web").mkdir()
    _pkg(tmp_path / "web", engines={"node": "^26.14.0", "pnpm": "^11.29.0"})
    _patch(monkeypatch)
    info = StackDetector()._apply_node_era(_info(tmp_path), tmp_path)
    web = info.services[1]
    assert web["framework"] == "vite_docker" and web["install_command"] is None
    assert " node:26 sh -c" in web["run_command"] and "-w /app/web" in web["run_command"]
    assert info.services[0]["run_command"] == "uvicorn x"  # python servisi dokunulmaz
    assert info.run_command == "uvicorn x"


def test_apply_node_era_unchanged_without_tag_or_when_not_newer(tmp_path, monkeypatch):
    (tmp_path / "web").mkdir()
    _pkg(tmp_path / "web", engines={"node": "^26.14.0"})
    _patch(monkeypatch, tag_ok=False)
    info = StackDetector()._apply_node_era(_info(tmp_path), tmp_path)
    assert info.services[1]["run_command"] == "pnpm dev"
    _pkg(tmp_path / "web", engines={"node": "^24.19.0"})
    _patch(monkeypatch)
    info = StackDetector()._apply_node_era(_info(tmp_path), tmp_path)
    assert info.services[1]["run_command"] == "pnpm dev"
