"""Fix #153: global.json tam SDK surumu, konteyner calisma zamani uyumu ve ic ice global.json/props (kural A-C).

Hicbir test makinedeki dotnet/docker'a ya da aga baglanmaz: `dotnet --list-sdks` ve `which` sahtedir.
"""
import pytest

from backend.services import dotnet_docker as dd
from backend.services.stack_info import StackInfo

_REAL_MAJORS, _REAL_LIST = dd.installed_sdk_majors, dd._list_sdks_output  # monkeypatch'ten once yakalanir
INSTALLED = ("6.0.428", "9.0.311", "10.0.300")


@pytest.fixture(autouse=True)
def _clean_caches():
    _REAL_LIST.cache_clear()
    _REAL_MAJORS.cache_clear()
    yield
    _REAL_LIST.cache_clear()
    _REAL_MAJORS.cache_clear()


def _info(*projects, port0=8000):
    services = []
    for i, proj in enumerate(projects):
        port = port0 + i
        run = f'dotnet run --project "{proj}" --no-launch-profile --urls http://0.0.0.0:{port}'
        services.append({"id": f"s{i}", "framework": "dotnet", "port": port, "run_command": run,
                         "install_command": "dotnet build", "working_dir": "."})
    return StackInfo(framework="dotnet", is_standard=True, install_command="dotnet build",
                     run_command=services[0]["run_command"], has_dockerfile=False, entrypoint=projects[0],
                     services=services)


def _proj(root, rel="src/Api", tfm="net10.0"):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    body = f"<TargetFramework>{tfm}</TargetFramework>" if tfm else ""
    (d / "Api.csproj").write_text(f'<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup>{body}</PropertyGroup></Project>',
                                  encoding="utf-8")
    return f"{rel}/Api.csproj"


def _env(monkeypatch, versions=INSTALLED, docker=True):
    majors = tuple(sorted({int(v.split(".")[0]) for v in versions}))
    monkeypatch.setattr(dd, "installed_sdk_majors", lambda: majors)
    monkeypatch.setattr(dd, "installed_sdk_versions", lambda: tuple(versions))
    monkeypatch.setattr(dd.shutil, "which", lambda name: f"/bin/{name}" if docker or name != "docker" else None)


def _gj(root, text, rel="global.json", encoding="utf-8"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding=encoding)


def _run(tmp_path, proj, **kw):
    return dd.maybe_containerize(_info(proj), tmp_path)


@pytest.mark.parametrize("version", ["10.0.400", "10.0.404", "10.0.302"])
def test_old_patch_band_uses_exact_image(tmp_path, monkeypatch, version):
    # baotoq/micro-commerce 10.0.400, avenvail/avenvail 10.0.404, blaizio/blaizio 10.0.302; kurulu 10.0.300
    _env(monkeypatch)
    proj = _proj(tmp_path)
    _gj(tmp_path, f'{{"sdk": {{"version": "{version}"}}}}')
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet_docker"
    assert f"mcr.microsoft.com/dotnet/sdk:{version} " in out.run_command
    assert out.install_command is None
    assert any("Fix #153" in n for n in out.detected_files)


def test_equal_and_newer_installed_stay_local(tmp_path, monkeypatch):
    proj = _proj(tmp_path)
    for want in ("10.0.300", "10.0.201", "10.0.100", "9.0.100", "8.0.100"):
        _env(monkeypatch)
        _gj(tmp_path, f'{{"sdk": {{"version": "{want}"}}}}')
        assert _run(tmp_path, proj).framework == "dotnet", want
    _env(monkeypatch, ("10.0.300", "10.0.404"))  # kurulu yeni yama
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    assert _run(tmp_path, proj).framework == "dotnet"


def test_higher_installed_major_satisfies_older_request(tmp_path, monkeypatch):
    # 9.0.500 istenir, kurulu 9.0.311 ama 10.0.300 de var: latestMajor ile yerel yol yeter
    _env(monkeypatch)
    proj = _proj(tmp_path, tfm="net9.0")
    _gj(tmp_path, '{"sdk": {"version": "9.0.500"}}')
    assert _run(tmp_path, proj).framework == "dotnet"


