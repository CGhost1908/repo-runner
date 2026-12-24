"""Fix #344: `module: src/...` kaynak alani, `exports` hedefleri derlenmemis (diskte olmayan) dosyalari gosterirken
kardes workspace paketinin derleme ihtiyacini gizlemez (vite/node `exports` varsa onu cozer)."""
import json
from pathlib import Path

from backend.services.detector_node import _ws_needs_build


def _pkg(tmp_path: Path, data: dict, files=()) -> Path:
    d = tmp_path / "pkg"
    d.mkdir()
    (d / "package.json").write_text(json.dumps(data), encoding="utf-8")
    for f in files:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        (d / f).write_text("x", encoding="utf-8")
    return d / "package.json"


_EXPORTS_DIST = {".": {"types": "./dist/index.d.ts", "default": "./dist/index.js"}}


def test_source_module_does_not_hide_missing_exports_dist(tmp_path):
    p = _pkg(tmp_path, {"main": "dist/index.js", "module": "src/index.ts", "types": "dist/index.d.ts",
                        "exports": _EXPORTS_DIST, "scripts": {"build": "tsc -p tsconfig.json"}}, files=["src/index.ts"])
    assert _ws_needs_build(p) is True


def test_built_exports_with_source_module_keep_no_build(tmp_path):
    p = _pkg(tmp_path, {"main": "dist/old.js", "module": "src/index.ts", "exports": _EXPORTS_DIST,
                        "scripts": {"build": "tsc"}}, files=["dist/index.js", "src/index.ts"])
    assert _ws_needs_build(p) is False  # exports cozulur, eski `main` onemsiz


def test_module_source_without_exports_keeps_no_build(tmp_path):
    p = _pkg(tmp_path, {"main": "dist/index.js", "module": "src/index.ts", "scripts": {"build": "tsc"}},
             files=["src/index.ts"])
    assert _ws_needs_build(p) is False  # svelte-virtual-list/workspace kaynak paketi bicimi


def test_source_exports_keep_no_build(tmp_path):
    p = _pkg(tmp_path, {"main": "dist/index.js", "exports": {".": "./src/index.ts"}, "scripts": {"build": "tsc"}},
             files=["src/index.ts"])
    assert _ws_needs_build(p) is False


def test_missing_exports_dist_without_build_script_is_false(tmp_path):
    p = _pkg(tmp_path, {"module": "src/index.ts", "exports": _EXPORTS_DIST}, files=["src/index.ts"])
    assert _ws_needs_build(p) is False


def test_plain_missing_dist_still_builds(tmp_path):
    p = _pkg(tmp_path, {"main": "dist/index.js", "scripts": {"build": "tsc"}})
    assert _ws_needs_build(p) is True


def test_unsafe_exports_path_is_unknown(tmp_path):
    p = _pkg(tmp_path, {"module": "src/index.ts", "exports": {".": "../x/index.js"}, "scripts": {"build": "tsc"}})
    assert _ws_needs_build(p) is None
