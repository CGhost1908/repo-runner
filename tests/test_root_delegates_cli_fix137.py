"""Fix #137: kok betigi CLI workspace paketine yonleniyorsa monorepo uygulama paketi secilir."""
import json

from backend.services.detector_node import workspace_app_package


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _repo(tmp_path, root_dev, cli_extra=None):
    _write(tmp_path / "package.json", {"name": "root", "scripts": {"dev": root_dev}})
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - 'cli'\n  - 'website'\n", encoding="utf-8")
    _write(tmp_path / "cli" / "package.json", {"name": "my-cli", "bin": {"my": "dist/index.js"},
                                               "scripts": {"dev": "tsx src/index.ts"},
                                               "devDependencies": {"vite": "6"}, **(cli_extra or {})})
    _write(tmp_path / "website" / "package.json", {"name": "site", "scripts": {"dev": "next dev"},
                                                   "dependencies": {"next": "15"}})


def test_root_dev_filtering_to_cli_picks_web_app(tmp_path):
    # HoangNguyen0403/agent-skills-standard
    _repo(tmp_path, "pnpm --filter ./cli dev")
    assert workspace_app_package(tmp_path) == tmp_path / "website" / "package.json"


def test_filter_by_package_name(tmp_path):
    _repo(tmp_path, "pnpm --filter my-cli dev")
    assert workspace_app_package(tmp_path) == tmp_path / "website" / "package.json"


def test_root_dev_kept_for_non_cli_or_plain_script(tmp_path):
    _repo(tmp_path, "pnpm --filter ./cli dev", cli_extra={"dependencies": {"express": "4"}})
    assert workspace_app_package(tmp_path) is None
    _repo(tmp_path, "vite")
    assert workspace_app_package(tmp_path) is None
