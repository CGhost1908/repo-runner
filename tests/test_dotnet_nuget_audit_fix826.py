"""Fix #826: uyarilari hataya ceviren .NET deposunda NU1901-NU1904 konteynerde yeniden uyari olur.

Kanit: baotoq/micro-commerce 2667a2c (log:56) `error NU1903: Warning As Error: Package 'Microsoft.Bcl.Cryptography'
10.0.2 has a known high severity vulnerability`; `Directory.Build.props` yalniz `TreatWarningsAsErrors=true` yazar.
Denetim kapatilmaz (#537 geri alindi, c73f255); depo kodlari kendisi anarsa (blaizio) hic dokunulmaz.
Testler dotnet/docker/aga baglanmaz."""
from backend.services import dotnet_docker as dd
from backend.services import dotnet_nuget_audit
from tests.test_dotnet_shared_projectref import _csproj, _setup  # noqa: F401
from tests.test_dotnet_sdk_band_fix153 import INSTALLED, _clean_caches, _env, _gj, _info  # noqa: F401

ENV = f"WarningsNotAsErrors={dotnet_nuget_audit.NU_AUDIT_CODES}"
MICRO = ("<Project><PropertyGroup><TargetFramework>net10.0</TargetFramework><Nullable>enable</Nullable>"
         "<TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup></Project>")
BLAIZIO = ("<Project><PropertyGroup><NuGetAudit>true</NuGetAudit><TreatWarningsAsErrors>true</TreatWarningsAsErrors>"
           "<WarningsAsErrors>NU1901;NU1902;NU1903;NU1904</WarningsAsErrors></PropertyGroup></Project>")


def _repo(tmp_path, monkeypatch, props):
    _env(monkeypatch, INSTALLED)
    _gj(tmp_path, '{"sdk": {"version": "10.0.404", "rollForward": "latestFeature"}}')
    proj = _csproj(tmp_path, "src/Api")
    if props is not None:
        (tmp_path / "Directory.Build.props").write_text(props, encoding="utf-8")
    return proj


def test_micro_commerce_props_get_nu190x_back_to_warning(tmp_path, monkeypatch):
    proj = _repo(tmp_path, monkeypatch, MICRO)
    assert dotnet_nuget_audit.warning_env(tmp_path) == (ENV,)
    out = dd.maybe_containerize(_info(proj), tmp_path)
    run = out.services[0]["run_command"]
    assert f"-e {ENV} " in run and "NuGetAudit" not in run and "DOTNET_ROLL_FORWARD=Major" in run


def test_blaizio_deliberate_audit_gate_is_left_alone(tmp_path, monkeypatch):
    proj = _repo(tmp_path, monkeypatch, BLAIZIO)
    assert dotnet_nuget_audit.warning_env(tmp_path) == ()
    assert "WarningsNotAsErrors" not in dd.maybe_containerize(_info(proj), tmp_path).services[0]["run_command"]


def test_audit_mention_in_a_csproj_or_a_comment_rule(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch, MICRO)
    (tmp_path / "src/Api/Api.csproj").write_text("<Project><PropertyGroup><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>")
    assert dotnet_nuget_audit.warning_env(tmp_path) == ()
    (tmp_path / "src/Api/Api.csproj").write_text("<Project><!-- NuGetAudit --></Project>")
    assert dotnet_nuget_audit.warning_env(tmp_path) == (ENV,)  # yorum satiri bir ayar degildir


def test_repo_without_warnings_as_errors_keeps_command_unchanged(tmp_path, monkeypatch):
    """bank-api / StarBlog biçimi: uyarilari hata saymayan depo icin komut birebir eskisi gibi."""
    proj = _repo(tmp_path, monkeypatch, "<Project><PropertyGroup><Nullable>enable</Nullable></PropertyGroup></Project>")
    assert dotnet_nuget_audit.warning_env(tmp_path) == ()
    run = dd.maybe_containerize(_info(proj), tmp_path).services[0]["run_command"]
    assert "WarningsNotAsErrors" not in run and "dotnet run --project src/Api/Api.csproj --urls http://0.0.0.0:" in run
    out = dd.maybe_containerize(_info(proj), tmp_path)
    assert out.services[0]["install_command"] is None


def test_shared_projectref_install_step_also_gets_the_env(tmp_path, monkeypatch):
    a, b = _setup(tmp_path, monkeypatch, ["../Lib/Lib.csproj"], ["../Lib/Lib.csproj"])
    (tmp_path / "Directory.Build.props").write_text(MICRO, encoding="utf-8")
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    assert all(f"-e {ENV} " in s["install_command"] and f"-e {ENV} " in s["run_command"] for s in out.services)
