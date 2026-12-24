"""Fix #407: workspace koku iki ustten uzaktaysa da paket yoneticisi kokten okunur (repo koku siniriyla)."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.node_pm import detect_package_manager


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _crossmint(root: Path) -> Path:
    (root / ".git").mkdir(parents=True)
    _w(root / "package.json", {"name": "crossmint-sdk", "private": True, "packageManager": "pnpm@9.3.0",
                               "scripts": {"build": "pnpm turbo build"}})
    _w(root / "pnpm-workspace.yaml", 'packages:\n    - "apps/**/*"\n    - "packages/**/*"\n')
    _w(root / "pnpm-lock.yaml", "")
    _w(root / "packages/client/base/package.json", {
        "name": "@crossmint/client-sdk-base", "main": "./dist/index.js", "scripts": {"build": "tsup"}})
    app = root / "apps/payments/nextjs/package.json"
    _w(app, {"name": "@crossmint/client-sdk-nextjs-starter", "scripts": {"dev": "next dev -p 3005"},
             "dependencies": {"@crossmint/client-sdk-base": "workspace:*", "next": "15.5.27"}})
    return app.parent


def test_deep_app_uses_workspace_pnpm(tmp_path):
    _crossmint(tmp_path)
    svc = StackDetector().analyze(tmp_path, 8308).services[0]
    assert svc["working_dir"] == "apps/payments/nextjs" and svc["install_command"] == "pnpm install"
    assert "pnpm --filter @crossmint/client-sdk-base run build && " in svc["run_command"] and "npm run build -w" not in svc["run_command"]


def test_search_stops_at_repo_root(tmp_path):
    """Repo Runner calisma klasorunun ustundeki yabanci bir workspace dosyasi repoyu etkilemez."""
    _w(tmp_path / "pnpm-workspace.yaml", "packages: []\n")
    app = tmp_path / "ws/repo/a/b/c"
    _w(app / "package.json", {"name": "x"})
    (tmp_path / "ws/repo/.git").mkdir()
    assert detect_package_manager(app) == "npm"


def test_no_git_marker_means_no_search(tmp_path):
    app = _crossmint(tmp_path)
    (tmp_path / ".git").rmdir()
    assert detect_package_manager(app) == "npm"
