"""Fix #306: a Gradle/Maven build that runs npm in an explicitly named sub-dir gets `npm ci` there first."""
import json

import pytest

from backend.services import polyglot

GRADLE = "task npmBuild(type: Exec) {\n  workingDir './src/main/web'\n  commandLine 'npm', 'run', 'build-prod'\n}"


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _pkg(root, rel, scripts):
    _w(root, rel, json.dumps({"name": "web", "scripts": scripts}))


def _project(tmp_path, scripts, lock=True, modules=False, gradle=GRADLE):
    _w(tmp_path, "server/build.gradle", gradle)
    _pkg(tmp_path, "server/src/main/web/package.json", scripts)
    if lock:
        _w(tmp_path, "server/src/main/web/package-lock.json", "{}")
    if modules:
        (tmp_path / "server/src/main/web/node_modules").mkdir()
    return polyglot._java_node_extras(tmp_path)


def test_install_script_and_lockfile_runs_npm_ci(tmp_path):
    out = _project(tmp_path, {"install-build": "npm ci && grunt", "build-prod": "grunt"})
    assert out["docker_pre"].startswith(polyglot.JAVA_NODE_PRELUDE + "; (cd server/src/main/web && npm ci || ")
    assert "Fix #306" in out["note"]


def test_no_lockfile_with_install_script_runs_npm_install(tmp_path):
    out = _project(tmp_path, {"install-build": "npm install && grunt"}, lock=False)
    assert "(cd server/src/main/web && npm install || " in out["docker_pre"]


def test_lockfile_without_install_script_runs_npm_ci(tmp_path):
    out = _project(tmp_path, {"build-prod": "grunt"})
    assert "npm ci" in out["docker_pre"]


def test_existing_node_modules_unchanged(tmp_path):
    out = _project(tmp_path, {"install-build": "npm ci"}, modules=True)
    assert out["docker_pre"] == polyglot.JAVA_NODE_PRELUDE


def test_neither_install_script_nor_lockfile_unchanged(tmp_path):
    out = _project(tmp_path, {"build-prod": "grunt"}, lock=False)
    assert out["docker_pre"] == polyglot.JAVA_NODE_PRELUDE


def test_dir_not_named_in_build_file_unchanged(tmp_path):
    out = _project(tmp_path, {"install-build": "npm ci"},
                   gradle="task npmBuild(type: Exec) {\n  commandLine 'npm', 'run', 'build'\n}")
    assert out["docker_pre"] == polyglot.JAVA_NODE_PRELUDE


def test_maven_dir_reference(tmp_path):
    _w(tmp_path, "pom.xml", '<target><exec executable="npm" dir="web"/></target>')
    _pkg(tmp_path, "web/package.json", {"install-build": "npm ci"})
    _w(tmp_path, "web/package-lock.json", "{}")
    assert "(cd web && npm ci || " in polyglot._java_node_extras(tmp_path)["docker_pre"]


def test_jvm_project_without_node_call_unchanged(tmp_path):
    _w(tmp_path, "build.gradle", "plugins { id 'java' }\nsourceSets { main { resources.srcDir 'web' } }")
    _pkg(tmp_path, "web/package.json", {"install-build": "npm ci"})
    assert polyglot._java_node_extras(tmp_path) == {}


@pytest.mark.parametrize("ref", ["../outside", "node_modules/x", ".hidden"])
def test_unsafe_or_ignored_refs_skipped(tmp_path, ref):
    _w(tmp_path, "build.gradle", f"task t(type: Exec) {{ workingDir '{ref}'\n commandLine 'npm', 'ci' }}")
    assert polyglot._java_node_extras(tmp_path)["docker_pre"] == polyglot.JAVA_NODE_PRELUDE
