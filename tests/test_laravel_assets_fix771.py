"""Fix #771: `@vite` kullanan Laravel deposunun arayuzu sunucudan once ayni kapsayicida derlenir.

RetroAchievements/RAWeb (555d809.log:3257): `Vite manifest not found at: /app/public/assets/build/DEV/manifest.json`.
"""
import json
import os
import shlex
import shutil
import subprocess

import pytest

from backend.services import build_progress, command_risk, container_install, laravel_assets, polyglot

ENV = "APP_KEY=base64:x\nAPP_URL=http://localhost:64000\nDB_CONNECTION=mysql\nDB_HOST=mysql\n"
COMPOSE = "services:\n  mysql:\n    image: 'mysql:8.0'\n    ports: ['3306:3306']\n"


@pytest.fixture(autouse=True)
def _docker_only(monkeypatch):
    real = shutil.which
    monkeypatch.setattr(polyglot.shutil, "which",
                        lambda name, *a, **k: "docker" if name == "docker" else None if name in ("php", "composer") else real(name, *a, **k))


def _repo(root, package=None, lock="pnpm-lock.yaml", view="@vite(['resources/js/app.tsx'])", seed=True):
    package = package or {"scripts": {"preinstall": "npx only-allow pnpm", "prebuild": "pnpm ziggy:generate", "build": "vite build"},
                          "devDependencies": {"laravel-vite-plugin": "^3.0.0"}}
    (root / "composer.json").write_text(json.dumps({"require": {"php": "^8.2"}}), encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(ENV, encoding="utf-8")
    (root / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (root / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (root / lock).write_text("", encoding="utf-8")
    (root / "resources" / "views").mkdir(parents=True)
    (root / "resources" / "views" / "head.blade.php").write_text(view, encoding="utf-8")
    if seed:
        (root / "README.md").write_text("```\nsail artisan db:seed\n```\n", encoding="utf-8")
    return root


def _command(root):
    return polyglot.analyze_polyglot(root, 8301, [], []).services[0]["run_command"]


def _manifest(root):
    folder = root / "public" / "build"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text('{"resources/js/app.tsx": {"file": "a.js", "isEntry": true}}', encoding="utf-8")


def test_build_runs_after_migrate_and_before_seed_and_server(tmp_path):
    (_repo(tmp_path) / ".nvmrc").write_text("24\n", encoding="utf-8")
    cmd = _command(tmp_path)
    order = [cmd.index(s) for s in ("composer install", "artisan migrate", "&& n 24 ", "pnpm install", "pnpm run build",
                                    "db:seed --force", "artisan serve --host")]
    assert order == sorted(order)
    assert "APP_URL=http://localhost:8301" in cmd
    assert "/app/node_modules" in cmd and "npm_config_store_dir=/app/node_modules/" in cmd   # #763
    assert not command_risk.gate([cmd], False)


def test_without_seed_build_is_right_before_server(tmp_path):
    cmd = _command(_repo(tmp_path, seed=False))
    assert cmd.index("artisan migrate") < cmd.index("pnpm run build") < cmd.index("artisan serve --help")


@pytest.mark.parametrize("lock, expected", [("package-lock.json", "npm ci && npm run build"),
                                            ("yarn.lock", "yarn install && yarn run build")])
def test_repo_package_manager_is_used(tmp_path, lock, expected):
    assert expected in _command(_repo(tmp_path, lock=lock))


@pytest.mark.parametrize("change", [
    {"package": {"scripts": {"build": "vite build"}, "devDependencies": {"vite": "^7"}}},
    {"package": {"scripts": {"dev": "vite"}, "devDependencies": {"laravel-vite-plugin": "^3"}}},
    {"view": "<html></html>"}])
def test_other_laravel_repos_keep_their_command(tmp_path, change):
    assert "UYARI: arayuz" not in _command(_repo(tmp_path, **change))


def test_committed_manifest_skips_but_generated_one_does_not(tmp_path):
    _manifest(_repo(tmp_path))
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True, stdin=subprocess.DEVNULL)
    assert laravel_assets.needed(tmp_path)
    subprocess.run([*git, "add", "-f", "public"], check=True, stdin=subprocess.DEVNULL)
    assert not laravel_assets.needed(tmp_path)


def test_plan_run_for_local_php_is_untouched(tmp_path):
    assert "pnpm" not in polyglot._plan(_repo(tmp_path), 8301)["run"]


def _sh():
    git = shutil.which("git")
    found = [os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "sh.exe")] if git and os.name == "nt" else []
    return next((p for p in found if os.path.exists(p)), None) or shutil.which("sh")


@pytest.mark.skipif(not _sh(), reason="sh yok")
@pytest.mark.parametrize("code, warned", [(0, False), (3, True)])
def test_server_starts_whether_build_succeeds_or_fails(tmp_path, code, warned):
    step = laravel_assets.step(_repo(tmp_path), 8301)
    script = f'timeout() {{ echo "ARGS:$#"; return {code}; }}; {step} && echo SERVE'
    wrapped = shlex.split('sh -c "' + script.replace('"', "'") + '"')[2].replace("'ARGS:$#'", '"ARGS:$#"')
    out = subprocess.run([_sh(), "-c", wrapped], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
    lines = out.stdout.split("\n")
    assert lines[0] == "ARGS:4" and "SERVE" in lines and ("UYARI" in out.stdout) is warned, out
    inner = step.split("sh -c '", 1)[1].split("' ||", 1)[0]
    assert subprocess.run([_sh(), "-n", "-c", inner], stdin=subprocess.DEVNULL, timeout=30).returncode == 0


def test_install_under_timeout_still_counts_as_install():
    top = ("UID PID PPID C STIME TTY TIME CMD\n"
           "root 10 1 0 10:00 ? 00:00:00 sh -c (timeout 420 sh -c 'npm ci && npm run build')\n"
           "root 11 10 0 10:00 ? 00:00:00 timeout 420 sh -c npm ci && npm run build\n"
           "root 12 11 0 10:00 ? 00:00:00 sh -c npm ci && npm run build\n"
           "root 13 12 9 10:00 ? 00:00:09 npm ci\n")
    assert container_install.installing(top)
    assert not container_install.installing(top.replace("npm ci\n", "node server.js\n"))