def test_different_feature_band_all_older(tmp_path, monkeypatch):
    _env(monkeypatch, ("8.0.100", "8.0.300"))
    proj = _proj(tmp_path, tfm="net8.0")
    _gj(tmp_path, '{"sdk": {"version": "8.0.400"}}')
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet_docker" and "sdk:8.0.400 " in out.run_command
    _gj(tmp_path, '{"sdk": {"version": "8.0.101"}}')  # 8.0.300 kurulu: daha yeni bant
    assert _run(tmp_path, proj).framework == "dotnet"


@pytest.mark.parametrize("roll", ["disable", "patch", "feature", "minor", "major", "latestPatch", "latestFeature",
                                  "latestMinor", "latestMajor", "bogus"])
def test_roll_forward_values_do_not_rescue_older_sdk(tmp_path, monkeypatch, roll):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    _gj(tmp_path, f'{{"sdk": {{"version": "10.0.400", "rollForward": "{roll}"}}}}')
    assert dd.read_global_json(tmp_path / "global.json") == ("10.0.400", roll)
    assert "sdk:10.0.400 " in _run(tmp_path, proj).run_command
    _gj(tmp_path, f'{{"sdk": {{"version": "10.0.300", "rollForward": "{roll}"}}}}')
    assert _run(tmp_path, proj).framework == "dotnet"  # esit: env_manager gevsetir


def test_global_json_bom_comments_trailing_comma(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    text = ('\ufeff{\n // sabit surum "10.0.999"\n "sdk": { /* band */ "version": "10.0.400", '
            '"rollForward": "latestFeature", }\n}')
    _gj(tmp_path, text)
    assert dd.read_global_json(tmp_path / "global.json") == ("10.0.400", "latestFeature")
    assert "sdk:10.0.400 " in _run(tmp_path, proj).run_command
    (tmp_path / "global.json").write_bytes(b'\xef\xbb\xbf{"sdk":{"version":"10.0.400"}}')
    assert "sdk:10.0.400 " in _run(tmp_path, proj).run_command
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}', encoding="utf-16")
    assert "sdk:10.0.400 " in _run(tmp_path, proj).run_command


def test_preview_is_older_than_same_stable(tmp_path, monkeypatch):
    proj = _proj(tmp_path, tfm="net11.0")
    _env(monkeypatch, ("10.0.300", "11.0.100-preview.1.2"))
    _gj(tmp_path, '{"sdk": {"version": "11.0.100"}}')
    out = _run(tmp_path, proj)  # kurulu yalniz onizleme: kararli 11.0.100'den eski -> tam etiketli imaj
    assert out.framework == "dotnet_docker" and "sdk:11.0.100 " in out.run_command
    assert dd._version_key("11.0.100-preview.1") < dd._version_key("11.0.100") < dd._version_key("11.0.101-preview.1")
    assert dd._version_key("11.0.100-preview.2") < dd._version_key("11.0.100-preview.10")


def test_preview_installed_does_not_satisfy_stable_request(tmp_path, monkeypatch):
    _env(monkeypatch, ("10.0.400-preview.1",))
    proj = _proj(tmp_path)
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    assert "sdk:10.0.400 " in _run(tmp_path, proj).run_command


