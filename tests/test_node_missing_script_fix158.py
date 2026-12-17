"""Fix #158: package.json'da olmayan betigi cagiran komut hicbir Node dalindan uretilmez."""
import json
import re
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import _resolve_js_framework_run, _safe_main_file
from backend.services.node_pm import adapt_commands, containerize_node_service

PHANTOM = re.compile(r"npm (?:run (?P<s>[\w:.-]+)|(?P<st>start))")


def _pkg(root: Path, data, name: str = "package.json") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    p = root / name
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def _inspect(root: Path, data, port: int = 8000) -> dict:
    return StackDetector()._inspect_package_json(_pkg(root, data), port)


def _assert_no_phantom(cmd, scripts: dict):
    """Komuttaki her 'npm|pnpm|yarn run X' / 'start' package.json'da tanimli olmali (start: server.js ayri test)."""
    for m in re.finditer(r"(?:npm|pnpm|yarn) (?:run )?(?P<s>start|dev|serve)\b", cmd or ""):
        assert m.group("s") in scripts, f"hayalet betik {m.group('s')!r}: {cmd}"


# ---------------------------------------------------------------- _resolve_js_framework_run (Fix #77 dali)
def test_resolve_empty_scripts_returns_none():
    assert _resolve_js_framework_run({}, "vite", 8000, True) is None


def test_resolve_no_match_returns_none():
    assert _resolve_js_framework_run({"test": "jest", "build": "vite build"}, "vite", 8000, True) is None


def test_resolve_valid_dev_unchanged():
    assert _resolve_js_framework_run({"dev": "vite"}, "vite", 8000, True) == ("npm run dev -- --host 0.0.0.0 --port 8000", 8000)


def test_resolve_tool_script_still_matched():
    assert _resolve_js_framework_run({"web": "vite"}, "vite", 8000, True)[0] == "npm run web -- --host 0.0.0.0 --port 8000"


# ---------------------------------------------------------------- vite / next / astro
def test_vite_library_without_scripts_has_no_command(tmp_path):  # betiksiz vite kutuphanesi (index.html yok)
    info = _inspect(tmp_path, {"name": "lib", "devDependencies": {"vite": "^5"}, "scripts": {"test": "vitest", "build": "vite build"}})
    assert info["run_command"] is None
    assert "Fix #158" in info["note"]


def test_vite_app_without_scripts_uses_local_exec(tmp_path):  # index.html'li betiksiz vite uygulamasi
    (tmp_path / "index.html").write_text("<html></html>")
    info = _inspect(tmp_path, {"devDependencies": {"vite": "^5"}, "scripts": {"lint": "eslint ."}})
    assert info["run_command"] == "npx --no-install vite --host 0.0.0.0 --port 8000"
    assert "Fix #158" in info["note"]


def test_vite_dependency_alone_is_not_enough_for_pnpm(tmp_path):
    (tmp_path / "pnpm-lock.yaml").write_text("")
    info = _inspect(tmp_path, {"devDependencies": {"vite": "^5"}})
    assert info["run_command"] is None


@pytest.mark.parametrize("lock,expected", [
    (None, "npx --no-install vite --host 0.0.0.0 --port 8000"),
    ("pnpm-lock.yaml", "pnpm exec vite --host 0.0.0.0 --port 8000"),
    ("yarn.lock", "yarn run vite --host 0.0.0.0 --port 8000"),
    ("bun.lockb", "bun run vite --host 0.0.0.0 --port 8000"),
])
def test_exec_form_follows_package_manager(tmp_path, lock, expected):
    (tmp_path / "index.html").write_text("<html></html>")
    if lock:
        (tmp_path / lock).write_text("")
    assert _inspect(tmp_path, {"devDependencies": {"vite": "^5"}})["run_command"] == expected


