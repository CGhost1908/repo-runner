"""Fix #223: dotnet olmayan servis (Node/SPA arayuzu) .NET SDK imaj secimini engellemez.

Kanit: avenvail/avenvail (results.jsonl 919): global.json `10.0.404` (rollForward latestFeature), kurulu SDK'lar
6.0.428/9.0.311/10.0.300; 4 servis, biri Nuxt `frontend/`. Eski kod `dotnet run --project` bicimine uymayan tek servis
yuzunden hic konteynere gecmiyordu ve `Requested SDK version: 10.0.404` ile dusuyordu.
`mcr.microsoft.com/dotnet/sdk:10.0.404` etiketi salt-okuma `docker manifest inspect` ile dogrulandi (mevcut).
"""
from backend.services import dotnet_docker as dd
from tests.test_dotnet_sdk_band_fix153 import INSTALLED, _clean_caches, _env, _gj, _info, _proj  # noqa: F401

FRONTEND = {"id": "frontend", "role": "frontend", "framework": "nuxt", "port": 5173,
            "run_command": "pnpm dev", "install_command": "pnpm install", "working_dir": "frontend"}


def _mixed(tmp_path, monkeypatch, gj='{"sdk": {"version": "10.0.404", "rollForward": "latestFeature"}}'):
    _env(monkeypatch, INSTALLED)
    proj = _proj(tmp_path)
    _gj(tmp_path, gj)
    info = _info(proj)
    info.services.append(dict(FRONTEND))
    return info


def test_frontend_stays_local_backend_gets_exact_image(tmp_path, monkeypatch):
    info = _mixed(tmp_path, monkeypatch)
    out = dd.maybe_containerize(info, tmp_path)
    assert out.framework == "dotnet_docker"
    assert "mcr.microsoft.com/dotnet/sdk:10.0.404 " in out.services[0]["run_command"]
    assert out.services[0]["framework"] == "dotnet_docker" and out.services[0]["install_command"] is None
    assert out.services[1] == FRONTEND  # aynen: komut, port, install degismez
    assert out.run_command == out.services[0]["run_command"]
    assert any("Fix #153" in n for n in out.detected_files)


def test_satisfied_sdk_with_frontend_unchanged(tmp_path, monkeypatch):
    # kurulu SDK yeterli: karar eskisiyle ayni (yerel yol), frontend'e dokunulmaz
    info = _mixed(tmp_path, monkeypatch, gj='{"sdk": {"version": "10.0.300"}}')
    assert dd.maybe_containerize(info, tmp_path) is info


def test_only_non_dotnet_services_unchanged(tmp_path, monkeypatch):
    info = _mixed(tmp_path, monkeypatch)
    info.services = [dict(FRONTEND)]
    assert dd.maybe_containerize(info, tmp_path) is info


def test_odd_dotnet_command_still_leaves_everything_untouched(tmp_path, monkeypatch):
    info = _mixed(tmp_path, monkeypatch)
    info.services[0]["run_command"] = "dotnet watch run"
    assert dd.maybe_containerize(info, tmp_path) is info


def test_frontend_dict_is_not_mutated(tmp_path, monkeypatch):
    info = _mixed(tmp_path, monkeypatch)
    before = dict(info.services[1])
    dd.maybe_containerize(info, tmp_path)
    assert info.services[1] == before
