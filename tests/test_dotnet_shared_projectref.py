"""Fix #311: ortak ProjectReference'i paylasan .NET servisleri konteynerde ayni anda derlenmez.

Kanit: bank-api (23 Aralik): iki servis ayni bagli klasorde esanli `dotnet run` yapip ortak kutuphaneyi birlikte
derledi -> "Could not load file or assembly". Ortak referans varsa her servis once sirayla `dotnet build` eder
(kurulum adimi), calistirma `--no-build` olur. Ortak referans yoksa ya da tek servis varsa komutlar eskisiyle AYNI.
Testler dotnet/docker/aga baglanmaz.
"""
from backend.services import dotnet_docker as dd
from tests.test_dotnet_sdk_band_fix153 import INSTALLED, _clean_caches, _env, _gj, _info  # noqa: F401

GJ = '{"sdk": {"version": "10.0.404", "rollForward": "latestFeature"}}'


def _csproj(root, rel, refs=()):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    items = "".join(f'<ProjectReference Include="{r}" />' for r in refs)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(
        f'<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net10.0</TargetFramework>'
        f"</PropertyGroup><ItemGroup>{items}</ItemGroup></Project>", encoding="utf-8")
    return f"{rel}/{name}.csproj"


def _setup(tmp_path, monkeypatch, refs_a, refs_b):
    _env(monkeypatch, INSTALLED)
    _gj(tmp_path, GJ)
    _csproj(tmp_path, "src/Lib")
    _csproj(tmp_path, "src/Other")
    a = _csproj(tmp_path, "src/A", refs_a)
    b = _csproj(tmp_path, "src/B", refs_b)
    return a, b


def test_shared_projectref_prebuilds_sequentially_and_runs_no_build(tmp_path, monkeypatch):
    a, b = _setup(tmp_path, monkeypatch, ["..\\Lib\\Lib.csproj"], ["../Lib/Lib.csproj"])
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    for svc, proj in zip(out.services, (a, b)):
        assert f"dotnet build {proj}" in svc["install_command"] and svc["install_command"].startswith("docker run")
        assert f"dotnet run --no-build --project {proj}" in svc["run_command"]
    assert out.run_command == out.services[0]["run_command"]


def test_transitive_shared_reference_detected(tmp_path, monkeypatch):
    _env(monkeypatch, INSTALLED)
    _gj(tmp_path, GJ)
    _csproj(tmp_path, "src/Lib")
    _csproj(tmp_path, "src/Mid", ["../Lib/Lib.csproj"])
    a = _csproj(tmp_path, "src/A", ["../Mid/Mid.csproj"])
    b = _csproj(tmp_path, "src/B", ["../Lib/Lib.csproj"])
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    assert all("--no-build" in s["run_command"] and s["install_command"] for s in out.services)


def test_no_shared_reference_commands_unchanged(tmp_path, monkeypatch):
    a, b = _setup(tmp_path, monkeypatch, ["../Lib/Lib.csproj"], ["../Other/Other.csproj"])
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    for svc, proj, port in zip(out.services, (a, b), (8000, 8001)):
        assert svc["install_command"] is None
        assert f"dotnet run --project {proj} --urls http://0.0.0.0:{port}" in svc["run_command"]
        assert "--no-build" not in svc["run_command"]


def test_single_service_commands_unchanged(tmp_path, monkeypatch):
    a, _b = _setup(tmp_path, monkeypatch, ["../Lib/Lib.csproj"], [])
    out = dd.maybe_containerize(_info(a), tmp_path)
    svc = out.services[0]
    assert svc["install_command"] is None and "--no-build" not in svc["run_command"]
    assert f"dotnet run --project {a} --urls http://0.0.0.0:8000" in svc["run_command"]


def test_missing_reference_target_is_ignored(tmp_path, monkeypatch):
    a, b = _setup(tmp_path, monkeypatch, ["../Gone/Gone.csproj"], ["../Gone/Gone.csproj"])
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    assert all(s["install_command"] is None for s in out.services)
