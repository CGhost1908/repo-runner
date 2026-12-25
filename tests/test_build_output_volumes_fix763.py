"""Fix #763/#764: Java, .NET derleme ciktilari ve ara adimin node_modules'u kapsayicida adli birimde durur. Docker calismaz."""
import re
import subprocess

import pytest

from backend.services import build_volumes, dotnet_docker, polyglot, windows_container as wc
from backend.services.stack_info import StackInfo

POM = ("<project><artifactId>a</artifactId><dependencies><dependency><groupId>org.springframework.boot</groupId>"
       "<artifactId>spring-boot-starter-web</artifactId></dependency></dependencies><build><plugins><plugin>"
       "<groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>")
GRADLE = "plugins { id 'org.springframework.boot' version '3.5.0' }\n"


def _write(root, files):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _mounts(cmd):
    return set(re.findall(r" -v rr_cache_[a-z0-9_]+:/app/(\S+)", cmd))


def _command(repo, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "docker" if name == "docker" else None)
    return polyglot.analyze_polyglot(repo, 8301, [], [], force_container=True).run_command


def _git(repo, *paths):
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-f", *paths], check=True, capture_output=True)


def test_gradle_project_cache_and_every_module_build(tmp_path, monkeypatch):
    repo = _write(tmp_path / "miru", {"build.gradle": GRADLE, "settings.gradle": "include 'miru-core'\n",
                                      "miru-core/build.gradle.kts": "plugins {}\n", "docs/readme.txt": "x"})
    assert _mounts(_command(repo, monkeypatch)) == {".gradle", "build", "miru-core/build"}


def test_maven_target_of_every_module(tmp_path, monkeypatch):
    pom = POM
    repo = _write(tmp_path / "svc", {"pom.xml": pom, "core/pom.xml": "<project><artifactId>core</artifactId></project>", "core/src/main/java/A.java": "class A {}"})
    assert _mounts(_command(repo, monkeypatch)) == {"target", "core/target"}


@pytest.mark.parametrize("files", [
    {"pom.xml": POM.replace("</project>", "<plugin><artifactId>maven-clean-plugin</artifactId></plugin></project>")},
    {"build.gradle": GRADLE + "tasks.named('build') { dependsOn 'clean' }\n"},
], ids=["maven", "gradle"])
def test_build_that_deletes_its_own_output_folder_gets_no_volume(tmp_path, monkeypatch, files):
    """Birimin baglandigi klasor silinemez (`Device or resource busy`)."""
    assert not {m for m in _mounts(_command(_write(tmp_path / "a", files), monkeypatch)) if m != ".gradle"}


def test_tracked_build_folder_stays_visible(tmp_path, monkeypatch):
    repo = _write(tmp_path / "a", {"build.gradle": GRADLE, "build/versions.properties": "x=1\n"})
    _git(repo, "build.gradle", "build/versions.properties")
    assert _mounts(_command(repo, monkeypatch)) == {".gradle"}


def test_untracked_old_output_is_replaced_by_the_volume(tmp_path, monkeypatch):
    repo = _write(tmp_path / "a", {"build.gradle": GRADLE, "build/classes/A.class": "x"})
    _git(repo, "build.gradle")
    assert _mounts(_command(repo, monkeypatch)) == {".gradle", "build"}


def test_too_many_modules_leave_the_command_unchanged(tmp_path):
    repo = _write(tmp_path / "a", {f"m{i}/pom.xml": "<project/>" for i in range(build_volumes.MAX_VOLUMES + 1)})
    assert build_volumes.maven(repo) == ()


def _dotnet(tmp_path, monkeypatch, services):
    for name, value in (("installed_sdk_majors", {8}), ("installed_sdk_versions", ["8.0.100"])):
        monkeypatch.setattr(dotnet_docker, name, lambda value=value: value)
    monkeypatch.setattr(dotnet_docker.shutil, "which", lambda _n: "docker")
    svcs = [{"id": p, "framework": "dotnet", "port": 8301 + i, "run_command": f'dotnet run --project "{p}" --urls http://0.0.0.0:{8301 + i}'}
            for i, p in enumerate(services)]
    info = StackInfo(framework="dotnet", is_standard=True, install_command=None, has_dockerfile=False, detected_files=[], run_command=svcs[0]["run_command"], services=svcs)
    return dotnet_docker.maybe_containerize(info, tmp_path).services