def test_vite_valid_dev_command_unchanged(tmp_path):
    (tmp_path / "index.html").write_text("")
    info = _inspect(tmp_path, {"devDependencies": {"vite": "^5"}, "scripts": {"dev": "vite", "build": "vite build"}})
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0 --port 8000"
    assert "note" not in info


def test_next_app_dir_without_scripts(tmp_path):
    (tmp_path / "src" / "app").mkdir(parents=True)
    info = _inspect(tmp_path, {"dependencies": {"next": "14"}})
    assert info["run_command"] == "npx --no-install next dev -p 8000"


def test_next_dependency_without_pages_has_no_command(tmp_path):
    assert _inspect(tmp_path, {"dependencies": {"next": "14"}})["run_command"] is None


def test_next_valid_dev_unchanged(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"next": "14"}, "scripts": {"dev": "next dev"}})
    assert info["run_command"] == "npm run dev -- -p 8000"


def test_astro_src_pages_without_scripts(tmp_path):
    (tmp_path / "src" / "pages").mkdir(parents=True)
    info = _inspect(tmp_path, {"dependencies": {"astro": "4"}})
    assert info["run_command"] == "npx --no-install astro dev --host 0.0.0.0 --port 8000"


def test_astro_without_pages_has_no_command(tmp_path):
    assert _inspect(tmp_path, {"dependencies": {"astro": "4"}, "scripts": {"build": "astro build"}})["run_command"] is None


# ---------------------------------------------------------------- Angular / CRA / Vue
def test_angular_without_start_but_with_ng_dev_script(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"@angular/core": "17"}, "devDependencies": {"@angular/cli": "17"},
                               "scripts": {"dev": "ng serve"}})
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0 --port 8000"


def test_angular_orchestrated_dev_gets_no_flags(tmp_path):  # shipkeep: dev = zincir; bayraklar son komuta gitmesin
    info = _inspect(tmp_path, {"dependencies": {"@angular/core": "17"}, "scripts": {"dev": "pnpm infra && nx run-many -t serve"}})
    assert info["run_command"] == "npm run dev"


def test_angular_without_any_script_no_command_or_local_ng(tmp_path):
    data = {"dependencies": {"@angular/core": "17"}, "devDependencies": {"@angular/cli": "17"}}
    assert _inspect(tmp_path / "a", data)["run_command"] is None
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "angular.json").write_text("{}")
    assert _inspect(tmp_path / "b", data)["run_command"] == "npx --no-install ng serve --host 0.0.0.0 --port 8000"


def test_angular_valid_start_unchanged(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"@angular/core": "17"}, "scripts": {"start": "ng serve"}})
    assert info["run_command"] == "npm start -- --host 0.0.0.0 --port 8000"


def test_cra_without_start_has_no_command(tmp_path):
    assert _inspect(tmp_path, {"dependencies": {"react-scripts": "5"}, "scripts": {"build": "react-scripts build"}})["run_command"] is None


def test_cra_with_public_index_uses_local_tool(tmp_path):
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "index.html").write_text("")
    info = _inspect(tmp_path, {"dependencies": {"react-scripts": "5"}})
    assert info["run_command"] == "PORT=8000 npx --no-install react-scripts start"


def test_cra_valid_start_unchanged(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"react-scripts": "5"}, "scripts": {"start": "react-scripts start"}})
    assert info["run_command"] == "PORT=8000 npm start"


def test_vue_without_dev_serve_has_no_command(tmp_path):
    assert _inspect(tmp_path, {"dependencies": {"vue": "3"}, "scripts": {"build": "webpack"}})["run_command"] is None


def test_vue_valid_serve_unchanged_and_dev_unchanged(tmp_path):
    assert _inspect(tmp_path / "a", {"dependencies": {"vue": "3"}, "scripts": {"serve": "vue-cli-service serve"}})["run_command"] == \
        "npm run serve -- --port 8000"
    assert _inspect(tmp_path / "b", {"dependencies": {"vue": "3"}, "scripts": {"dev": "x"}})["run_command"] == "npm run dev -- --port 8000"