def test_preview_request_never_makes_exact_tag(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    _gj(tmp_path, '{"sdk": {"version": "10.0.400-preview.1.25"}}')
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet_docker" and "sdk:10.0 " in out.run_command
    assert "-preview" not in out.run_command and "10.0.400" not in out.run_command
    _gj(tmp_path, '{"sdk": {"version": "10.0.200-preview.1"}}')  # kurulu 10.0.300 daha yeni
    assert _run(tmp_path, proj).framework == "dotnet"


@pytest.mark.parametrize("bad", ['10.0.400"; rm -rf /; echo "', "10.0.400 $(id)", "10.0.400`id`", "10.0.4x0",
                                 "10.0.400\\n", "10.0", "10.0.400-pre view", "10.0.400&&id", "10..400", ""])
def test_malformed_version_never_reaches_shell(tmp_path, monkeypatch, bad):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    import json
    _gj(tmp_path, json.dumps({"sdk": {"version": bad}}))
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet"  # ana surum kurulu, tam surum dogrulanamadi: yerel
    for ch in ('rm -rf', "$(", "`", "&&", "; echo"):
        assert ch not in out.run_command
    # ana surum kurulu degilse: yalnizca {major}.0 etiketi
    _env(monkeypatch, ("6.0.428",))
    out = _run(tmp_path, proj)
    if out.framework == "dotnet_docker":
        assert "sdk:10.0 " in out.run_command
        for ch in ("rm -rf", "$(", "`", "&&"):
            assert ch not in out.run_command


def test_version_regex_is_strict():
    assert dd._version_key("10.0.400") and dd._version_key("10.0.400-rc.1")
    for bad in ("10.0.400\n", "10.0.400; id", "../10.0.400", "10.0", "v10.0.400", "10.0.400-"):
        assert dd._version_key(bad) is None or bad.strip() == "10.0.400"


def test_no_global_json_unchanged(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path, tfm="net10.0")
    assert _run(tmp_path, proj).framework == "dotnet"
    proj = _proj(tmp_path, rel="src/New", tfm="net11.0")
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet_docker" and "sdk:11.0 " in out.run_command


def test_global_json_without_version_falls_back_to_tfm(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path, tfm="net10.0")
    _gj(tmp_path, '{"sdk": {"rollForward": "latestMajor"}}')
    assert dd.sdk_requirement(tmp_path) == (10, None, "latestMajor")
    assert _run(tmp_path, proj).framework == "dotnet"


def test_multiple_services_each_own_image(tmp_path, monkeypatch):
    _env(monkeypatch)
    a = _proj(tmp_path, "svc/a")
    b = _proj(tmp_path, "svc/b")
    _gj(tmp_path, '{"sdk": {"version": "10.0.404"}}', "svc/a/global.json")
    _gj(tmp_path, '{"sdk": {"version": "10.0.100"}}', "svc/b/global.json")
    out = dd.maybe_containerize(_info(a, b), tmp_path)
    assert out.framework == "dotnet_docker" and len(out.services) == 2
    assert "sdk:10.0.404 " in out.services[0]["run_command"]
    assert "sdk:10.0.404 " not in out.services[1]["run_command"]  # b kendi bandinde
    assert all("DOTNET_ROLL_FORWARD=Major" in s["run_command"] for s in out.services)
    assert out.services[0]["port"] == 8000 and out.services[1]["port"] == 8001
    # hicbiri gerektirmiyorsa dokunulmaz
    _gj(tmp_path, '{"sdk": {"version": "10.0.200"}}', "svc/a/global.json")
    assert dd.maybe_containerize(_info(a, b), tmp_path).framework == "dotnet"


def test_roll_forward_env_only_in_container_command(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    assert dd.DOTNET_CONTAINER_ENV == ("DOTNET_ROLL_FORWARD=Major",)
    local = _info(proj)
    assert dd.maybe_containerize(local, tmp_path) is local  # yerel yol: nesne ve komutlar ayni
    assert "DOTNET_ROLL_FORWARD" not in local.run_command + (local.install_command or "")
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    out = _run(tmp_path, proj)
    assert out.run_command.startswith("docker run ") and "-e DOTNET_ROLL_FORWARD=Major " in out.run_command
    assert out.run_command.index("DOTNET_ROLL_FORWARD") < out.run_command.index("-v ")


def test_newer_major_container_also_gets_roll_forward(tmp_path, monkeypatch):
    # Our-Umbraco-TagHelpers / dotnet-pilot: sdk:11.0 imajinda net10.0 uygulamasi
    _env(monkeypatch)
    proj = _proj(tmp_path, tfm="net11.0")
    out = _run(tmp_path, proj)
    assert "sdk:11.0 " in out.run_command and "-e DOTNET_ROLL_FORWARD=Major " in out.run_command


def test_without_docker_unchanged(tmp_path, monkeypatch):
    _env(monkeypatch, docker=False)
    proj = _proj(tmp_path)
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    info = _info(proj)
    assert dd.maybe_containerize(info, tmp_path) is info


def test_empty_version_list_disables_rule_a(tmp_path, monkeypatch):
    _env(monkeypatch)
    monkeypatch.setattr(dd, "installed_sdk_versions", lambda: ())
    proj = _proj(tmp_path)
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    assert _run(tmp_path, proj).framework == "dotnet"


def test_non_dotnet_and_odd_run_command_untouched(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path)
    _gj(tmp_path, '{"sdk": {"version": "10.0.400"}}')
    info = _info(proj)
    info.services[0]["run_command"] = "dotnet watch run"
    assert dd.maybe_containerize(info, tmp_path) is info
    other = _info(proj)
    assert dd.maybe_containerize(StackInfo(**{**other.__dict__, "framework": "node"}), tmp_path).framework == "node"


def test_installed_sdk_versions_parses_fake_list_sdks(monkeypatch):
    out = ("6.0.428 [C:\\Program Files\\dotnet\\sdk]\n9.0.311 [C:\\Program Files\\dotnet\\sdk]\n"
           "10.0.300 [C:\\Program Files\\dotnet\\sdk]\n11.0.100-preview.1.2 [/usr/share/dotnet/sdk]\n"
           "garbage line\nbad;rm [/x]\n")
    monkeypatch.setattr(dd.shutil, "which", lambda name: "/fake/dotnet")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return type("R", (), {"stdout": out})()
    monkeypatch.setattr(dd.subprocess, "run", fake_run)
    assert dd.installed_sdk_versions() == ("6.0.428", "9.0.311", "10.0.300", "11.0.100-preview.1.2")
    dd.installed_sdk_versions()
    assert calls == [["/fake/dotnet", "--list-sdks"]]  # onbellekli, tek cagri


def test_installed_sdk_versions_empty_without_dotnet(monkeypatch):
    monkeypatch.setattr(dd.shutil, "which", lambda name: None)
    assert dd.installed_sdk_versions() == ()
    monkeypatch.setattr(dd.shutil, "which", lambda name: "/nonexistent/dotnet")

    def boom(*a, **k):
        raise OSError("yok")
    monkeypatch.setattr(dd.subprocess, "run", boom)
    assert dd.installed_sdk_versions() == ()


def test_architecture_nested_global_json_and_directory_build_props(tmp_path, monkeypatch):
    # Kural C, rafaelfgx/Architecture: kokte global.json yok; source/global.json 11.0.101, TargetFramework
    # source/Directory.Build.props icinde (csproj'da yok). Fix #135 ikisini de gormedi -> NETSDK1045.
    _env(monkeypatch)
    proj = _proj(tmp_path, "source/Web", tfm=None)
    (tmp_path / "source" / "Directory.Build.props").write_text(
        "<Project><PropertyGroup><TargetFramework>net11.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8")
    _gj(tmp_path, '{\n    "sdk": {\n        "version": "11.0.101",\n        "rollForward": "latestMajor"\n    }\n}',
        "source/global.json")
    assert dd.sdk_requirement(tmp_path, tmp_path / proj) == (11, "11.0.101", "latestMajor")
    out = _run(tmp_path, proj)
    assert out.framework == "dotnet_docker" and "sdk:11.0 " in out.run_command
    assert "-e DOTNET_ROLL_FORWARD=Major" in out.run_command


def test_directory_build_props_tfm_alone(tmp_path, monkeypatch):
    _env(monkeypatch)
    proj = _proj(tmp_path, "src/Api", tfm=None)
    (tmp_path / "Directory.Build.props").write_text(
        "<Project><PropertyGroup><TargetFrameworks>net10.0;net11.0</TargetFrameworks></PropertyGroup></Project>",
        encoding="utf-8")
    assert dd.required_sdk_major(tmp_path) == 11
    assert _run(tmp_path, proj).framework == "dotnet_docker"


def test_tfm_newer_than_global_json_wins(tmp_path, monkeypatch):
    # global.json 10.0.100 ama proje net11.0: yerelde NETSDK1045; tam surum etiketi 10.x kullanilmaz
    _env(monkeypatch)
    proj = _proj(tmp_path, tfm="net11.0")
    _gj(tmp_path, '{"sdk": {"version": "10.0.100", "rollForward": "latestMajor"}}')
    assert dd.sdk_requirement(tmp_path) == (11, None, "latestMajor")
    assert "sdk:11.0 " in _run(tmp_path, proj).run_command


def test_find_global_json_stops_at_repo_root(tmp_path):
    (tmp_path.parent / "global.json").write_text("{}", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "a" / "b").mkdir(parents=True)
    assert dd.find_global_json(repo, repo / "a" / "b") is None  # repo disina cikmaz
    _gj(repo, "{}", "a/global.json")
    assert dd.find_global_json(repo, repo / "a" / "b") == (repo / "a" / "global.json").resolve()
    (tmp_path.parent / "global.json").unlink()
