"""Fix #303: alt klasordeki manifest.json, web uygulama catisi + dev betigi olan koku eklenti yapmaz."""
import json
from pathlib import Path

from backend.services.detector import StackDetector

_MANIFEST = {
    "name": "x", "version": "1.0.0", "manifest_version": 3,
    "permissions": ["tabs"], "background": {"service_worker": "bg.js"},
}


def _w(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _pkg(root: Path, deps: dict, scripts: dict) -> None:
    _w(root, "package.json", json.dumps({"name": "app", "devDependencies": deps, "scripts": scripts}))


def test_sveltekit_root_with_sub_manifest_is_not_extension(tmp_path):
    _pkg(tmp_path, {"@sveltejs/kit": "^2", "vite": "^5"}, {"dev": "vite dev"})
    _w(tmp_path, "static/manifest.json", json.dumps(_MANIFEST))
    _w(tmp_path, "public/manifest.json", json.dumps(_MANIFEST))
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "browser_extension"


def test_web_framework_without_dev_script_stays_extension(tmp_path):
    _pkg(tmp_path, {"vite": "^5"}, {"build": "vite build"})
    _w(tmp_path, "src/manifest.json", json.dumps(_MANIFEST))
    assert StackDetector().analyze(tmp_path).framework == "browser_extension"


def test_vite_extension_tooling_stays_extension(tmp_path):
    _pkg(tmp_path, {"vite": "^5", "@crxjs/vite-plugin": "^2"}, {"dev": "vite"})
    _w(tmp_path, "src/manifest.json", json.dumps(_MANIFEST))
    assert StackDetector().analyze(tmp_path).framework == "browser_extension"


def test_root_manifest_unchanged_even_with_web_framework(tmp_path):
    _pkg(tmp_path, {"vite": "^5"}, {"dev": "vite"})
    _w(tmp_path, "manifest.json", json.dumps(_MANIFEST))
    assert StackDetector().analyze(tmp_path).framework == "browser_extension"


def test_pure_extension_sub_manifest_unchanged(tmp_path):
    _w(tmp_path, "extension/manifest.json", json.dumps(_MANIFEST))
    assert StackDetector().analyze(tmp_path).framework == "browser_extension"
