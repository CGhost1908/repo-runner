"""Fix #783: Node'suz imajda deponun istedigi Node ve paket yoneticisi (AsterCommunity/AsterYggdrasil 658a627). Docker calismaz."""
import json
import shutil
import subprocess

import pytest

from backend.services import (build_volumes, command_risk, container_node, polyglot, rust_wasm_ui, windows_container as wc)

SH = shutil.which("sh") or shutil.which("sh", path="C:/Program Files/Git/bin")
# frontend-panel/package.json: `react` hem dogrudan bagimlilik (^19.3.1) hem override (^19.2.7); npm'in her surumu EOVERRIDE der
ASTER = {"scripts": {"build": "bun run typecheck && vite build"}, "dependencies": {"react": "^19.3.1"},
         "overrides": {"react": "^19.2.7"}}


def _pkg(root, rel="", data=None, **files):
    folder = root / rel
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps(data or {"scripts": {"build": "vite build"}}), encoding="utf-8")
    for name, text in files.items():
        (folder / name.replace("__", ".").replace("_", "-")).write_text(text, encoding="utf-8")
    return folder


def _rust(root):
    (root / "src").mkdir()
    (root / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n', encoding="utf-8")
    (root / "src/main.rs").write_text('#[derive(RustEmbed)]\n#[folder = "frontend-panel/dist"]\nstruct A;\nfn main() {}\n', encoding="utf-8")


def test_bun_repo_is_built_with_bun_on_current_node(tmp_path, monkeypatch):
    _rust(tmp_path)
    _pkg(tmp_path, "frontend-panel", ASTER, bun__lock="{}")
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "docker" if name == "docker" else None)
    cmd = polyglot.analyze_polyglot(tmp_path, 8301, [], []).run_command
    assert "cd frontend-panel && npm install -g bun && bun install && bun run build" in cmd
    assert "npm install &&" not in cmd and cmd.index("&& n 24 &&") < cmd.index("bun install") < cmd.index("cargo run")
    assert "/app/frontend-panel/node_modules" in cmd and not command_risk.gate([cmd], False)


@pytest.mark.parametrize("data, files, major", [
    ({"engines": {"node": "22.x"}}, {}, 22), ({"engines": {"node": ">=22"}}, {}, 24), ({}, {"__nvmrc": "v20.11.0\n"}, 20), ({}, {}, 24),
    ({"engines": {"node": "^18.18.0 || ^20.9.0 || >=21.1.0"}}, {}, 24), ({"engines": {"node": "18.x || 20.x"}}, {}, 20),
    ({"engines": {"node": "belirsiz"}}, {}, 24),
], ids=["engines", "alt-sinir", "nvmrc", "bildirim-yok", "aralik-lts", "aralik-eski", "okunmaz"])
def test_major_comes_from_the_repo_else_current_lts(tmp_path, data, files, major):
    assert container_node.major_for(_pkg(tmp_path, "web", data or {"name": "x"}, **files)) == major


@pytest.mark.parametrize("manager, files, expected", [
    ("", {"pnpm_lock__yaml": ""}, "pnpm install && pnpm run build"),
    ("", {"yarn__lock": ""}, "npm install -g yarn && yarn install && yarn run build"),
    ("yarn@4.5.0", {}, "corepack enable && (timeout 120 yarn --version || timeout 120 yarn --version || true) > /dev/null 2>&1 && "
     "yarn install && yarn run build"),
    ("bun@1.2.3", {}, "npm install -g bun@1.2.3 && bun install && bun run build"),
    ("", {"package_lock__json": "{}"}, "npm ci && npm run build"),
    ("", {}, "npm install && npm run build"),
])
def test_repo_package_manager_is_kept(tmp_path, manager, files, expected):
    folder = _pkg(tmp_path, "web", {"packageManager": manager, "scripts": {"build": "x"}}, **files)
    assert container_node.build_steps(folder, 24).endswith(expected)


def test_every_node_less_image_uses_the_same_step(tmp_path):
    step = container_node.prelude(24)
    assert step == polyglot.JAVA_NODE_PRELUDE
    assert '"' not in step and "$" not in step
    svc = {"id": "b", "port": 8301, "framework": "django", "working_dir": ".", "install_command": "pip install .",
           "run_command": "python src/manage.py runserver 0.0.0.0:8301"}
    _pkg(tmp_path, "src/frontend", {"engines": {"node": "22.x"}})  # pretalx: kurulum betigi alt klasorde `npm ci` calistirir
    cmd = wc.container_service(svc, tmp_path, wc.Signature("python_build_tool", "#229", "npm"))["run_command"]
    assert cmd.index("&& n 22 &&") < cmd.index("pip install .")


def test_volume_detection_still_sees_the_node_step():
    assert build_volumes._NODE_INSTALL.search(container_node.prelude(24))


@pytest.mark.skipif(SH is None, reason="sh yok")
@pytest.mark.parametrize("curl, n_code, expected", [
    (True, 0, ["CURL", "N 24"]), (False, 0, ["APT update", "APT curl", "CURL", "N 24"]),
    (True, 1, ["CURL", "N 24", "APT update", "APT node"]),
], ids=["curl-var", "curl-yok", "n-duserse-apt"])
def test_real_shell_order_and_fallback(tmp_path, curl, n_code, expected):
    fakes = (f"command() {{ {'true' if curl else 'false'}; }}; curl() {{ echo CURL; }}; chmod() {{ :; }}; "
             f"n() {{ echo N $1; return {n_code}; }}; "
             "apt-get() { case $* in *nodejs*) echo APT node;; *curl*) echo APT curl;; *) echo APT $1;; esac; }; ")
    script = fakes.replace("apt-get()", "aptget()") + container_node.prelude(24).replace("apt-get", "aptget") + "; echo SON"
    out = subprocess.run([SH, "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert out.stdout.split("\n")[:-1] == [*expected, "SON"], out


def test_wasm_script_with_bun_gets_node_and_other_tools(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "Cargo.lock").write_text('name = "wasm-bindgen"\nversion = "0.2.100"\n', encoding="utf-8")
    (tmp_path / "scripts/build-web.sh").write_text(
        "cargo build --target wasm32-unknown-unknown\nwasm-bindgen x --out-dir crates/web/dist\nwasm-opt x\nbun install\n", encoding="utf-8")
    pre = rust_wasm_ui.prelude(tmp_path, ["crates/web/dist"])[0]
    assert "binaryen" in pre and container_node.prelude(24) in pre and pre.index("&& n 24 &&") < pre.index("npm install -g bun")
