"""Fix #215: Nuxt modul paketi workspace bagimliligi tam `build` yerine `dev:prepare` (stub + prepare) ile hazirlanir.

Kapsanan: nuxt-modules/mcp-toolkit (`.nuxt/tsconfig.json` yok -> nuxt-module-build build duser),
besidka/besidka (tam build, kaynak .ts dil dosyalari olmayan dist uretir). Sinyal kesin degilse #160 davranisi ayni kalir.
"""
import json
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector

STUB = "nuxt-module-build build --stub && nuxt-module-build prepare"


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _module(root: Path, name="@acme/mod", build="nuxt-module-build build", prep=STUB, extra=None) -> None:
    scripts = {"build": build}
    if prep is not None:
        scripts["dev:prepare"] = prep
    _w(root / "packages" / name.split("/")[-1] / "package.json",
       {"name": name, "main": "./dist/module.mjs", "scripts": scripts, **(extra or {})})


def _app(root: Path, deps=None, lock="pnpm-lock.yaml") -> str:
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n  - 'apps/*'\n")
    (root / lock).write_text("", encoding="utf-8")
    if lock == "package-lock.json":
        (root / "pnpm-workspace.yaml").unlink()
        _w(root / "package.json", {"name": "root", "workspaces": ["packages/*", "apps/*"]})
    pkg = root / "apps" / "web" / "package.json"
    _w(pkg, {"name": "web", "scripts": {"dev": "nuxt dev"}, "dependencies": deps or {"@acme/mod": "workspace:*"}})
    return StackDetector()._inspect_package_json(pkg, 3000)["run_command"]


def test_module_uses_dev_prepare_instead_of_build(tmp_path):
    _module(tmp_path)
    cmd = _app(tmp_path)
    assert "pnpm --filter @acme/mod run dev:prepare && " in cmd and "run build" not in cmd


def test_npm_and_yarn_forms(tmp_path):
    _module(tmp_path / "n")
    assert "npm run dev:prepare -w @acme/mod && " in _app(tmp_path / "n", lock="package-lock.json")
    _module(tmp_path / "y")
    assert "yarn workspace @acme/mod run dev:prepare && " in _app(tmp_path / "y", lock="yarn.lock")


def test_prepare_without_stub_keeps_build(tmp_path):
    _module(tmp_path, prep="nuxi prepare")
    cmd = _app(tmp_path)
    assert "run build" in cmd and "dev:prepare" not in cmd


def test_no_dev_prepare_keeps_build(tmp_path):
    _module(tmp_path, prep=None)
    assert "pnpm --filter @acme/mod run build && " in _app(tmp_path)


def test_build_not_module_builder_keeps_build(tmp_path):
    _module(tmp_path, build="tsup")
    cmd = _app(tmp_path)
    assert "run build" in cmd and "dev:prepare" not in cmd


def test_stub_build_script_keeps_build(tmp_path):
    """build'in kendisi --stub ise (gelistirme betigi): tam derleme sinyali yok -> #160 ayni."""
    _module(tmp_path, build="nuxt-module-build build --stub")
    assert "dev:prepare" not in _app(tmp_path)


def test_built_module_not_touched(tmp_path):
    _module(tmp_path)
    _w(tmp_path / "packages/mod/dist/module.mjs", "")
    assert _app(tmp_path).strip().startswith(("pnpm run dev", "PORT=")) and "dev:prepare" not in _app(tmp_path)


def test_mixed_chain_only_module_changes(tmp_path):
    """Duz kutuphane build'i kalir, modul dev:prepare olur; sira (bagimlilik once) korunur."""
    _w(tmp_path / "packages/lib/package.json", {"name": "lib", "main": "dist/index.js", "scripts": {"build": "tsup"}})
    _module(tmp_path, extra={"dependencies": {"lib": "workspace:*"}})
    cmd = _app(tmp_path)
    assert cmd.index("--filter lib run build") < cmd.index("--filter @acme/mod run dev:prepare")


def test_unaffected_project_command_identical(tmp_path, monkeypatch):
    """Modul olmayan workspace: komut, kural devre disiyken uretilenle birebir ayni."""
    from backend.services import detector_node
    _w(tmp_path / "packages/lib/package.json", {"name": "lib", "main": "dist/index.js", "scripts": {"build": "tsup"}})
    after = _app(tmp_path, deps={"lib": "workspace:*"})
    monkeypatch.setattr(detector_node, "_ws_stub_script", lambda pkg: None)
    assert _app(tmp_path, deps={"lib": "workspace:*"}) == after
    assert "pnpm --filter lib run build && " in after


def test_command_risk_clean():
    assert command_risk.assess(["pnpm --filter @acme/mod run dev:prepare && pnpm run dev",
                                "npm run dev:prepare -w mod && npm run dev"]) == []
