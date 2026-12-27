"""Fix #260: kok `dev` betigi etkilesimli secici (prompts vb.) ise, seciciyi calistirmak yerine TEK playground/example alt paketi calisir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.detector_node import alt_subpackage_server, root_has_interactive_picker


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


PICKER = "import prompts from 'prompts'\nconst r = await prompts({ type: 'select', name: 'p', message: 'Select a playground' })\n"


def _repo(root: Path, picker_src: str = PICKER, dev: str = "tsx scripts/play.ts") -> None:
    _w(root, "package.json", {"name": "mono", "private": True, "scripts": {"dev": dev}})
    _w(root, "pnpm-workspace.yaml", "packages:\n  - playgrounds/*\n  - packages/*\n")
    _w(root, "scripts/play.ts", picker_src)
    _w(root, "packages/core/package.json", {"name": "core", "exports": {".": "./dist/i.mjs"}, "scripts": {"build": "tsdown"}})


def _stack(root):
    return StackDetector().analyze(root, 8301)


def test_picker_runs_single_playground_and_reports_alt_package(tmp_path):
    _repo(tmp_path)
    _w(tmp_path, "playgrounds/demo/package.json", {"name": "pg", "scripts": {"dev": "vite"}})
    assert root_has_interactive_picker(tmp_path)
    pkg, kind = alt_subpackage_server(tmp_path)
    assert kind == "playground" and pkg.parent.name == "demo"
    svc = _stack(tmp_path).services[0]
    assert svc["working_dir"] == "playgrounds/demo" and "alt paket" in svc["note"] and "#260" in svc["note"]
    assert "scripts/play.ts" not in svc["run_command"]


def test_equal_candidates_use_deterministic_order(tmp_path):
    _repo(tmp_path)
    for n in ("zeta", "alpha", "mid"):
        _w(tmp_path, f"playgrounds/{n}/package.json", {"name": n, "scripts": {"dev": "vite"}})
    first = alt_subpackage_server(tmp_path)[0].parent.name
    assert first == "alpha" and alt_subpackage_server(tmp_path)[0].parent.name == first


def test_playground_beats_example(tmp_path):
    _repo(tmp_path)
    _w(tmp_path, "examples/e/package.json", {"name": "e", "scripts": {"dev": "vite"}})
    assert alt_subpackage_server(tmp_path)[1] == "example"
    _w(tmp_path, "playgrounds/p/package.json", {"name": "p", "scripts": {"dev": "nuxt dev"}})
    assert alt_subpackage_server(tmp_path)[1] == "playground"


def test_non_picker_script_file_keeps_old_behaviour(tmp_path):
    _repo(tmp_path, picker_src="import http from 'node:http'\nhttp.createServer().listen(3000)\n")
    _w(tmp_path, "playgrounds/a/package.json", {"name": "a", "scripts": {"dev": "vite"}})
    _w(tmp_path, "playgrounds/b/package.json", {"name": "b", "scripts": {"dev": "vite"}})
    assert not root_has_interactive_picker(tmp_path)
    assert alt_subpackage_server(tmp_path) is None


def test_ambiguity_stays_none_without_picker(tmp_path):
    _w(tmp_path, "package.json", {"name": "lib", "main": "dist/i.js", "scripts": {"dev": "tsdown --watch"}})
    _w(tmp_path, "examples/a/package.json", {"name": "a", "scripts": {"dev": "vite"}})
    _w(tmp_path, "examples/b/package.json", {"name": "b", "scripts": {"dev": "vite"}})
    assert alt_subpackage_server(tmp_path) is None


def test_real_server_script_beside_picker_is_not_replaced(tmp_path):
    _repo(tmp_path)
    _w(tmp_path, "package.json", {"name": "mono", "scripts": {"dev": "tsx scripts/play.ts", "start": "node server.js"}})
    _w(tmp_path, "playgrounds/demo/package.json", {"name": "pg", "scripts": {"dev": "vite"}})
    assert alt_subpackage_server(tmp_path) is None


def test_script_path_outside_repo_or_missing_file_is_not_a_picker(tmp_path):
    _w(tmp_path, "package.json", {"name": "m", "scripts": {"dev": "tsx ../outside.ts"}})
    assert not root_has_interactive_picker(tmp_path)
    _w(tmp_path, "package.json", {"name": "m", "scripts": {"dev": "tsx scripts/missing.ts"}})
    assert not root_has_interactive_picker(tmp_path)
