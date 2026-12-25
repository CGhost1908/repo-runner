"""Fix #334: a .NET csproj that calls npm/yarn from an MSBuild target gets Node inside the SDK container
(iqasport/referee_hub: MSB6006 "yarn" exited with code 1, dotnet/sdk has no Node). Offline: tmp_path only."""
import re

import pytest

from backend.services import dotnet_docker as dd
from backend.services.stack_info import StackInfo

PROJ = "src/Web/Web.csproj"
RUN = f'dotnet run --project "{PROJ}" --urls http://0.0.0.0:8301'
HEAD = '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net11.0</TargetFramework></PropertyGroup>'


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _info(root):
    return StackInfo(framework="dotnet", install_command=None, run_command=RUN, entrypoint=None,
                     is_standard=False, has_dockerfile=False,
                     services=[{"framework": "dotnet", "run_command": RUN, "port": 8301}], detected_files=[])


def _run(tmp_path, monkeypatch, csproj, files=()):
    _w(tmp_path, PROJ, csproj)
    for rel, text in files:
        _w(tmp_path, rel, text)
    monkeypatch.setattr(dd.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(dd, "installed_sdk_majors", lambda: (10,))  # net11 needs the SDK image
    monkeypatch.setattr(dd, "installed_sdk_versions", lambda: ("10.0.300",))
    return dd.maybe_containerize(_info(tmp_path), tmp_path)


def test_spa_root_signal_installs_node(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, HEAD + "<PropertyGroup><SpaRoot>ClientApp\\</SpaRoot></PropertyGroup></Project>")
    cmd = out.run_command
    assert out.framework == "dotnet_docker" and "nodejs.org/dist/v24.11.0/node-v24.11.0-linux-" in cmd
    assert "apt" not in cmd and "npm install -g" not in cmd  # no yarn/pnpm needed for a bare SpaRoot
    assert cmd.index("nodejs.org") < cmd.index("dotnet run")
    assert any("Fix #334" in n and PROJ in n for n in out.detected_files)


def test_exec_npm_signal_with_engines_version(tmp_path, monkeypatch):
    csproj = HEAD + '<Target Name="B"><Exec Command="npm run build" WorkingDirectory="web"/></Target></Project>'
    out = _run(tmp_path, monkeypatch, csproj, [("web/package.json", '{"engines": {"node": ">=20.19.0"}}')])
    assert "v20.19.0/node-v20.19.0-linux-" in out.run_command


def test_exec_yarn_and_yarn_msbuild_sdk_install_yarn(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, HEAD + '<Target Name="B"><Exec Command="yarn build"/></Target></Project>',
               [(".nvmrc", "v22\n")])
    assert "v22.21.0/" in out.run_command and "npm install -g yarn" in out.run_command
    assert dd.node_prelude("20.19.0", "yarn").count("npm install -g yarn") == 1


def test_shell_safe_prelude():
    pre = dd.node_prelude("24.11.0", "pnpm")
    assert '"' not in pre and "$" not in pre and "apt" not in pre


@pytest.mark.parametrize("csproj", [
    HEAD + "</Project>",
    HEAD + '<Target Name="B"><Exec Command="docker build ."/></Target></Project>',
    HEAD + '<!-- <SpaRoot>x</SpaRoot> <Exec Command="npm ci"/> --></Project>',
])
def test_no_signal_output_byte_identical(tmp_path, monkeypatch, csproj):
    out = _run(tmp_path, monkeypatch, csproj, [("web/package.json", '{"engines": {"node": "20"}}')])
    expected = ('docker run --rm --name rr_%s_8301 -p 8301:8301 -e PORT=8301 -e DOTNET_ROLL_FORWARD=Major '
                '-v "%s:/app" -w /app mcr.microsoft.com/dotnet/sdk:11.0 sh -c "%s"'
                % (tmp_path.name.lower().replace("_", "").replace("-", "")[:30], tmp_path.resolve().as_posix(),
                   f"dotnet run --project {PROJ} --urls http://0.0.0.0:8301"))
    assert re.sub(r" -v rr_cache_\S+", "", out.run_command) == expected  # Fix #763: bin/obj birimleri
    assert not any("Fix #334" in n for n in out.detected_files)
    assert "nodejs.org" not in out.run_command
