"""Fix #160: derlenmemis yerel workspace bagimliliklari, uygulama baslatilmadan once bagimlilik sirasiyla derlenir."""
import json
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _lib(root: Path, name: str, deps=None, build=True, **extra) -> None:
    d = {"name": name, "main": "dist/index.js", "dependencies": deps or {}}
    if build:
        d["scripts"] = {"build": "tsup"}
    d.update(extra)
    _w(root / "packages" / name.split("/")[-1] / "package.json", d)


def _app(root: Path, deps: dict, scripts=None, pm="pnpm") -> str:
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n  - 'apps/*'\n")
    if pm == "yarn":
        (root / "yarn.lock").write_text("", encoding="utf-8")
    elif pm == "npm":
        (root / "package-lock.json").write_text("{}", encoding="utf-8")
        (root / "pnpm-workspace.yaml").unlink()
        _w(root / "package.json", {"name": "root", "workspaces": ["packages/*", "apps/*"]})
    else:
        (root / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    pkg = root / "apps" / "web" / "package.json"
    _w(pkg, {"name": "web", "scripts": scripts or {"dev": "vite"}, "dependencies": deps, "devDependencies": {"vite": "5"}})
    return StackDetector()._inspect_package_json(pkg, 3000)["run_command"]


def test_single_missing_dependency(tmp_path):
    _lib(tmp_path, "@a/themes")
    cmd = _app(tmp_path, {"@a/themes": "workspace:*"})
    assert cmd.startswith("pnpm --filter @a/themes run build && ")
    assert cmd.count("build") == 1 and "pnpm run dev" in cmd


def test_transitive_order_deps_first(tmp_path):
    _lib(tmp_path, "core")
    _lib(tmp_path, "mid", {"core": "workspace:*"})
    cmd = _app(tmp_path, {"mid": "workspace:^"})
    assert cmd.index("--filter core ") < cmd.index("--filter mid ")


def test_cycle_terminates(tmp_path):
    _lib(tmp_path, "a", {"b": "1.0.0"})
    _lib(tmp_path, "b", {"a": "1.0.0"})
    cmd = _app(tmp_path, {"a": "1.0.0"})
    assert cmd.count("--filter a ") == 1 and cmd.count("--filter b ") == 1


def test_existing_entry_not_built(tmp_path):
    _lib(tmp_path, "core")
    (tmp_path / "packages/core/dist").mkdir()
    (tmp_path / "packages/core/dist/index.js").write_text("", encoding="utf-8")
    assert "build" not in _app(tmp_path, {"core": "workspace:*"})


def test_source_entry_not_built(tmp_path):
    _lib(tmp_path, "core", main="src/index.ts")
    assert "build" not in _app(tmp_path, {"core": "workspace:*"})


def test_no_build_script_not_built(tmp_path):
    _lib(tmp_path, "core", build=False)
    assert "build" not in _app(tmp_path, {"core": "workspace:*"})


def test_exports_forms(tmp_path):
    _lib(tmp_path, "str", main=None, exports="./dist/a.js")
    _lib(tmp_path, "sub", main=None, exports={"./presets": {"import": "./dist/presets.js", "types": "./dist/p.d.ts"}})
    _lib(tmp_path, "cond", main=None, exports={".": {"require": "./dist/c.cjs"}})
    _lib(tmp_path, "src", main=None, exports={".": {"import": "./src/index.ts"}})
    cmd = _app(tmp_path, {"str": "1", "sub": "1", "cond": "1", "src": "1"})
    for n in ("str", "sub", "cond"):
        assert f"--filter {n} run build" in cmd
    assert "--filter src " not in cmd


def test_version_link_and_external_ignored(tmp_path):
    _lib(tmp_path, "core")
    cmd = _app(tmp_path, {"core": "^1.2.0", "react": "18"})
    assert "--filter core run build" in cmd and "react" not in cmd


def test_root_script_resolves_target(tmp_path):
    _lib(tmp_path, "core")
    _app(tmp_path, {"core": "workspace:*"})
    _w(tmp_path / "package.json", {"name": "root", "scripts": {"dev": "pnpm --filter web dev"}})
    cmd = StackDetector()._inspect_package_json(tmp_path / "package.json", 3000)["run_command"]
    assert "--filter core run build" in cmd


def test_root_script_unresolved_unchanged(tmp_path):
    _lib(tmp_path, "core")
    _app(tmp_path, {"core": "workspace:*"})
    _w(tmp_path / "package.json", {"name": "root", "scripts": {"dev": "pnpm --filter ghost dev"}})
    assert "build" not in StackDetector()._inspect_package_json(tmp_path / "package.json", 3000)["run_command"]


def test_unsafe_name_unchanged(tmp_path):
    _lib(tmp_path, "evil;rm", main="dist/x.js")
    _w(tmp_path / "packages/evil/package.json", {"name": "x;rm -rf ~", "main": "dist/x.js", "scripts": {"build": "x"}})
    assert "build" not in _app(tmp_path, {"x;rm -rf ~": "1"})


def test_broken_package_json_unchanged(tmp_path):
    _w(tmp_path / "packages/bad/package.json", "{not json")
    assert "build" not in _app(tmp_path, {"bad": "1"})


def test_combined_with_fix159_order(tmp_path):
    _lib(tmp_path, "core")
    cmd = _app(tmp_path, {"core": "workspace:*"}, scripts={"build": "tsc", "start": "node dist/server.js"})
    parts = cmd.split(" && ")
    assert parts[0] == "pnpm --filter core run build" and parts[1] == "pnpm run build" and cmd.count("pnpm run build") == 1
    assert parts[2] == "pnpm start"


def test_npm_and_yarn_forms(tmp_path):
    _lib(tmp_path, "core")
    assert "npm run build -w core && " in _app(tmp_path, {"core": "1"}, pm="npm")
    import shutil
    shutil.rmtree(tmp_path / "apps")
    assert "yarn workspace core run build && " in _app(tmp_path, {"core": "1"}, pm="yarn")


def test_no_workspace_unchanged(tmp_path):
    _w(tmp_path / "package.json", {"name": "p", "scripts": {"dev": "vite"}, "dependencies": {"core": "1"}})
    assert StackDetector()._inspect_package_json(tmp_path / "package.json", 3000)["run_command"].count("build") == 0


def test_command_risk_clean():
    cmds = ["pnpm --filter @a/themes run build && pnpm dev", "npm run build -w core && npm run dev",
            "yarn workspace core run build && yarn dev"]
    assert command_risk.assess(cmds) == []
