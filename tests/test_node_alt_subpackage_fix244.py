"""Fix #244: kok kutuphane/CLI iken kendi web sunucusu olan TEK playground/example/docs alt paketi once calisir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.detector_node import alt_subpackage_server


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


LIB = {"name": "lib", "main": "dist/index.js", "scripts": {"dev": "tsdown --watch", "build": "tsdown"}}


def _stack(root):
    return StackDetector().analyze(root, 8301)


def test_playground_beats_example_beats_docs(tmp_path):
    _w(tmp_path, "package.json", LIB)
    _w(tmp_path, "docs/package.json", {"name": "docs", "scripts": {"dev": "docusaurus start"}})
    _w(tmp_path, "examples/basic/package.json", {"name": "ex", "scripts": {"dev": "vite"}})
    assert alt_subpackage_server(tmp_path)[1] == "example"
    _w(tmp_path, "playground/package.json", {"name": "pg", "scripts": {"dev": "nuxt dev"}})
    pkg, kind = alt_subpackage_server(tmp_path)
    assert kind == "playground" and pkg.parent.name == "playground"
    stack = _stack(tmp_path)
    svc = stack.services[0]
    assert svc["working_dir"] == "playground" and "Fix #244" in svc["note"] and "alt paket" in svc["note"]


def test_docs_only_candidate(tmp_path):
    _w(tmp_path, "package.json", LIB)
    _w(tmp_path, "docs/package.json", {"name": "docs", "scripts": {"dev": "astro dev"}, "dependencies": {"astro": "^5"}})
    assert alt_subpackage_server(tmp_path)[1] == "docs"
    assert _stack(tmp_path).services[0]["working_dir"] == "docs"


def test_nuxi_playground_script_in_package(tmp_path):
    # una-ui: packages/nuxt dev = `nuxi dev playground`; docs = `nuxt dev`
    _w(tmp_path, "package.json", {"name": "mono", "private": True, "scripts": {
        "dev": "nr stub && nr -r dev", "start": "echo 'No start script defined'"}})
    _w(tmp_path, "pnpm-workspace.yaml", "packages:\n  - docs\n  - packages/**\n")
    _w(tmp_path, "docs/package.json", {"name": "docs", "scripts": {"dev": "nuxt dev"}})
    _w(tmp_path, "packages/nuxt/package.json", {"name": "n", "exports": {".": "./dist/m.mjs"},
                                                "scripts": {"dev": "nuxi dev playground"}})
    pkg, kind = alt_subpackage_server(tmp_path)
    assert kind == "playground" and pkg.parent.name == "nuxt"
    assert _stack(tmp_path).services[0]["working_dir"] == "packages/nuxt"


def test_two_candidates_of_same_kind_are_ambiguous(tmp_path):
    _w(tmp_path, "package.json", LIB)
    _w(tmp_path, "examples/a/package.json", {"name": "a", "scripts": {"dev": "vite"}})
    _w(tmp_path, "examples/b/package.json", {"name": "b", "scripts": {"dev": "next dev"}})
    assert alt_subpackage_server(tmp_path) is None
    assert _stack(tmp_path).framework == "library"


def test_library_without_server_subpackage_stays_library(tmp_path):
    _w(tmp_path, "package.json", LIB)
    _w(tmp_path, "docs/package.json", {"name": "docs", "scripts": {"build": "vitepress build"}})
    _w(tmp_path, "examples/x/package.json", {"name": "x", "scripts": {"dev": "node watch.js"}})
    stack = _stack(tmp_path)
    assert stack.framework == "library" and not stack.services


def test_real_web_app_root_is_not_replaced_by_docs(tmp_path):
    _w(tmp_path, "package.json", {"name": "app", "main": "dist/index.js", "scripts": {"dev": "vite"},
                                  "devDependencies": {"vite": "^5"}})
    _w(tmp_path, "docs/package.json", {"name": "docs", "scripts": {"dev": "docusaurus start"}})
    assert alt_subpackage_server(tmp_path) is None
    assert _stack(tmp_path).services[0]["working_dir"] == "."


def test_example_without_known_server_tool_is_ignored(tmp_path):
    _w(tmp_path, "package.json", LIB)
    _w(tmp_path, "examples/e/package.json", {"name": "e", "scripts": {"start": "node server.js"}})
    assert alt_subpackage_server(tmp_path) is None
