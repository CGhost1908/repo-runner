"""Unit tests for node_pm (Fix #14), Deno without deno.json (Fix #18), and Android Gradle (Fix #26).

Uses tmp_path and monkeypatch only; no network, Docker, or real subprocess calls.
"""
import json
import shutil

import pytest

from backend.services import node_pm, polyglot


# --- node_pm.required_node_major (Fix #14) --------------------------------------------------------

def test_required_node_major_from_nvmrc(tmp_path):
    (tmp_path / ".nvmrc").write_text("v18.17.1\n", encoding="utf-8")
    assert node_pm.required_node_major(tmp_path, "2024-01-01") == 18


def test_required_node_major_from_node_version_and_parent(tmp_path):
    (tmp_path / ".node-version").write_text("16.20.2\n", encoding="utf-8")
    sub = tmp_path / "apps" / "web"
    sub.mkdir(parents=True)
    assert node_pm.required_node_major(sub, "2024-01-01") == 16


def test_required_node_major_engines_fixed_vs_gte_range(tmp_path):
    # Fixed/caret major in engines.node is honoured
    (tmp_path / "package.json").write_text(json.dumps({"engines": {"node": "18.x"}}), encoding="utf-8")
    assert node_pm.required_node_major(tmp_path, "2024-01-01") == 18

    # Lower-bound range (>=...) is ignored and falls back to commit year
    (tmp_path / "package.json").write_text(json.dumps({"engines": {"node": ">=18.0.0"}}), encoding="utf-8")
    assert node_pm.required_node_major(tmp_path, "2020-06-15") == 14


@pytest.mark.parametrize("commit_date,expected", [
    ("2016-05-01", 6),
    ("2017-03-10", 8),
    ("2019-11-20", 12),
    ("2021-07-04", 16),
    ("2024-02-14", 20),
    ("2025-01-01", 22),
])
def test_required_node_major_commit_year_fallback(tmp_path, commit_date, expected):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert node_pm.required_node_major(tmp_path, commit_date) == expected


def test_required_node_major_empty_or_malformed_inputs(tmp_path):
    (tmp_path / ".nvmrc").write_text("lts/*\n", encoding="utf-8")
    (tmp_path / "package.json").write_text("{not-valid-json", encoding="utf-8")
    assert node_pm.required_node_major(tmp_path, None) is None


# --- node_pm.containerize_node_service (Fix #14) --------------------------------------------------

