"""Fix #261 (#214/#253 genislemesi): ornek, derlenmemis KARDES workspace paketini iceri aktariyorsa kardesin betigi (prepack > build > package) once calisir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.node_selfimport import sibling_prepare_script, with_sibling_import_prepare


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _repo(root: Path, sib_scripts: dict, built: bool = False, imports: bool = True) -> None:
    _w(root, "package.json", {"name": "mono", "private": True, "scripts": {"dev": "vp run -r --parallel dev"}})
    _w(root, "pnpm-workspace.yaml", "packages:\n  - example\n  - packages/*\n")
    _w(root, "packages/sib/package.json", {"name": "sib-lib", "exports": {".": {"types": "./dist/index.d.ts", "svelte": "./dist/index.js"}},
                                           "scripts": sib_scripts})
    _w(root, "example/package.json", {"name": "example", "scripts": {"dev": "vite dev"}, "devDependencies": {"sib-lib": "workspace:*"}})
    _w(root, "example/src/routes/+layout.ts", "import { Tags } from 'sib-lib'\n" if imports else "export const x = 1\n")
    if built:
        _w(root, "packages/sib/dist/index.js", "export {}")


def _run(root):
    return StackDetector()._inspect_package_json(root / "package.json", 3000)


SVELTE = {"dev": "vp dev", "build": "vp build", "package": "svelte-kit sync && svelte-package && publint"}


def test_package_script_with_svelte_package_beats_app_build(tmp_path):
    _repo(tmp_path, SVELTE)
    info = _run(tmp_path)
    run = info["run_command"]
    assert "run package" in run and "run build" not in run and "sib-lib" in run
    assert run.count("&&") >= 1 and "Fix #261" in info["note"]


def test_priority_prepack_then_build_then_package():
    assert sibling_prepare_script({"prepack": "x", "build": "y", "package": "svelte-package"}) == "prepack"
    assert sibling_prepare_script({"build": "tsc", "package": "svelte-package"}) == "build"
    assert sibling_prepare_script({"build": "vp build", "package": "svelte-package"}) == "package"
    assert sibling_prepare_script({"package": "svelte-package"}) == "package"
    assert sibling_prepare_script({"package": "zip -r a.zip ."}) is None


def test_package_script_not_calling_svelte_package_does_not_run(tmp_path):
    _repo(tmp_path, {"dev": "vp dev", "package": "npm pack"})
    assert "Fix #261" not in _run(tmp_path).get("note", "")
    assert with_sibling_import_prepare(tmp_path / "package.json", "pnpm", "pnpm run dev") == "pnpm run dev"


def test_built_sibling_is_left_alone(tmp_path):
    _repo(tmp_path, SVELTE, built=True)
    assert "Fix #261" not in _run(tmp_path).get("note", "")
    assert with_sibling_import_prepare(tmp_path / "package.json", "pnpm", "pnpm run dev") == "pnpm run dev"


def test_not_imported_by_example_is_left_alone(tmp_path):
    _repo(tmp_path, SVELTE, imports=False)
    assert with_sibling_import_prepare(tmp_path / "package.json", "pnpm", "pnpm run dev") == "pnpm run dev"


def test_install_hook_already_builds_sibling(tmp_path):
    _repo(tmp_path, {**SVELTE, "prepare": "svelte-kit sync && npm run package"})
    assert with_sibling_import_prepare(tmp_path / "package.json", "pnpm", "pnpm run dev") == "pnpm run dev"


def test_running_example_directly_builds_sibling_with_pm_filter(tmp_path):
    _repo(tmp_path, SVELTE)
    out = with_sibling_import_prepare(tmp_path / "example" / "package.json", "pnpm", "pnpm run dev")
    assert out == "(pnpm --filter sib-lib run package || echo WARNING: package failed for sib-lib) && pnpm run dev"
    out_npm = with_sibling_import_prepare(tmp_path / "example" / "package.json", "npm", "npm run dev")
    assert out_npm.startswith("(npm run package -w sib-lib ||")


def test_non_example_member_importing_sibling_is_ignored(tmp_path):
    _repo(tmp_path, SVELTE)
    _w(tmp_path, "packages/app/package.json", {"name": "app", "scripts": {"dev": "vite"}, "dependencies": {"sib-lib": "workspace:*"}})
    _w(tmp_path, "packages/app/src/a.ts", "import 'sib-lib'")
    assert with_sibling_import_prepare(tmp_path / "packages/app/package.json", "pnpm", "pnpm run dev") == "pnpm run dev"


def test_no_workspace_means_unchanged(tmp_path):
    _w(tmp_path, "package.json", {"name": "solo", "scripts": {"dev": "vite", "prepack": "tsc"}})
    _w(tmp_path, "example/a.ts", "import 'other'")
    assert with_sibling_import_prepare(tmp_path / "package.json", "pnpm", "pnpm run dev") == "pnpm run dev"
