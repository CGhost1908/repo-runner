"""Fix #195: sunucu baslatmayan derleyici/paketleyici watch 'dev' betikleri web sunucusu sanilmaz; --host/--port eklenmez."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import _is_watch_build_script


def _write(root: Path, data: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(json.dumps(data), encoding="utf-8")
    return root


def _inspect(root: Path) -> dict:
    return StackDetector()._inspect_package_json(root / "package.json", 8301)


@pytest.mark.parametrize("script", [
    "vite build --watch", "tsup --watch", "tsup", "tsdown --watch", "tsdown", "unbuild",
    "tsc --watch", "tsc -w -p tsconfig.json", "rollup -c -w", "rollup -c --watch",
    "esbuild src/index.ts --bundle --watch", "cross-env NODE_ENV=dev tsup --watch",
    "npx tsup --watch --dts", "rimraf dist && tsup --watch", "pnpm exec vite build --watch",
])
def test_watch_build_scripts_detected(script):
    assert _is_watch_build_script(script) is True


@pytest.mark.parametrize("script", [
    "vite", "vite dev", "vite preview", "vite --port 3000", "next dev", "nuxt dev", "node server.js",
    "nodemon src/index.js", "tsc", "tsc --noEmit", "tsup --watch --onSuccess 'node dist/index.js'",
    "tsc --watch & node dist/server.js", "esbuild --serve=8000 --watch", "", "astro dev",
])
def test_server_scripts_not_flagged(script):
    assert _is_watch_build_script(script) is False


@pytest.mark.parametrize("script", ["vite build --watch", "tsup --watch", "tsdown --watch", "tsc --watch"])
def test_watch_dev_script_gets_no_host_port(tmp_path, script):
    root = _write(tmp_path / "lib", {"name": "lib", "exports": {".": "./dist/index.js"},
                                     "scripts": {"dev": script, "build": "tsup"},
                                     "devDependencies": {"vite": "^5", "tsup": "^8"}})
    info = _inspect(root)
    assert not info.get("run_command")
    assert "--host" not in str(info) and "--port" not in str(info)


def test_library_with_watch_dev_is_out_of_scope(tmp_path):
    root = _write(tmp_path / "lib", {"name": "lib", "exports": {".": "./dist/index.js"}, "files": ["dist"],
                                     "scripts": {"dev": "tsup --watch", "build": "tsup"}})
    stack = StackDetector().analyze(root, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_cli_with_watch_dev_is_out_of_scope(tmp_path):
    root = _write(tmp_path / "cli", {"name": "cli", "bin": {"x": "./dist/cli.js"},
                                     "scripts": {"dev": "tsdown --watch", "build": "tsdown"}})
    stack = StackDetector().analyze(root, 8301)
    assert stack.framework == "cli" and stack.run_command is None


def test_real_start_server_still_chosen_when_dev_is_watch(tmp_path):
    root = _write(tmp_path / "api", {"name": "api", "dependencies": {"express": "^4"},
                                     "scripts": {"dev": "tsup --watch", "start": "node dist/index.js"}})
    info = _inspect(root)
    assert info["run_command"] == "PORT=8301 npm start"


# ---------------------------------------------------------------- negatif regresyon: gercek web uygulamalari ayni
def test_vite_dev_unchanged(tmp_path):
    root = _write(tmp_path / "a", {"name": "a", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5"}})
    assert _inspect(root)["run_command"] == "npm run dev -- --host 0.0.0.0 --port 8301"


def test_vite_dev_subcommand_unchanged(tmp_path):
    root = _write(tmp_path / "a", {"name": "a", "scripts": {"dev": "vite dev"}, "devDependencies": {"vite": "^5"}})
    assert _inspect(root)["run_command"] == "npm run dev -- --host 0.0.0.0 --port 8301"


def test_vite_preview_unchanged(tmp_path):
    root = _write(tmp_path / "a", {"name": "a", "scripts": {"start": "vite preview"}, "devDependencies": {"vite": "^5"}})
    assert _inspect(root)["run_command"] == "npm start -- --host 0.0.0.0 --port 8301"


def test_next_dev_unchanged(tmp_path):
    root = _write(tmp_path / "a", {"name": "a", "scripts": {"dev": "next dev"}, "dependencies": {"next": "^14"}})
    assert _inspect(root)["run_command"] == "npm run dev -- -p 8301"


def test_express_start_unchanged(tmp_path):
    root = _write(tmp_path / "a", {"name": "a", "scripts": {"start": "node index.js"}, "dependencies": {"express": "^4"}})
    assert _inspect(root)["run_command"] == "PORT=8301 npm start"
