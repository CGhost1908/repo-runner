import json
import re
from pathlib import Path

from backend.services.detector import StackDetector


def _w(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_mv2_extension_root_manifest(tmp_path):
    _w(tmp_path, "manifest.json", json.dumps({
        "name": "Sample MV2",
        "version": "1.0.0",
        "manifest_version": 2,
        "browser_action": {"default_popup": "popup.html"},
        "permissions": ["tabs"],
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "browser_extension"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("manifest.json" in d and "manifest_version=2" in d for d in info.detected_files)


def test_mv3_extension_root_manifest(tmp_path):
    _w(tmp_path, "manifest.json", json.dumps({
        "name": "Sample MV3",
        "version": "1.0.0",
        "manifest_version": 3,
        "action": {"default_popup": "popup.html"},
        "host_permissions": ["https://*/*"],
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "browser_extension"
    assert info.run_command is None
    assert info.services == []
    assert any("manifest_version=3" in d for d in info.detected_files)


def test_extension_manifest_in_app_subfolder(tmp_path):
    _w(tmp_path, "app/manifest.json", json.dumps({
        "name": "Subfolder Ext",
        "version": "1.0.0",
        "manifest_version": 2,
        "background": {"scripts": ["bg.js"]},
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "browser_extension"
    assert any("app/manifest.json" in d for d in info.detected_files)


def test_pwa_manifest_is_not_browser_extension(tmp_path):
    _w(tmp_path, "index.html", "<html><body>PWA</body></html>")
    _w(tmp_path, "manifest.json", json.dumps({
        "name": "My PWA",
        "short_name": "PWA",
        "start_url": "/",
        "display": "standalone",
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "browser_extension"
    assert info.framework == "static_html"


def test_broken_json_manifest_safely_ignored(tmp_path):
    _w(tmp_path, "index.html", "<html><body>Hi</body></html>")
    _w(tmp_path, "manifest.json", "{broken json")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "browser_extension"
    assert info.framework == "static_html"


def test_extension_with_express_server_not_browser_extension(tmp_path):
    _w(tmp_path, "extension/manifest.json", json.dumps({
        "name": "Companion Ext",
        "version": "1.0.0",
        "manifest_version": 3,
        "permissions": ["storage"],
    }))
    _w(tmp_path, "package.json", json.dumps({
        "name": "ext-with-backend",
        "scripts": {"start": "node server.js"},
        "dependencies": {"express": "^4.18.2"},
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "browser_extension"
    assert info.framework == "node"


def test_extension_with_python_server_not_browser_extension(tmp_path):
    _w(tmp_path, "manifest.json", json.dumps({
        "name": "Companion Ext",
        "version": "1.0.0",
        "manifest_version": 3,
        "action": {"default_popup": "popup.html"},
    }))
    _w(tmp_path, "main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    _w(tmp_path, "requirements.txt", "fastapi\nuvicorn\n")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "browser_extension"
    assert info.framework == "fastapi"


def test_tidytab_like_gulp_vue_with_app_manifest(tmp_path):
    _w(tmp_path, "app/manifest.json", json.dumps({
        "name": "__MSG_appName__",
        "version": "3.0.0",
        "manifest_version": 2,
        "background": {"scripts": ["scripts/background.js"]},
        "content_scripts": [{"js": ["scripts/content.js"], "matches": ["http://*/*"]}],
        "browser_action": {"default_popup": "pages/popup.html"},
        "permissions": ["bookmarks", "tabs"],
    }))
    _w(tmp_path, "package.json", json.dumps({
        "name": "TidyTab",
        "private": True,
        "scripts": {"start": "npm run dev:chrome", "dev": "npm run dev:chrome", "dev:chrome": "gulp --watch"},
        "devDependencies": {"gulp": "3.x.x", "vue": "^2.5.8"},
    }))
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "browser_extension"
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("app/manifest.json" in d for d in info.detected_files)


def test_frontend_out_of_scope_sync():
    runner_dir = Path(__file__).resolve().parents[1] / "frontend" / "src" / "pages" / "runner"
    shared_text = (runner_dir / "shared.js").read_text(encoding="utf-8")
    m = re.search(r"export const OUT_OF_SCOPE\s*=\s*\{(.*?)\};", shared_text, re.S)
    assert m, "OUT_OF_SCOPE object not found in shared.js"
    body = m.group(1)
    for key in ("gae_platform", "library", "cli", "browser_extension"):
        assert re.search(rf"\b{key}\s*:", body), f"{key} missing from OUT_OF_SCOPE"
    assert not re.search(r"\bdesktop\s*:", body), "desktop is now supported via desktop mode, not OUT_OF_SCOPE"
    assert "export function isDesktopFramework" in shared_text
    step_text = (runner_dir / "RunnerBlueprintStep.jsx").read_text(encoding="utf-8")
    assert re.search(r'export\s*\{\s*OUT_OF_SCOPE\s*\}\s*from\s*["\']\./shared\.js["\']', step_text)