CSPROJ = '<Project><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>{}</Project>'
REF = '<ItemGroup><ProjectReference Include="..\\Core\\Core.csproj" /></ItemGroup>'


def test_dotnet_bin_and_obj_of_the_project_and_its_references(tmp_path, monkeypatch):
    _write(tmp_path, {"Web/Web.csproj": CSPROJ.format(REF), "Core/Core.csproj": CSPROJ.format(""), "Other/Other.csproj": CSPROJ.format("")})
    cmd = _dotnet(tmp_path, monkeypatch, ["Web/Web.csproj"])[0]["run_command"]
    assert _mounts(cmd) == {"Web/bin", "Web/obj", "Core/bin", "Core/obj"}


def test_dotnet_separate_build_container_shares_the_volumes(tmp_path, monkeypatch):
    """Fix #311: `dotnet build` ayri kapsayicida kosar, `dotnet run --no-build` onun ciktisini okur."""
    _write(tmp_path, {"Web/Web.csproj": CSPROJ.format(REF), "Api/Api.csproj": CSPROJ.format(REF), "Core/Core.csproj": CSPROJ.format("")})
    for svc in _dotnet(tmp_path, monkeypatch, ["Web/Web.csproj", "Api/Api.csproj"]):
        volumes = re.findall(r" -v (rr_cache_\S+)", svc["run_command"])
        assert volumes and volumes == re.findall(r" -v (rr_cache_\S+)", svc["install_command"])


def test_pretalx_frontend_built_inside_pip_install(tmp_path, monkeypatch):
    """Fix #764 (c0d6ac7): `Building wheel for pretalx` 900-1810. saniyeler; _build.py `npm ci` src/pretalx/frontend'de kosar."""
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda _name: "docker")
    _write(tmp_path, {"pyproject.toml": "[project]\nname='pretalx'\n", "src/pretalx/frontend/package.json": "{}",
                      "src/pretalx/frontend/package-lock.json": "{}", "doc/package.json": "{}"})
    svc = {"id": "backend", "port": 8301, "framework": "django", "working_dir": ".", "install_command": "pip install .",
           "run_command": "python src/manage.py runserver 0.0.0.0:8301"}
    sig = wc.Signature("python_build_tool", "#229", "npm")
    assert _mounts(wc.container_service(svc, tmp_path, sig)["run_command"]) == {"src/pretalx/frontend/node_modules"}


@pytest.mark.parametrize("script, host, wanted", [
    ("(cd frontend && npm install && npm run build); cargo run", False, True),
    ("(cd frontend && npm install && npm run build); cargo run", True, True),
    ("(cd frontend && npm run build); cargo run", True, False),
    ("cargo run", False, False),
], ids=["kurulum", "kurulum-eski-modul", "kurulumsuz-hazir-modul", "npm-yok"])
def test_node_modules_volume_only_where_the_script_uses_npm(tmp_path, script, host, wanted):
    _write(tmp_path, {"frontend/package.json": "{}", **({"frontend/node_modules/a/index.js": ""} if host else {})})
    assert (_mounts(polyglot._containerize(tmp_path, 8301, "rust:1", None, script)) == {"frontend/node_modules"}) is wanted


def test_pnpm_store_joins_the_modules_volume(tmp_path):
    _write(tmp_path, {"web/package.json": "{}", "web/pnpm-lock.yaml": ""})
    cmd = polyglot._containerize(tmp_path, 8301, "golang:1", None, "(cd 'web' && npm install -g pnpm && pnpm install); go run .")
    assert "-e npm_config_store_dir=/app/web/node_modules/.rr-pnpm-store " in cmd and _mounts(cmd) == {"web/node_modules"}
