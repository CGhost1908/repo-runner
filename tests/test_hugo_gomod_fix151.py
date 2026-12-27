"""Fix #151: go.mod tasiyan Hugo siteleri ve temalari Go uygulamasi sanilmaz (`go run .` -> "no Go files in /app").

Kanit (docs/trial-runs/results.jsonl): xianmin/hugo-theme-jane, yezihack/kong-htop, zetxek/adrianmoreno.info,
gohugo-ananke/ananke, coredns/coredns.io, sergeyklay/gohugo-theme-ed.

Ag, docker ve alt surec yok: subprocess kaydeden+firlatan sahtedir, `_hugo_image` (git cagirir) sabitlenir,
shutil.which sahtedir. Dosyalar tmp_path altinda.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.services import polyglot
from backend.services.polyglot import _plan, analyze_polyglot

PORT = 8000
GOMOD = "module example.com/x\n\ngo 1.21\n"
GO_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8000", nil) }\n'
HUGO_RUN = f"hugo server --bind 0.0.0.0 --port {PORT} --baseURL http://localhost:{PORT}/ --appendPort=false"
THEME_RUN = (f"hugo server --source exampleSite --bind 0.0.0.0 --port {PORT} "
             f"--baseURL http://localhost:{PORT}/ --appendPort=false")
IMAGE = "hugomods/hugo:exts"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    calls = []

    def _fake(name):
        def _inner(*args, **kwargs):
            calls.append((name, args))
            raise AssertionError(f"subprocess.{name} cagrildi: {args!r}")
        return _inner

    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _fake(name))
    monkeypatch.setattr(polyglot, "_hugo_image", lambda repo_dir: IMAGE)
    yield
    assert calls == []


def _write(root: Path, files: dict) -> Path:
    for name, body in files.items():
        p = root / name
        if body is None:
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
    return root


def _which(monkeypatch, *available):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/fake/bin/{name}" if name in available else None)


# --- go.mod'lu siteler ---------------------------------------------------------------------------------

def test_gomod_site_with_hugo_toml_is_hugo(tmp_path):
    _write(tmp_path, {"go.mod": GOMOD, "hugo.toml": "baseURL = '/'\n", "content/_index.md": "# hi\n"})
    plan = _plan(tmp_path, PORT)
    assert plan["framework"] == "hugo" and plan["image"] == IMAGE and plan["install"] is None
    assert plan["run"] == HUGO_RUN
    assert "go run" not in plan["run"]


def test_gomod_site_via_hugo_modules_has_no_layouts_or_themes(tmp_path):
    cfg = "title = 'x'\n[module]\n[[module.imports]]\npath = 'github.com/a/theme'\n"
    _write(tmp_path, {"go.mod": GOMOD, "config.toml": cfg, "content/_index.md": "# hi\n"})
    assert _plan(tmp_path, PORT)["run"] == HUGO_RUN


def test_gomod_site_with_config_default_dir(tmp_path):
    _write(tmp_path, {"go.mod": GOMOD, "config/_default/hugo.toml": "title = 'x'\n", "content/a.md": "x\n"})
    assert _plan(tmp_path, PORT)["run"] == HUGO_RUN
    other = _write(tmp_path / "b", {"go.mod": GOMOD, "config/_default/config.yaml": "title: x\n", "content/a.md": "x\n"})
    assert _plan(other, PORT)["framework"] == "hugo"


def test_gomod_site_root_config_with_baseurl_yaml_and_json(tmp_path):
    a = _write(tmp_path / "a", {"go.mod": GOMOD, "config.yaml": "baseURL: /\ntitle: x\n", "content/a.md": "x\n"})
    assert _plan(a, PORT)["framework"] == "hugo"
    b = _write(tmp_path / "b", {"go.mod": GOMOD, "config.json": '{"baseURL": "/"}', "content/a.md": "x\n"})
    assert _plan(b, PORT)["framework"] == "hugo"
    c = _write(tmp_path / "c", {"go.mod": GOMOD, "config.yaml": "module:\n  imports:\n    - path: x/y\n",
                                "content/a.md": "x\n"})
    assert _plan(c, PORT)["framework"] == "hugo"


def test_gomod_site_keeps_fix144_npm_prefix(tmp_path):
    _write(tmp_path, {"go.mod": GOMOD, "hugo.toml": "x = 1\n", "content/a.md": "x\n", "package.json": "{}",
                      "package-lock.json": "{}"})
    assert _plan(tmp_path, PORT)["run"] == f"npm ci --no-audit --no-fund && {HUGO_RUN}"
    (tmp_path / "package-lock.json").unlink()
    assert _plan(tmp_path, PORT)["run"] == f"npm install --no-audit --no-fund && {HUGO_RUN}"


def test_go_examples_dir_main_does_not_block_hugo(tmp_path):
    _write(tmp_path, {"go.mod": GOMOD, "hugo.toml": "x = 1\n", "content/a.md": "x\n", "examples/main.go": GO_MAIN,
                      "tools/gen/main.go": GO_MAIN, "gen_test.go": GO_MAIN})
    assert _plan(tmp_path, PORT)["framework"] == "hugo"


# --- tema + exampleSite ---------------------------------------------------------------------------------

def _theme(tmp_path, cfg_name="config.toml", cfg='theme = "mytheme"\n', **extra):
    files = {"go.mod": GOMOD, "theme.toml": "name = 'x'\n", "layouts": None, "exampleSite/content/a.md": "x\n",
             f"exampleSite/{cfg_name}": cfg}
    files.update(extra)
    return _write(tmp_path, files)


def test_theme_with_example_site_links_theme_and_sets_themes_dir(tmp_path):
    plan = _plan(_theme(tmp_path), PORT)
    assert plan["framework"] == "hugo" and plan["image"] == IMAGE and plan["install"] is None
    assert plan["run"] == f"{THEME_RUN} --themesDir /tmp/themes"
    assert plan["docker_pre"] == "mkdir -p /tmp/themes && ln -sfn /app /tmp/themes/mytheme"
    assert plan["docker_only"] is True


def test_theme_command_in_docker_has_link_and_themes_dir(tmp_path, monkeypatch):
    _which(monkeypatch, "docker")
    info = analyze_polyglot(_theme(tmp_path), PORT, [], [])
    assert info.framework == "hugo_docker"
    cmd = info.run_command
    assert cmd.startswith("docker run") and f"-p {PORT}:{PORT}" in cmd and IMAGE in cmd
    assert 'sh -c "mkdir -p /tmp/themes && ln -sfn /app /tmp/themes/mytheme; hugo server --source exampleSite' in cmd
    assert cmd.endswith("--appendPort=false --themesDir /tmp/themes\"")
    assert "go run" not in cmd


def test_theme_name_from_config_default_yaml_and_lists(tmp_path):
    a = _theme(tmp_path / "a", cfg_name="config/_default/hugo.yaml", cfg="theme: yamltheme  # comment\n")
    assert _plan(a, PORT)["docker_pre"].endswith("/tmp/themes/yamltheme")
    b = _theme(tmp_path / "b", cfg_name="hugo.yaml", cfg="theme:\n  - 'bad;x'\n  - good-theme\n")
    assert _plan(b, PORT)["docker_pre"].endswith("/tmp/themes/good-theme")
    c = _theme(tmp_path / "c", cfg='theme = ["parent", "other"]\n')
    assert _plan(c, PORT)["docker_pre"].endswith("/tmp/themes/parent")
    d = _theme(tmp_path / "d", cfg_name="hugo.json", cfg='{"theme": ["parent", "mytheme"]}')
    assert _plan(d, PORT)["docker_pre"].endswith("/tmp/themes/parent")
    e = _theme(tmp_path / "mytheme", cfg='theme = ["parent", "mytheme"]\n')  # repo klasoru adi eslesir
    assert _plan(e, PORT)["docker_pre"].endswith("/tmp/themes/mytheme")


@pytest.mark.parametrize("bad", ["a;rm", "../x", "..", ".", "...", "-x", "a b", "$(id)", "a/b", "a`b`", "github.com/a/b/v2"])
def test_unsafe_theme_name_gets_no_link_and_no_themes_dir(tmp_path, bad):
    plan = _plan(_theme(tmp_path, cfg=f'theme = "{bad}"\n'), PORT)
    assert plan["framework"] == "hugo"
    assert plan["run"] == THEME_RUN
    assert "docker_pre" not in plan and "docker_only" not in plan
    assert "/tmp/themes" not in str(plan) and "--themesDir" not in plan["run"]


def test_theme_without_theme_key_gets_no_link(tmp_path):
    plan = _plan(_theme(tmp_path, cfg="title = 'x'\n"), PORT)
    assert plan["run"] == THEME_RUN and "docker_pre" not in plan


def test_safe_name_validator():
    ok = polyglot._safe_hugo_theme_name
    assert ok("hugo-theme_x.1") and ok("A9")
    assert not any(ok(n) for n in ("", ".", "..", "-a", "a b", "a;b", "a\n", "../x", "é"))


def test_local_hugo_never_receives_container_only_themes_dir(tmp_path, monkeypatch):
    repo = _theme(tmp_path)
    _which(monkeypatch, "hugo", "docker")  # yerelde hugo kurulu
    info = analyze_polyglot(repo, PORT, [], [])
    assert info.framework == "hugo_docker" and info.run_command.startswith("docker run")
    assert not info.run_command.startswith("PORT=")
    _which(monkeypatch, "hugo")  # docker yok: yerel komut uydurulmaz
    assert analyze_polyglot(repo, PORT, [], []) is None


def test_local_hugo_with_unsafe_name_uses_plain_local_command(tmp_path, monkeypatch):
    repo = _theme(tmp_path, cfg='theme = "a;rm"\n')
    _which(monkeypatch, "hugo", "docker")
    info = analyze_polyglot(repo, PORT, [], [])
    assert info.framework == "hugo"
    assert info.run_command == f"PORT={PORT} {THEME_RUN}"
    assert "/tmp/themes" not in info.run_command


# --- ne site ne exampleSite ----------------------------------------------------------------------------

def test_theme_without_example_site_is_library_never_go_run(tmp_path, monkeypatch):
    _write(tmp_path, {"go.mod": GOMOD, "theme.toml": "name = 'x'\n", "layouts": None})
    plan = _plan(tmp_path, PORT)
    assert plan["framework"] == "library" and plan["run"] is None
    _which(monkeypatch, "go", "docker", "hugo")
    info = analyze_polyglot(tmp_path, PORT, ["go.mod"], [])
    assert info.framework == "library" and info.run_command is None and info.install_command is None
    assert info.services == []
    assert any(d.startswith("Fix #151:") for d in info.detected_files)
    assert "go run" not in repr(info)


def test_theme_without_example_site_but_with_dockerfile_does_not_invent_command(tmp_path, monkeypatch):
    _write(tmp_path, {"go.mod": GOMOD, "theme.toml": "name = 'x'\n", "Dockerfile": "FROM scratch\n"})
    _which(monkeypatch, "go", "docker")
    info = analyze_polyglot(tmp_path, PORT, [], [])
    assert info.framework == "dockerfile" and "go run" not in info.run_command


# --- degismemesi gerekenler -----------------------------------------------------------------------------

def test_real_go_server_with_hugo_markers_stays_go(tmp_path):
    _write(tmp_path, {"go.mod": GOMOD, "main.go": GO_MAIN, "hugo.toml": "baseURL = '/'\n", "theme.toml": "x = 1\n",
                      "content/a.md": "x\n", "layouts": None, "exampleSite/hugo.toml": "x = 1\n"})
    plan = _plan(tmp_path, PORT)
    assert plan["framework"] == "go" and plan["image"] == "golang:1" and plan["install"] == "go mod download"
    assert plan["run"].startswith("go run") and "hugo server" not in plan["run"]
    cmd = _write(tmp_path / "c", {"go.mod": GOMOD, "cmd/srv/main.go": GO_MAIN, "config/_default/hugo.toml": "x = 1\n"})
    assert _plan(cmd, PORT)["framework"] == "go"


def test_go_project_with_generic_config_yaml_stays_go(tmp_path, monkeypatch):
    cfg = "server:\n  port: 8080\n  baseURL: /api\ntheme: dark\nmodule: billing\n"
    _write(tmp_path, {"go.mod": GOMOD, "config.yaml": cfg, "main.go": GO_MAIN, "content/a.md": "x\n"})
    assert _plan(tmp_path, PORT)["framework"] == "go"
    lib = _write(tmp_path / "lib", {"go.mod": GOMOD, "config.yaml": cfg, "lib.go": "package lib\n", "content/a.md": "x\n"})
    assert _plan(lib, PORT)["framework"] == "go"  # genel config.yaml (baseURL yalniz girintili) Hugo isareti degil
    _which(monkeypatch, "go", "docker")
    info = analyze_polyglot(lib, PORT, [], [])
    assert info.framework == "library" and any(d.startswith("Fix #118:") for d in info.detected_files)
    plain = _write(tmp_path / "plain", {"go.mod": GOMOD, "config.yaml": "theme: dark\nmodule: x\n", "lib.go": "package lib\n"})
    assert _plan(plain, PORT)["framework"] == "go"


def test_theme_key_alone_or_bare_module_word_is_not_a_hugo_marker(tmp_path):
    for i, cfg in enumerate(("theme = 'dark'\n", "module = 'x'\n", "[server]\nbaseURL = 'x'\n", "[module]\nname = 'x'\n",
                             "theme: x\n", "  baseURL: x\n", "module:\n  name: x\n")):
        name = "config.yaml" if ":" in cfg else "config.toml"
        d = _write(tmp_path / str(i), {"go.mod": GOMOD, name: cfg, "lib.go": "package lib\n", "content/a.md": "x\n"})
        assert _plan(d, PORT)["framework"] == "go", cfg


def test_go_library_unchanged(tmp_path, monkeypatch):
    _write(tmp_path, {"go.mod": GOMOD, "client.go": "package client\n", "examples/demo/main.go": GO_MAIN})
    assert _plan(tmp_path, PORT)["framework"] == "go"
    _which(monkeypatch, "go", "docker")
    info = analyze_polyglot(tmp_path, PORT, [], [])
    assert info.framework == "library" and any(d.startswith("Fix #118:") for d in info.detected_files)


def test_site_without_gomod_command_is_byte_identical(tmp_path):
    _write(tmp_path, {"hugo.toml": "x = 1\n", "content/a.md": "x\n", "layouts": None})
    assert _plan(tmp_path, PORT) == dict(framework="hugo", tool="hugo", image=IMAGE, install=None, run=HUGO_RUN)
    gen = _write(tmp_path / "g", {"config.yaml": "title: x\n", "content/a.md": "x\n", "themes": None})
    assert _plan(gen, PORT) == dict(framework="hugo", tool="hugo", image=IMAGE, install=None, run=HUGO_RUN)
    pk = _write(tmp_path / "p", {"config.toml": "x = 1\n", "content/a.md": "x\n", "layouts": None, "package.json": "{}"})
    assert _plan(pk, PORT)["run"] == f"npm install --no-audit --no-fund && {HUGO_RUN}"


def test_theme_without_gomod_runs_example_site(tmp_path):
    # Fix #544: go.mod'suz tema da kendi exampleSite sitesini calistirir (once plan yoktu, repo `unknown` kaliyordu)
    _write(tmp_path, {"theme.toml": "name = 'x'\n", "layouts": None, "exampleSite/config.toml": "theme = 'x'\n"})
    assert "--source exampleSite" in _plan(tmp_path, PORT)["run"]
    cfg_only = _write(tmp_path / "c", {"config.toml": "x = 1\n", "content/a.md": "x\n"})
    assert _plan(cfg_only, PORT) is None


def test_site_without_gomod_docker_command_has_no_theme_link(tmp_path, monkeypatch):
    _write(tmp_path, {"hugo.toml": "x = 1\n", "content/a.md": "x\n", "layouts": None})
    _which(monkeypatch, "docker")
    cmd = analyze_polyglot(tmp_path, PORT, [], []).run_command
    assert "/tmp/themes" not in cmd and "--themesDir" not in cmd and "--source" not in cmd
    assert f'{IMAGE} sh -c "{HUGO_RUN}"' in cmd
