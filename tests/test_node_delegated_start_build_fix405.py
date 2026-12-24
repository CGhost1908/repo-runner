"""Fix #405: kok `start` bir uyenin derlenmemis `next start`ina devrediyorsa once kok `build` calisir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.node_pm import containerize_node_service

WRAP = "node scripts/with-root-env.mjs pnpm --filter @waka/web "


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _openwaka(root: Path, build: str = WRAP + "build", dev: bool = False) -> str:
    """openwaka/openwaka kok betikleri; `dev` de var: hangisinin secildigi algilayicinin mevcut kuralidir."""
    scripts = {"build": build, "start": WRAP + "start", **({"dev": WRAP + "dev"} if dev else {})}
    _w(root / "package.json", {"name": "waka", "private": True, "packageManager": "pnpm@12.25.1", "scripts": scripts})
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n")
    _w(root / "pnpm-lock.yaml", "")
    _w(root / "scripts/with-root-env.mjs", "// gercek depoda var; yoksa #159 onu derlenmemis cikti sanip build ekler")
    _w(root / "apps/web/package.json", {"name": "@waka/web", "dependencies": {"next": "16.4.6"}, "scripts": {
        "dev": "next dev", "build": "next build", "start": "next start"}})
    return StackDetector().analyze(root, 8308).services[0]["run_command"]


def test_delegated_start_is_built_first(tmp_path):
    assert _openwaka(tmp_path) == "pnpm run build && PORT=8308 pnpm start"


def test_existing_build_output_is_kept(tmp_path):
    _w(tmp_path / "apps/web/.next/BUILD_ID", "x")
    assert "run build" not in _openwaka(tmp_path)


def test_build_for_another_package_is_not_used(tmp_path):
    assert "run build" not in _openwaka(tmp_path, build="pnpm --filter @waka/docs build")


def test_real_script_set_with_dev(tmp_path):
    assert _openwaka(tmp_path, dev=True) == "pnpm run build && PORT=8308 pnpm start"


def test_container_retry_keeps_the_build_step(tmp_path):
    svc = {"port": 8308, "working_dir": ".", "install_command": "pnpm install", "run_command": _openwaka(tmp_path)}
    assert containerize_node_service(svc, tmp_path, 26)["run_command"].endswith('&& pnpm run build && PORT=8308 pnpm start"')
