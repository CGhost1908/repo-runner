"""Fix #400: araci depoda hic kurulmayan `dev` betigi uygulama sayilmaz; `nest start` ornegi calistirilir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.detector_node import workspace_app_package


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _nestjs_zod(root: Path, lock: str = "packages:\n\n  jest@29.5.0:\n  vitepress@1.0.0:\n") -> None:
    """BenLorantfy/nestjs-zod kucultulmus: kokte betik yok, iki kutuphane `dev: vite` yaziyor, ornek `nest start`."""
    _w(root, "package.json", {"name": "nestjs-zod-monorepo", "version": "0.0.1", "private": True})
    _w(root, "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n")
    _w(root, "pnpm-lock.yaml", lock)
    _w(root, "packages/nestjs-zod/package.json", {
        "name": "nestjs-zod", "main": "./dist/index.cjs", "scripts": {"dev": "vite", "build": "tsdown"},
        "devDependencies": {"@nestjs/core": "^11", "tsdown": "^0.22"}})
    _w(root, "packages/z/package.json", {"name": "@nest-zod/z", "main": "./dist/z.js",
                                         "scripts": {"dev": "vite", "build": "rollup -c"}})
    _w(root, "packages/example/package.json", {
        "name": "example-star-wars", "private": True, "scripts": {"build": "nest build", "start": "nest start"},
        "dependencies": {"@nestjs/core": "^11", "nestjs-zod": "workspace:*"}, "devDependencies": {"@nestjs/cli": "^12"}})


def test_library_with_uninstalled_tool_yields_nest_example(tmp_path):
    _nestjs_zod(tmp_path)
    assert workspace_app_package(tmp_path) is None
    svc = StackDetector().analyze(tmp_path, 8308).services[0]
    assert svc["working_dir"] == "packages/example"
    assert svc["run_command"] == "PORT=8308 pnpm --filter nestjs-zod run build && pnpm start"


def test_tool_present_in_lockfile_keeps_package(tmp_path):
    _nestjs_zod(tmp_path, lock="packages:\n\n  vite@8.3.8:\n")
    assert workspace_app_package(tmp_path) is not None


def test_no_lockfile_is_not_proof(tmp_path):
    _nestjs_zod(tmp_path)
    (tmp_path / "pnpm-lock.yaml").unlink()
    assert workspace_app_package(tmp_path) is not None


def test_declared_tool_keeps_package(tmp_path):
    _nestjs_zod(tmp_path)
    _w(tmp_path, "apps/web/package.json", {"name": "web", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^8"}})
    assert workspace_app_package(tmp_path).parent.name == "web"
