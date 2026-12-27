"""Fix #326: a workspace dependency that vite resolves from source (custom export condition listed in the running
package's vite `resolve.conditions`, mapped to an existing source file) needs no pre-build (KaotoIO/kaoto: two
needless builds, ~110 s, before `vite`). Offline, tmp_path only."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _setup(root: Path, vite_cfg: str, with_src: bool = True) -> str:
    _w(root / "package.json", {"name": "root", "workspaces": ["packages/*"]})
    (root / "yarn.lock").write_text("", encoding="utf-8")
    _w(root / "packages/lib/package.json", {
        "name": "@x/lib", "scripts": {"build": "tsc"},
        "exports": {".": {"@x/source": "./src/index.ts", "types": "./dist/index.d.ts", "default": "./dist/index.js"}}})
    if with_src:
        _w(root / "packages/lib/src/index.ts", "export {}")
    _w(root / "packages/web/package.json", {"name": "@x/web", "scripts": {"start": "vite"},
                                           "dependencies": {"@x/lib": "workspace:*"}, "devDependencies": {"vite": "5"}})
    _w(root / "packages/web/vite.config.mjs", vite_cfg)
    return StackDetector()._inspect_package_json(root / "packages/web/package.json", 3000)["run_command"]


def test_source_condition_in_vite_config_skips_build(tmp_path):
    cmd = _setup(tmp_path, "export default { resolve: { conditions: ['@x/source', ...defaultClientConditions] } }")
    assert "build" not in cmd


def test_without_condition_in_vite_config_still_builds(tmp_path):
    cmd = _setup(tmp_path, "export default { resolve: {} }")
    assert "@x/lib run build" in cmd


def test_condition_but_source_file_missing_still_builds(tmp_path):
    cmd = _setup(tmp_path, "export default { resolve: { conditions: ['@x/source'] } }", with_src=False)
    assert "@x/lib run build" in cmd
