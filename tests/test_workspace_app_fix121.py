"""Fix #121: kokte calistirma betigi olmayan monorepoda uygulama paketi secilir."""
import json

from backend.services.detector import StackDetector
from backend.services.detector_node import workspace_app_package


def _pkg(root, rel, scripts, deps=None):
    d = root / rel if rel else root
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps({"name": rel or "root", "scripts": scripts,
                                                "dependencies": deps or {}}), encoding="utf-8")


def test_pnpm_workspace_front_package_is_selected(tmp_path):
    # boxwise/boxtribute: kokte yalniz format/check betikleri, uygulama front/ icinde
    _pkg(tmp_path, "", {"format:check": "prettier --check ."})
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - front\n  - shared-components\n  - shared-front\n",
                                                  encoding="utf-8")
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    _pkg(tmp_path, "front", {"dev": "vite", "build": "vite build"}, {"vite": "^6", "react": "^19"})
    _pkg(tmp_path, "shared-components", {"dev": "storybook dev"}, {"react": "^19"})
    _pkg(tmp_path, "front/node_modules/msw", {"start": "node cli.js"})
    assert workspace_app_package(tmp_path) == tmp_path / "front" / "package.json"
    info = StackDetector().analyze(tmp_path, port=8000)
    svc = info.services[0]
    assert svc["working_dir"] == "front"
    assert svc["run_command"].startswith("pnpm run dev")
    assert any("Fix #121" in m for m in info.detected_files + [svc.get("note", "")])


def test_root_with_start_script_is_unchanged(tmp_path):
    _pkg(tmp_path, "", {"start": "node server.js"}, {"express": "^4"})
    _pkg(tmp_path, "web", {"dev": "vite"}, {"vite": "^6"})
    assert workspace_app_package(tmp_path) is None
    assert StackDetector().analyze(tmp_path, port=8000).services[0]["working_dir"] == "."


def test_examples_and_library_packages_are_not_apps(tmp_path):
    _pkg(tmp_path, "", {"build": "tsc -b"}, {})
    (tmp_path / "package.json").write_text(json.dumps({"workspaces": ["packages/*", "packages/core/*/example/*"],
                                                       "scripts": {"build": "tsc"}}), encoding="utf-8")
    _pkg(tmp_path, "packages/core/auth/example/react", {"dev": "vite"}, {"vite": "^6"})
    _pkg(tmp_path, "packages/sdk", {"dev": "tsc -w"}, {})
    assert workspace_app_package(tmp_path) is None


def test_web_dependency_wins_over_directory_preference(tmp_path):
    _pkg(tmp_path, "", {"lint": "eslint ."})
    (tmp_path / "package.json").write_text(json.dumps({"workspaces": ["apps/*"], "scripts": {"lint": "x"}}),
                                           encoding="utf-8")
    _pkg(tmp_path, "apps/web", {"start": "node index.js"}, {})
    _pkg(tmp_path, "apps/dashboard", {"dev": "next dev"}, {"next": "^15"})
    assert workspace_app_package(tmp_path) == tmp_path / "apps" / "dashboard" / "package.json"
