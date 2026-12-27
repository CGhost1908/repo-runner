"""Fix #259: @nuxt/content v3 bagimliligi var, better-sqlite3 yoksa kurulumdan once better-sqlite3 eklenir.

Kanit (Hikarinagi/web, tam trial-log, commit da6ee34): `apps/consumer/web postinstall: [@nuxt/content] ERROR Nuxt Content
requires better-sqlite3 module to operate` -> `[ERROR] Dependency installation failed!`. Yapi: pnpm workspace koku
(pnpm-workspace.yaml: apps/consumer/web, packages/*), `@nuxt/content ^3.16.0` yalniz alt pakette.
`node:sqlite` secilmedi: yalniz nuxt.config `content.experimental.nativeSqlite` ile acilir (ortam degiskeni yok).
Testler surec, Docker ya da ag kullanmaz.
"""
import asyncio
import json
from pathlib import Path

import pytest

from backend.api import routes
from backend.services import node_pm


def _w(p: Path, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")


def _workspace(tmp_path, content="^3.16.0", extra=None):
    _w(tmp_path / "package.json", {"name": "root", "private": True})
    _w(tmp_path / "pnpm-workspace.yaml", "packages:\n  - apps/consumer/web\n  - packages/*\n")
    _w(tmp_path / "apps/consumer/web/package.json",
       {"name": "web", "dependencies": {"@nuxt/content": content, **(extra or {})}})
    _w(tmp_path / "packages/a/package.json", {"name": "a"})
    return tmp_path


def test_workspace_with_content_v3_gets_a_root_add_with_scoped_build_allowance(tmp_path):
    plan = node_pm.nuxt_content_sqlite_plan(_workspace(tmp_path), "pnpm")
    assert plan["command"] == "pnpm add -w better-sqlite3 --allow-build=better-sqlite3"
    assert plan["fallback"] == "pnpm add -w better-sqlite3" and plan["workspace"] is True


@pytest.mark.parametrize("pm,cmd", [("npm", "npm install better-sqlite3"), ("yarn", "yarn add better-sqlite3"),
                                    ("bun", "bun add better-sqlite3")])
def test_single_package_commands_per_package_manager(tmp_path, pm, cmd):
    _w(tmp_path / "package.json", {"name": "x", "devDependencies": {"@nuxt/content": "~3.2.0"}})
    plan = node_pm.nuxt_content_sqlite_plan(tmp_path, pm)
    assert plan["command"] == cmd and plan["workspace"] is False


@pytest.mark.parametrize("spec", ["^2.13.0", "latest", "*", "workspace:*", "", "npm:other@^3"])
def test_not_provably_v3_is_left_alone(tmp_path, spec):
    assert node_pm.nuxt_content_sqlite_plan(_workspace(tmp_path, content=spec), "pnpm") is None


def test_declared_or_installed_better_sqlite3_is_left_alone(tmp_path):
    assert node_pm.nuxt_content_sqlite_plan(_workspace(tmp_path, extra={"better-sqlite3": "^12.5.0"}), "pnpm") is None
    root = _workspace(tmp_path / "b")
    (root / "node_modules" / "better-sqlite3").mkdir(parents=True)
    assert node_pm.nuxt_content_sqlite_plan(root, "pnpm") is None


def test_no_content_dependency_or_unknown_pm_is_left_alone(tmp_path):
    _w(tmp_path / "package.json", {"name": "x", "dependencies": {"nuxt": "^3.0.0"}})
    assert node_pm.nuxt_content_sqlite_plan(tmp_path, "npm") is None
    assert node_pm.nuxt_content_sqlite_plan(_workspace(tmp_path / "w"), "pip") is None


def test_container_install_adds_the_package_before_install_only_when_needed(tmp_path):
    svc = {"framework": "node", "install_command": "pnpm install", "run_command": "pnpm run dev", "port": 8308,
           "working_dir": "."}
    out = node_pm.containerize_node_service(svc, _workspace(tmp_path), 24)["run_command"]
    assert "(pnpm add -w better-sqlite3 --allow-build=better-sqlite3 || pnpm add -w better-sqlite3) && " in out
    assert out.index("pnpm add -w better-sqlite3") < out.index("pnpm install")
    plain = tmp_path / "plain"
    _w(plain / "package.json", {"name": "p"})
    out2 = node_pm.containerize_node_service(svc, plain, 24)["run_command"]
    assert "better-sqlite3" not in out2


def test_route_helper_runs_add_then_falls_back_without_the_flag_and_never_raises(tmp_path, monkeypatch):
    calls, logs = [], []

    def fake_install(self_or_dir, *a, **k):
        cmd = a[0] if a else ""
        calls.append(cmd)
        return "--allow-build" not in cmd

    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda d, c, l, r: fake_install(d, c))
    ok = asyncio.run(routes._ensure_nuxt_content_sqlite("r", _workspace(tmp_path), "pnpm install", logs.append))
    assert ok is True
    assert calls == ["pnpm add -w better-sqlite3 --allow-build=better-sqlite3", "pnpm add -w better-sqlite3"]
    assert any(l.startswith("[RULE]") for l in logs) and any("[WARNING]" in l for l in logs)


def test_route_helper_without_plan_does_nothing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a: calls.append(a) or True)
    _w(tmp_path / "package.json", {"name": "x"})
    assert asyncio.run(routes._ensure_nuxt_content_sqlite("r", tmp_path, "pnpm install", lambda m: None)) is False
    assert asyncio.run(routes._ensure_nuxt_content_sqlite("r", tmp_path, "pip install .", lambda m: None)) is False
    assert calls == []