# ---------------------------------------------------------------- Express / genel Node / server.js / main
def test_express_without_scripts_and_no_server_has_no_command(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"express": "4"}, "scripts": {"test": "jest"}})
    assert info["run_command"] is None and "Fix #158" in info["note"]


def test_express_with_server_js_keeps_npm_start(tmp_path):  # server.js'li proje bugunku gibi
    (tmp_path / "server.js").write_text("require('express')().listen(3000)")
    info = _inspect(tmp_path, {"dependencies": {"express": "4"}})
    assert info["run_command"] == "PORT=8000 npm start"


def test_express_valid_scripts_unchanged(tmp_path):
    assert _inspect(tmp_path / "a", {"dependencies": {"express": "4"}, "scripts": {"start": "node app.js"}})["run_command"] == "PORT=8000 npm start"
    assert _inspect(tmp_path / "b", {"dependencies": {"express": "4"}, "scripts": {"dev": "nodemon"}})["run_command"] == "PORT=8000 npm run dev"


def test_generic_node_without_start_has_no_command(tmp_path):  # docsight / FileSync / seo-agent-tools kalibi
    info = _inspect(tmp_path, {"scripts": {"test": "node --test", "lint": "eslint ."}})
    assert info["run_command"] is None and info["framework"] == "node"


def test_generic_node_serve_script_is_used(tmp_path):
    assert _inspect(tmp_path, {"scripts": {"serve": "http-server ."}})["run_command"] == "PORT=8000 npm run serve"


def test_generic_node_valid_start_and_dev_unchanged(tmp_path):
    assert _inspect(tmp_path / "a", {"scripts": {"start": "node x.js"}})["run_command"] == "PORT=8000 npm start"
    assert _inspect(tmp_path / "b", {"scripts": {"dev": "node x.js"}})["run_command"] == "npm run dev -- --port 8000"


