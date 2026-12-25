"""Fix #318: Java build with an Angular CLI npm sub-dir gets Node 24 instead of apt's old one (#783) before `npm ci`."""
import json

from backend.services import polyglot

GRADLE = "task npmBuild(type: Exec) {\n  workingDir './src/main/web'\n  commandLine 'npm', 'run', 'build-prod'\n}"


def _project(tmp_path, deps):
    (tmp_path / "server/src/main/web").mkdir(parents=True)
    (tmp_path / "server/build.gradle").write_text(GRADLE, encoding="utf-8")
    web = tmp_path / "server/src/main/web"
    (web / "package.json").write_text(json.dumps({"name": "w", "devDependencies": deps}), encoding="utf-8")
    (web / "package-lock.json").write_text("{}", encoding="utf-8")
    return polyglot._java_node_extras(tmp_path)


def test_angular_cli_dir_gets_node24_before_npm_ci(tmp_path):
    out = _project(tmp_path, {"@angular-devkit/build-angular": "22.3.1"})
    pre = out["docker_pre"]
    assert pre.index("&& n 24 &&") < pre.index("npm ci")


def test_non_angular_dir_unchanged(tmp_path):
    out = _project(tmp_path, {"grunt": "1.0.0"})
    assert out["docker_pre"].startswith(polyglot.JAVA_NODE_PRELUDE + "; (cd server/src/main/web && npm ci || ")


def test_no_npm_call_no_extras(tmp_path):
    (tmp_path / "build.gradle").write_text("apply plugin: 'java'", encoding="utf-8")
    assert polyglot._java_node_extras(tmp_path) == {}
