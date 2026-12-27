"""Fix #135: kurulu olmayan .NET SDK ana surumu gerekiyorsa resmi SDK imaji kullanilir."""
from backend.services import dotnet_docker as dd
from backend.services.stack_info import StackInfo


def _info(port=8000):
    run = f'dotnet run --project "src/Api/Api.csproj" --no-launch-profile --urls http://0.0.0.0:{port}'
    return StackInfo(framework="dotnet", is_standard=True, install_command="dotnet build", run_command=run,
                     has_dockerfile=False, entrypoint="src/Api/Api.csproj",
                     services=[{"id": "backend", "framework": "dotnet", "port": port, "run_command": run,
                                "install_command": "dotnet build", "working_dir": "."}])


def _proj(root, tfm):
    d = root / "src" / "Api"
    d.mkdir(parents=True)
    (d / "Api.csproj").write_text(f'<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup>'
                                  f"<TargetFramework>{tfm}</TargetFramework></PropertyGroup></Project>",
                                  encoding="utf-8")


def _env(monkeypatch, have=(6, 9, 10)):
    monkeypatch.setattr(dd, "installed_sdk_majors", lambda: have)
    monkeypatch.setattr(dd.shutil, "which", lambda name: f"/bin/{name}")


def test_newer_tfm_runs_in_sdk_image(tmp_path, monkeypatch):
    # umbraco-community/Our-Umbraco-TagHelpers: net11.0, kurulu SDK 10
    _env(monkeypatch)
    _proj(tmp_path, "net11.0")
    out = dd.maybe_containerize(_info(), tmp_path)
    assert out.framework == "dotnet_docker" and out.install_command is None and out.entrypoint is None
    assert "mcr.microsoft.com/dotnet/sdk:11.0" in out.run_command
    assert "dotnet run --project src/Api/Api.csproj --urls http://0.0.0.0:8000" in out.run_command
    assert out.services[0]["run_command"] == out.run_command
    assert any("Fix #135" in n for n in out.detected_files)


def test_global_json_major_wins(tmp_path, monkeypatch):
    # OpenReservation: global.json 11.0.100
    _env(monkeypatch)
    _proj(tmp_path, "net10.0")
    (tmp_path / "global.json").write_text('{"sdk": {"version": "11.0.100"}}', encoding="utf-8")
    assert dd.required_sdk_major(tmp_path) == 11
    assert dd.maybe_containerize(_info(), tmp_path).framework == "dotnet_docker"


def test_installed_major_or_same_major_band_unchanged(tmp_path, monkeypatch):
    _env(monkeypatch)
    _proj(tmp_path, "net10.0;net8.0")
    assert dd.maybe_containerize(_info(), tmp_path).framework == "dotnet"
    (tmp_path / "global.json").write_text('{"sdk": {"version": "10.0.400"}}', encoding="utf-8")
    assert dd.maybe_containerize(_info(), tmp_path).framework == "dotnet"


def test_without_docker_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(dd, "installed_sdk_majors", lambda: (10,))
    monkeypatch.setattr(dd.shutil, "which", lambda name: None)
    _proj(tmp_path, "net11.0")
    assert dd.maybe_containerize(_info(), tmp_path).framework == "dotnet"