def test_main_file_with_listen_runs_with_node(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.js").write_text("http.createServer(h).listen(3000)")
    info = _inspect(tmp_path, {"main": "./src/app.js"})
    assert info["run_command"] == "PORT=8000 node src/app.js"


def test_main_file_without_listen_has_no_command(tmp_path):
    (tmp_path / "index.js").write_text("module.exports = {}")
    assert _inspect(tmp_path, {"main": "index.js"})["run_command"] is None


@pytest.mark.parametrize("main", ["../evil.js", "/etc/passwd", "a b.js", "x;rm -rf.js", "..\\evil.js", "$(id).js", "sub/../../evil.js", "app.py", ""])
def test_main_outside_repo_or_unsafe_is_rejected(tmp_path, main):
    root = tmp_path / "repo"
    root.mkdir()
    (tmp_path / "evil.js").write_text("app.listen(1)")
    assert _safe_main_file(root, main) is None
    assert _safe_main_file(root, 5) is None


def test_main_symlink_escape_is_rejected(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (tmp_path / "outside.js").write_text("app.listen(1)")
    try:
        (root / "link.js").symlink_to(tmp_path / "outside.js")
    except OSError:
        pytest.skip("symlink olusturulamadi")
    assert _safe_main_file(root, "link.js") is None


# ---------------------------------------------------------------- bozuk / sozluk olmayan package.json
@pytest.mark.parametrize("raw", ["{broken", "[]", '"text"', "null", "42", '{"scripts": []}', '{"scripts": {"dev": null, "start": 5}}'])
def test_broken_or_non_dict_package_json_does_not_crash(tmp_path, raw):
    info = _inspect(tmp_path, raw)
    assert info["run_command"] is None


@pytest.mark.parametrize("raw", ["[]", '"text"', "null", '{"scripts": "x"}'])
def test_analyze_survives_non_dict_package_json(tmp_path, raw):
    _pkg(tmp_path, raw)
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.run_command is None


# ---------------------------------------------------------------- _node/analyze: monorepo, backend+frontend, kutuphane
def test_monorepo_root_without_scripts_picks_app_package(tmp_path):  # Fix #121 korunur
    _pkg(tmp_path, {"name": "root", "workspaces": ["apps/*"], "scripts": {"format": "prettier ."}})
    _pkg(tmp_path / "apps" / "web", {"name": "web", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "5"}})
    info = StackDetector().analyze(tmp_path, 8000)
    svc = info.services[0]
    assert svc["working_dir"] == "apps/web" and svc["run_command"].startswith("npm run dev")
    assert "Fix #121" in svc["note"]


def test_monorepo_root_without_any_runnable_package_has_no_command(tmp_path):  # supabase-js kalibi
    _pkg(tmp_path, {"name": "root", "private": True, "workspaces": ["packages/*"], "devDependencies": {"vite": "5"},
                    "scripts": {"release": "x"}})
    _pkg(tmp_path / "packages" / "core", {"name": "core", "main": "dist/index.js", "scripts": {"build": "tsdown"}})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.run_command is None
    assert info.framework == "library"  # workspace paketi kutuphane isaretli


def test_single_package_with_bin_is_cli_and_with_main_is_library(tmp_path):
    _pkg(tmp_path / "a", {"name": "a", "bin": {"a": "cli.js"}, "private": True, "scripts": {"test": "x"}})
    assert StackDetector().analyze(tmp_path / "a", 8000).framework == "cli"
    _pkg(tmp_path / "b", {"name": "b", "main": "index.js", "private": True, "scripts": {"test": "x"}})
    assert StackDetector().analyze(tmp_path / "b", 8000).framework == "library"


def test_single_package_without_markers_returns_command_not_found(tmp_path):
    _pkg(tmp_path, {"name": "x", "private": True, "scripts": {"test": "x"}})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "node" and info.run_command is None and info.services == []
    assert any("Fix #158" in n for n in info.detected_files)


def test_backend_plus_scriptless_frontend_drops_only_frontend(tmp_path):  # FileSync / docsight kalibi
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n")
    (tmp_path / "requirements.txt").write_text("flask\n")
    _pkg(tmp_path, {"name": "tests", "scripts": {"test": "node --test"}})
    info = StackDetector().analyze(tmp_path, 8000)
    assert [s["id"] for s in info.services] == ["backend"]
    assert info.services[0]["run_command"]
    assert any("Fix #158" in n for n in info.detected_files)  # neden kullaniciya gorunen notta


def test_backend_plus_frontend_with_script_keeps_note_and_command(tmp_path):
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n")
    (tmp_path / "requirements.txt").write_text("flask\n")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("")
    _pkg(tmp_path / "web", {"devDependencies": {"vite": "5"}})
    info = StackDetector().analyze(tmp_path, 8000)
    fe = [s for s in info.services if s["id"] == "frontend"]
    assert fe and fe[0]["run_command"].startswith("npx --no-install vite") and "Fix #158" in fe[0]["note"]


def test_root_note_and_workspace_note_are_both_kept(tmp_path):
    _pkg(tmp_path, {"workspaces": ["apps/*"], "scripts": {"format": "x"}})
    (tmp_path / "apps" / "web").mkdir(parents=True)
    (tmp_path / "apps" / "web" / "server.js").write_text("")
    _pkg(tmp_path / "apps" / "web", {"name": "web", "dependencies": {"express": "4"}, "scripts": {"start": "node server.js"}})
    info = StackDetector().analyze(tmp_path, 8000)
    assert "Fix #121" in info.services[0]["note"]


# ---------------------------------------------------------------- adapt_commands / containerize_node_service
def test_adapt_commands_exec_forms_and_npm_untouched():
    base = {"install_command": "npm install", "run_command": "npx --no-install vite --host 0.0.0.0 --port 1"}
    assert adapt_commands(base, "npm") is base
    assert adapt_commands(base, "pnpm")["run_command"] == "pnpm exec vite --host 0.0.0.0 --port 1"
    assert adapt_commands(base, "yarn")["run_command"] == "yarn run vite --host 0.0.0.0 --port 1"
    assert adapt_commands(base, "bun")["run_command"] == "bun run vite --host 0.0.0.0 --port 1"
    assert adapt_commands({"install_command": "npm install", "run_command": None}, "pnpm")["run_command"] is None


def test_containerize_with_none_command_produces_no_container_command(tmp_path):
    svc = {"id": "x", "run_command": None, "install_command": "npm install", "port": 8000, "working_dir": ".", "framework": "node"}
    out = containerize_node_service(svc, tmp_path, 14)
    assert out["run_command"] is None and out == svc and "docker" not in json.dumps(out)


def test_containerize_exec_form_survives(tmp_path):
    svc = {"id": "x", "run_command": "npx --no-install vite --host 0.0.0.0 --port 8000", "install_command": "npm install",
           "port": 8000, "working_dir": ".", "framework": "vite"}
    out = containerize_node_service(svc, tmp_path, 14)
    assert "&& npx --no-install vite --host 0.0.0.0 --port 8000\"" in out["run_command"]


def test_apply_node_era_skips_service_without_command(tmp_path, monkeypatch):
    from backend.services import node_pm
    from backend.services.stack_info import StackInfo
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(node_pm, "required_node_major", lambda *a, **k: 8)
    info = StackInfo(framework="node", is_standard=True, install_command="npm install", run_command=None, has_dockerfile=False,
                     detected_files=[], services=[{"id": "x", "run_command": None, "install_command": "npm install", "port": 1,
                                                  "working_dir": "."}], env_vars=[])
    out = StackDetector()._apply_node_era(info, tmp_path)
    assert out.services[0]["run_command"] is None


# ---------------------------------------------------------------- run_command=None ile yardimcilarin cokmemesi
def test_helpers_accept_none_run_command(tmp_path):
    from backend.services.detector_node import _http_server_port, _orchestrator_port_env
    pkg = _pkg(tmp_path, {"scripts": {}})
    info = {"run_command": None, "port": 1}
    assert _orchestrator_port_env(pkg, info) == info
    assert _http_server_port(pkg, info) == info


def test_exec_command_passes_process_runner_command_parsing():
    from backend.services.node_pm import resolve_node_cmd
    toks = "PORT=8000 npx --no-install react-scripts start".split()
    while "=" in toks[0]:
        toks.pop(0)
    assert resolve_node_cmd(toks)[1:] == ["--no-install", "react-scripts", "start"]


# ---------------------------------------------------------------- Fix #78/#87/#121/#126/#137 korunur: aldatmayan sonuc
def test_fix126_next_dev_with_vitest_unchanged(tmp_path):
    info = _inspect(tmp_path, {"dependencies": {"next": "14"}, "devDependencies": {"vite": "5"}, "scripts": {"dev": "next dev"}})
    assert info["framework"] == "nextjs" and info["run_command"] == "npm run dev -- -p 8000"


def test_fix87_backstage_without_script_still_no_command(tmp_path):
    _pkg(tmp_path, {"devDependencies": {"@backstage/cli": "1"}, "scripts": {"lint": "x"}})
    assert StackDetector().analyze(tmp_path, 8000).run_command is None


def test_valid_scripts_never_flag_phantom_commands(tmp_path):
    cases = [
        {"scripts": {"start": "node a.js"}}, {"scripts": {"dev": "x"}}, {"scripts": {"serve": "x"}},
        {"dependencies": {"express": "4"}, "scripts": {"start": "x"}},
        {"devDependencies": {"vite": "5"}, "scripts": {"dev": "vite"}},
        {"dependencies": {"vue": "3"}, "scripts": {"serve": "x"}},
    ]
    for i, data in enumerate(cases):
        info = _inspect(tmp_path / f"c{i}", data)
        _assert_no_phantom(info["run_command"], data["scripts"])