def test_containerize_node_service_command_port_and_rr_linux(tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    svc = {
        "id": "web",
        "framework": "vite",
        "working_dir": ".",
        "port": 4173,
        "install_command": "pnpm install",
        "run_command": "PORT=4173 pnpm run dev",
    }
    out = node_pm.containerize_node_service(svc, tmp_path, 16)
    cmd = out["run_command"]
    assert out["framework"] == "vite_docker"
    assert out["install_command"] is None
    assert "node:16" in cmd
    assert "-p 4173:4173 -e PORT=4173 -e HOST=0.0.0.0" in cmd
    assert "node_modules/.rr_linux" in cmd
    assert "touch node_modules/.rr_linux" in cmd
    assert "--host 0.0.0.0" in cmd


def test_containerize_node_service_nextjs_uses_dash_H(tmp_path):
    svc = {
        "id": "web",
        "framework": "nextjs",
        "working_dir": "frontend",
        "port": 3000,
        "install_command": "npm install",
        "run_command": "npm run dev",
    }
    out = node_pm.containerize_node_service(svc, tmp_path, 18)
    assert "node:18" in out["run_command"]
    assert "-w /app/frontend" in out["run_command"]
    assert " -H 0.0.0.0" in out["run_command"]


# --- node_pm.detect_package_manager & adapt_commands ----------------------------------------------

def test_detect_package_manager_lockfiles_and_default(tmp_path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert node_pm.detect_package_manager(tmp_path) == "npm"

    (tmp_path / "yarn.lock").write_text("", encoding="utf-8")
    assert node_pm.detect_package_manager(tmp_path) == "yarn"

    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    assert node_pm.detect_package_manager(tmp_path) == "pnpm"


def test_detect_package_manager_package_manager_field_wins(tmp_path):
    (tmp_path / "yarn.lock").write_text("", encoding="utf-8")
    (tmp_path / "package.json").write_text(json.dumps({"packageManager": "pnpm@9.1.0"}), encoding="utf-8")
    assert node_pm.detect_package_manager(tmp_path) == "pnpm"

    (tmp_path / "package.json").write_text(json.dumps({"packageManager": "yarn@4.2.0"}), encoding="utf-8")
    assert node_pm.detect_package_manager(tmp_path) == "yarn"


def test_adapt_commands_rewrites_npm_to_yarn_and_pnpm():
    base = {"install_command": "npm install", "run_command": "npm run dev -- --port 3000"}
    assert node_pm.adapt_commands(base, "npm") is base
    assert node_pm.adapt_commands(base, "yarn") == {
        "install_command": "yarn install",
        "run_command": "yarn run dev --port 3000",
    }
    assert node_pm.adapt_commands({"install_command": "npm install", "run_command": "npm start"}, "pnpm") == {
        "install_command": "pnpm install",
        "run_command": "pnpm start",
    }


# --- polyglot Deno without deno.json (Fix #18) ----------------------------------------------------

def test_deno_without_deno_json_detected_from_ts_import(tmp_path, monkeypatch):
    (tmp_path / "server.ts").write_text(
        'import { serve } from "https://deno.land/std@0.200.0/http/server.ts";\nserve(() => new Response("ok"));\n',
        encoding="utf-8",
    )
    plan = polyglot._plan(tmp_path, 8000)
    assert plan is not None
    assert plan["framework"] == "deno"
    assert plan["run"] == "deno run -A server.ts"

    monkeypatch.setattr(shutil, "which", lambda tool: "/usr/bin/deno" if tool == "deno" else None)
    info = polyglot.analyze_polyglot(tmp_path, 8000, [], [])
    assert info is not None
    assert info.framework == "deno"
    assert info.run_command == "PORT=8000 deno run -A server.ts"


def test_deno_not_triggered_when_package_json_present(tmp_path):
    (tmp_path / "package.json").write_text('{"name": "web"}', encoding="utf-8")
    (tmp_path / "index.ts").write_text("Deno.serve(() => new Response('ok'));\n", encoding="utf-8")
    plan = polyglot._plan(tmp_path, 8000)
    assert plan is None


# --- polyglot Android Gradle out-of-scope (Fix #26) -----------------------------------------------

def test_android_gradle_com_android_is_out_of_scope(tmp_path):
    (tmp_path / "build.gradle").write_text(
        "plugins { id 'com.android.application' }\n",
        encoding="utf-8",
    )
    assert polyglot._plan(tmp_path, 8000) is None
    assert polyglot.analyze_polyglot(tmp_path, 8000, ["build.gradle"], []) is None


def test_android_gradle_manifest_only_is_out_of_scope(tmp_path):
    (tmp_path / "build.gradle.kts").write_text("plugins { kotlin(\"android\") }\n", encoding="utf-8")
    manifest = tmp_path / "app" / "src" / "main" / "AndroidManifest.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("<manifest package=\"com.example.app\"/>\n", encoding="utf-8")
    assert polyglot._plan(tmp_path, 8000) is None
    assert polyglot.analyze_polyglot(tmp_path, 8000, ["build.gradle.kts"], []) is None


def test_java_spring_gradle_not_false_positive_for_android(tmp_path, monkeypatch):
    (tmp_path / "build.gradle").write_text(
        "plugins { id 'org.springframework.boot' version '3.2.0' }\n",
        encoding="utf-8",
    )
    plan = polyglot._plan(tmp_path, 8080)
    assert plan is not None
    assert plan["framework"] == "java_gradle"
    assert "bootRun --args=--server.port=8080" in plan["run"]

    monkeypatch.setattr(shutil, "which", lambda tool: "/usr/bin/gradle" if tool == "gradle" else None)
    info = polyglot.analyze_polyglot(tmp_path, 8080, ["build.gradle"], [])
    assert info is not None
    assert info.framework == "java_gradle"
