"""Fix #797: Turkce Windows'ta .NET `"integer".ToUpper()` -> `İNTEGER` (Deali-Axy/StarBlog a76bebd, kok 500)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend.services import dotnet_culture, dotnet_ef, process_runner

HOOK = Path("C:/rr/RepoRunnerCultureHook.dll")


@pytest.fixture
def turkish(monkeypatch):
    monkeypatch.setattr(dotnet_culture, "system_culture", lambda: "tr-TR")
    monkeypatch.setattr(dotnet_culture, "ensure_hook", lambda base=None: HOOK)


def test_only_a_native_dotnet_process_on_a_dotted_i_system_gets_the_hook(turkish, monkeypatch):
    run = ["dotnet", "run", "--project", "a.csproj"]
    assert dotnet_culture.with_neutral_culture(run, {"A": "1"}) == {"A": "1", dotnet_culture.HOOKS: str(HOOK)}
    assert dotnet_culture.with_neutral_culture(["docker", "run", "x", "dotnet"], {}) == {}
    monkeypatch.setattr(dotnet_culture, "system_culture", lambda: "en-US")
    assert dotnet_culture.with_neutral_culture(run, {}) == {}


def test_an_existing_hook_is_kept_and_a_missing_one_never_reaches_the_process(turkish, monkeypatch):
    own = {dotnet_culture.HOOKS: "C:/own.dll"}
    assert dotnet_culture.with_neutral_culture(["dotnet", "run"], own)[dotnet_culture.HOOKS] == f"C:/own.dll{os.pathsep}{HOOK}"
    monkeypatch.setattr(dotnet_culture, "ensure_hook", lambda base=None: None)
    lines = []
    assert dotnet_culture.with_neutral_culture(["dotnet", "run"], own, lines.append) == own
    assert "#797" in lines[0]


def test_no_hook_when_the_oldest_runtime_could_not_load_it(tmp_path):
    for folder in ("shared/Microsoft.NETCore.App/3.1.32", "packs/Microsoft.NETCore.App.Ref/6.0.36/ref/net6.0",
                   "sdk/10.0.300/Roslyn/bincore"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "sdk/10.0.300/Roslyn/bincore/csc.dll").write_bytes(b"")
    (tmp_path / "packs/Microsoft.NETCore.App.Ref/6.0.36/ref/net6.0/System.Runtime.dll").write_bytes(b"")
    args = (tmp_path, tmp_path / "o.dll", tmp_path / "s.cs")
    assert dotnet_culture._compile_command(*args) is None
    (tmp_path / "shared/Microsoft.NETCore.App/3.1.32").rename(tmp_path / "shared/Microsoft.NETCore.App/6.0.36")
    assert dotnet_culture._compile_command(*args)


def test_the_server_process_is_started_with_the_hook(turkish, monkeypatch, tmp_path):
    seen = {}

    def popen(cmd, **kw):
        seen.update(kw["env"])
        raise RuntimeError("stop")
    monkeypatch.setattr(process_runner.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError):
        process_runner.ProcessRunner().start("r", ["dotnet", "run"], tmp_path)
    assert seen[dotnet_culture.HOOKS].endswith(str(HOOK))


def test_the_migration_step_uses_the_same_culture(turkish, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(dotnet_ef, "ensure_tool", lambda version, log: tmp_path / "dotnet-ef.exe")
    monkeypatch.setattr(dotnet_ef.step_stream, "run", lambda cmd, **kw: seen.update(kw["env"]) or 0)
    dotnet_ef.apply([dotnet_ef.Step("Ctx", "a.csproj", "a.csproj", "10.0.3", "Data Source=a.db", {})], tmp_path, {}, lambda _: None)
    assert seen[dotnet_culture.HOOKS].endswith(str(HOOK))


PROBE = """using System; using System.Globalization; using System.Threading;
class P { static void Main() {
  Console.OutputEncoding = System.Text.Encoding.UTF8;
  string other = null; var t = new Thread(() => other = "integer".ToUpper()); t.Start(); t.Join();
  Console.Write("integer".ToUpper() + " " + other + " ");
  CultureInfo.CurrentCulture = new CultureInfo("tr-TR"); Console.Write("integer".ToUpper());
} }"""


@pytest.mark.skipif(sys.platform != "win32" or shutil.which("dotnet") is None, reason="yerel .NET SDK gerekir")
def test_real_process_uppercases_like_en_us_and_the_app_may_still_choose_turkish(tmp_path):
    hook = dotnet_culture.ensure_hook(tmp_path / "tool")
    root = Path(shutil.which("dotnet")).resolve().parent
    if hook is None:
        pytest.skip("SDK derleyicisi ya da uygun basvuru paketi yok")
    source, probe = tmp_path / "p.cs", tmp_path / "p.dll"
    source.write_text(PROBE, encoding="utf-8")
    refs = dotnet_culture._versions(root / "packs/Microsoft.NETCore.App.Ref")[0][1] / "ref"
    command = [c for c in dotnet_culture._compile_command(root, probe, source) if not c.startswith(("-r:", "-target:"))]
    names = ("System.Runtime", "System.Console", "System.Threading", "System.Threading.Thread", "System.Runtime.Extensions")
    extra = [f"-r:{f}" for n in names for f in refs.glob(f"net*/{n}.dll")]
    subprocess.run([*command, "-target:exe", *extra], check=True, capture_output=True, timeout=60)

    for version in {v[0]: v for v, _ in dotnet_culture._versions(root / "shared/Microsoft.NETCore.App")}.values():
        (tmp_path / "p.runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {"framework": {
            "name": "Microsoft.NETCore.App", "version": ".".join(map(str, version))}}}), encoding="utf-8")
        out = subprocess.run(["dotnet", str(probe)], env={**os.environ, dotnet_culture.HOOKS: str(hook)}, capture_output=True, timeout=60)
        assert out.stdout.decode("utf-8-sig").split() == ["INTEGER", "INTEGER", "İNTEGER"], (version, out.stderr)
