"""Fix #78: pnpm/npm monorepo kok dev betigindeki Electron masaustu hedefini ayirt etme testleri."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_electron_only_pnpm_filter_returns_desktop(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "root-mono",
            "private": True,
            "packageManager": "pnpm@10.0.0",
            "scripts": {"dev": "pnpm --filter @app/buddy dev"},
        },
    )
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - apps/*\n", encoding="utf-8")
    _write_json(
        tmp_path / "apps" / "buddy" / "package.json",
        {
            "name": "@app/buddy",
            "scripts": {"dev": "electron-vite dev"},
            "devDependencies": {"electron": "^35.0.0", "electron-vite": "^3.0.0"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "desktop"
    assert info.run_command is None
    assert info.install_command is None
    assert info.services == []
    assert any("Fix #78" in note for note in info.detected_files)


def test_lexora_like_redirect_selects_web_stack_without_port_flag(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "@uselexora/lexora",
            "private": True,
            "packageManager": "pnpm@12.5.1",
            "scripts": {
                "dev": "pnpm dev:buddy",
                "dev:buddy": "pnpm --filter @app/buddy dev",
                "dev:web": "pnpm --filter @app/web dev",
                "dev:web-stack": "pnpm --filter @app/web dev",
            },
        },
    )
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - apps/*\n", encoding="utf-8")
    _write_json(
        tmp_path / "apps" / "buddy" / "package.json",
        {
            "name": "@app/buddy",
            "scripts": {"dev": "node electron/dev.mjs"},
            "devDependencies": {"electron": "44.9.3", "electron-vite": "^6.0.0"},
        },
    )
    _write_json(
        tmp_path / "apps" / "web" / "package.json",
        {
            "name": "@app/web",
            "scripts": {"dev": "vite"},
            "devDependencies": {"vite": "^6.0.0"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.install_command == "pnpm install"
    assert info.run_command == "pnpm run dev:web-stack"
    assert "--port" not in (info.run_command or "")
    assert "Fix #78" in (info.services[0].get("note") or "")


def test_npm_run_one_hop_redirect_electron_not_treated_as_http_server(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "npm-desktop-mono",
            "private": True,
            "workspaces": ["apps/*"],
            "scripts": {
                "dev": "npm run dev:desktop",
                "dev:desktop": "npm run start --workspace @app/desktop",
            },
        },
    )
    _write_json(
        tmp_path / "apps" / "desktop" / "package.json",
        {
            "name": "@app/desktop",
            "scripts": {"electron": "electron ."},
            "devDependencies": {"electron-forge": "^7.0.0"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "desktop"
    assert info.run_command is None
    assert info.services == []


def test_normal_pnpm_monorepo_web_target_preserved(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "web-mono",
            "private": True,
            "packageManager": "pnpm@10.0.0",
            "scripts": {"dev": "pnpm --filter @app/web dev"},
        },
    )
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - apps/*\n", encoding="utf-8")
    _write_json(
        tmp_path / "apps" / "web" / "package.json",
        {
            "name": "@app/web",
            "scripts": {"dev": "vite"},
            "devDependencies": {"vite": "^6.0.0"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.install_command == "pnpm install"
    assert info.run_command == "pnpm run dev --port 8000"


def test_standard_root_vite_next_express_unchanged(tmp_path: Path):
    vite_dir = tmp_path / "vite_app"
    _write_json(
        vite_dir / "package.json",
        {"name": "vite-app", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}},
    )
    vite_info = StackDetector().analyze(vite_dir, port=8000)
    assert vite_info.framework == "node"
    assert vite_info.run_command == "npm run dev -- --host 0.0.0.0 --port 8000"

    next_dir = tmp_path / "next_app"
    _write_json(
        next_dir / "package.json",
        {"name": "next-app", "scripts": {"dev": "next dev"}, "dependencies": {"next": "^14.0.0"}},
    )
    next_info = StackDetector().analyze(next_dir, port=8000)
    assert next_info.framework == "node"
    assert next_info.run_command == "npm run dev -- -p 8000"

    exp_dir = tmp_path / "exp_app"
    _write_json(
        exp_dir / "package.json",
        {"name": "exp-app", "scripts": {"start": "node index.js"}, "dependencies": {"express": "^4.19.0"}},
    )
    exp_info = StackDetector().analyze(exp_dir, port=8000)
    assert exp_info.framework == "node"
    assert exp_info.run_command == "PORT=8000 npm start"


def test_infinite_loop_dev_script_does_not_crash(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "loop-app",
            "packageManager": "pnpm@10.0.0",
            "scripts": {"dev": "pnpm dev"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.run_command == "pnpm run dev --port 8000"


def test_corrupt_subpackage_json_does_not_crash(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "corrupt-sub",
            "packageManager": "pnpm@10.0.0",
            "scripts": {"dev": "pnpm --filter apps/buddy dev"},
        },
    )
    bad_pkg = tmp_path / "apps" / "buddy" / "package.json"
    bad_pkg.parent.mkdir(parents=True, exist_ok=True)
    bad_pkg.write_text("{not valid json", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.run_command == "pnpm run dev --port 8000"


def test_dev_server_alternative_selected_when_no_web_stack(tmp_path: Path):
    _write_json(
        tmp_path / "package.json",
        {
            "name": "mono-server-alt",
            "private": True,
            "packageManager": "pnpm@10.0.0",
            "scripts": {
                "dev": "pnpm --filter apps/desktop dev",
                "dev:server": "pnpm --filter apps/api dev",
            },
        },
    )
    _write_json(
        tmp_path / "apps" / "desktop" / "package.json",
        {
            "name": "@app/desktop",
            "scripts": {"dev": "electron ."},
            "devDependencies": {"electron": "^34.0.0"},
        },
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.run_command == "pnpm run dev:server"
    assert info.services[0]["role"] == "backend"
    assert "Fix #78" in (info.services[0].get("note") or "")
