"""Fix #790: arka uc koktan farkli yiginla kosarken kokteki package.json arayuzu de acilir (Koimsurai/sora-to-ki 658a627). Docker calismaz."""
import json
import shutil
import subprocess

import pytest

from backend.services import companion_root, node_pm
from backend.services.detector import StackDetector
from tests.test_companion_frontend_fix555 import _healthy, _pipeline, _repo, server  # noqa: F401

# Gercek depo (kisaltildi): TanStack Start, `vp` = vite-plus, arka uc adresi vite.config.start.ts icinde
SORA = {"name": "personal-website", "packageManager": "pnpm@12.1.0", "engines": {"node": ">=26"},
        "scripts": {"dev": "BACKEND_URL=http://127.0.0.1:3009 vp dev --config vite.config.start.ts --port 13998 --host",
                    "start": "node .output/server/index.mjs"},
        "dependencies": {"@tanstack/react-start": "1.169.3"}, "devDependencies": {"vite": "catalog:", "vite-plus": "catalog:"}}
SORA_FILES = {"package.json": SORA, "pnpm-lock.yaml": "", "pnpm-workspace.yaml": "packages:\n  - 'packages/*'\n",
              "vite.config.start.ts": "const target = process.env.BACKEND_URL ?? 'http://127.0.0.1:3009';\n",
              "Cargo.toml": '[workspace]\nmembers = ["backend"]\n',
              "backend/Cargo.toml": '[package]\nname = "web-backend"\n[dependencies]\naxum = "0.8"\n', "backend/src/main.rs": "fn main() {}\n"}
VITE = {"scripts": {"dev": "vite"}, "devDependencies": {"vite": "7"}}


@pytest.fixture(autouse=True)
def _node(monkeypatch):
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda _tag: True)


def _plan(root):
    detector = StackDetector()
    return companion_root.plan(root, 8301, detector.analyze, detector.analyze_root_package)


def test_root_ui_of_a_rust_backend_is_planned(tmp_path):
    ui = _plan(_repo(tmp_path, SORA_FILES))
    assert (ui.rel, ui.port, ui.backend_port) == (".", 13998, 3009)
    assert ui.install is None and ui.run.startswith("docker run") and "node:26" in ui.run and "dev" in ui.run


def test_container_ui_reaches_the_backend_on_its_expected_port(tmp_path):
    ui = _plan(_repo(tmp_path, SORA_FILES))
    script = ui.run.split('sh -c "', 1)[1]
    assert "connect(8301,/host.docker.internal/.source)" in script and ".listen(3009)" in script
    assert script.count('"') == 1 and "$" not in script and script.index("listen(3009)") < script.index("pnpm install")


@pytest.mark.skipif(not shutil.which("node"), reason="node yok")
def test_forwarder_is_valid_javascript():
    code = companion_root._FORWARD % (8301, 3009)
    done = subprocess.run(["node", "--check", "-"], input=code, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("package, extra, opened", [
    (VITE, {"index.html": "<html>"}, True),
    (VITE, {}, False),                                                                              # laravel/django varlik derleyicisi
    ({**VITE, "scripts": {"dev": "turbo run dev"}}, {"index.html": "<html>"}, False),
    ({**VITE, "scripts": {"dev": "concurrently \"vite\" \"cargo run\""}}, {"index.html": "<html>"}, False),
    ({**VITE, "scripts": {"build": "vite build"}}, {"index.html": "<html>"}, False),
    ({**VITE, "devDependencies": {"vite": "7", "@tauri-apps/cli": "2"}}, {"index.html": "<html>"}, False),
    ({"scripts": {"dev": "cross-env A=1 next dev"}, "dependencies": {"next": "16"}}, {}, True),
    ({"scripts": {"lint": "eslint ."}, "devDependencies": {"eslint": "9"}}, {}, False),
], ids=["vite-sayfali", "vite-sayfasiz", "calisma-alani", "coklu", "betiksiz", "masaustu", "next", "arac"])
def test_only_a_real_web_ui_at_the_root_counts(tmp_path, package, extra, opened):
    files = {"package.json": package, "backend/Cargo.toml": SORA_FILES["backend/Cargo.toml"], **extra}
    assert companion_root.is_ui(_repo(tmp_path, files)) is opened


@pytest.mark.parametrize("engines, lock, major", [
    (">=26", "pnpm-lock.yaml", 26), (">=22", "pnpm-lock.yaml", None), ("^20 || >=25", "pnpm-lock.yaml", 25),
    ("<20", "pnpm-lock.yaml", None), (">=26", "package-lock.json", None), ("lts/*", "pnpm-lock.yaml", None),
])
def test_pnpm_lower_bound_above_the_local_node_uses_a_container(tmp_path, engines, lock, major):
    _repo(tmp_path, {"package.json": {"engines": {"node": engines}}, lock: ""})
    assert node_pm.newer_node_major(tmp_path, 24) == major


def test_running_node_app_of_the_root_is_not_opened_twice(tmp_path):
    root = _repo(tmp_path, {"package.json": {"scripts": {"dev": "next dev"}, "dependencies": {"next": "16"}}})
    assert _plan(root) is None


def test_pipeline_opens_the_root_ui_next_to_the_backend(tmp_path, monkeypatch, server):  # noqa: F811
    _repo(tmp_path, {"main.py": "print(1)\n", "requirements.txt": "flask\n", "package.json": VITE, "index.html": "<html>"})
    run, started, stopped = _pipeline(tmp_path, monkeypatch, server, _healthy)
    assert [key for key, *_ in started] == ["t555", "t555:frontend"], run["logs"]
    assert run["is_healthy"] and run["open_port"] == 5173 and run["services"][-1]["working_dir"] == "." and stopped == []


def test_ui_in_its_own_folder_still_wins(tmp_path, monkeypatch, server):  # noqa: F811
    _repo(tmp_path, {"main.py": "print(1)\n", "package.json": VITE, "index.html": "<html>", "web/package.json": VITE})
    _, started, _ = _pipeline(tmp_path, monkeypatch, server, _healthy)
    assert started[1][2] == "web"
