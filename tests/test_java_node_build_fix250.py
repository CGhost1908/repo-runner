"""Fix #250: Gradle/Maven derlemesi npm/node cagiriyorsa konteynerde Node kurulur (stapi `:server:npmBuild`)."""
import pytest

from backend.services import polyglot


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("rel,text", [
    ("server/build.gradle", "task npmBuild(type: Exec) {\n  workingDir './src/main/web'\n  commandLine 'npm', 'run', 'build'\n}"),
    ("build.gradle.kts", 'tasks.register<Exec>("npmBuild") { commandLine("npm", "ci") }'),
    ("build.gradle", "exec { executable 'node'\n args 'build.js' }"),
    ("pom.xml", "<plugin><artifactId>exec-maven-plugin</artifactId><configuration><executable>npm</executable></configuration></plugin>"),
    ("pom.xml", '<target><exec executable="npm" dir="web"/></target>'),
])
def test_certain_signal_detected(tmp_path, rel, text):
    _w(tmp_path, rel, text)
    assert polyglot._java_build_calls_node(tmp_path) == rel


@pytest.mark.parametrize("rel,text", [
    ("build.gradle", "plugins { id 'java' }\nrun { args '--port=8080' }"),
    ("build.gradle", "// commandLine 'npm', 'run'\napply plugin: 'java'"),
    ("build.gradle", "plugins { id 'com.github.node-gradle.node' }\ntask x(type: Exec) { commandLine 'npm', 'ci' }"),
    ("pom.xml", "<plugin><artifactId>frontend-maven-plugin</artifactId><executable>npm</executable></plugin>"),
    ("pom.xml", "<plugin><artifactId>exec-maven-plugin</artifactId><executable>python</executable></plugin>"),
    ("README.md", "commandLine 'npm'"),
    ("node_modules/x/build.gradle", "commandLine 'npm'"),
])
def test_no_signal_not_detected(tmp_path, rel, text):
    _w(tmp_path, rel, text)
    assert polyglot._java_build_calls_node(tmp_path) is None


def test_plan_gets_node_prelude_for_gradle_wrapper(tmp_path):
    _w(tmp_path, "gradlew", "#!/bin/sh")
    _w(tmp_path, "build.gradle", "apply plugin: 'java'")
    _w(tmp_path, "server/build.gradle", "task npmBuild(type: Exec) { commandLine 'npm', 'run', 'build' }")
    plan = polyglot._plan(tmp_path, 8301)
    assert plan["framework"] == "java_gradle"
    assert plan["docker_pre"] == polyglot.JAVA_NODE_PRELUDE
    assert "apt-get install" in plan["docker_pre"] and "nodejs npm" in plan["docker_pre"]
    assert "Fix #250" in plan["note"] and "server/build.gradle" in plan["note"]
    assert '"' not in plan["docker_pre"] and "$" not in plan["docker_pre"]  # sh -c "..." icine girer


def test_plan_gets_node_prelude_for_maven(tmp_path):
    _w(tmp_path, "pom.xml", "<project><plugin><artifactId>exec-maven-plugin</artifactId>"
                            "<executable>npm</executable></plugin></project>")
    plan = polyglot._plan(tmp_path, 8301)
    assert plan["framework"] == "java_maven" and plan["docker_pre"] == polyglot.JAVA_NODE_PRELUDE


def test_unaffected_projects_plan_byte_identical(tmp_path):
    _w(tmp_path, "gradlew", "#!/bin/sh")
    _w(tmp_path, "build.gradle", "apply plugin: 'java'")
    plan = polyglot._plan(tmp_path, 8301)
    assert "docker_pre" not in plan and "note" not in plan
    mvn = tmp_path / "m"
    _w(mvn, "pom.xml", "<project></project>")
    p2 = polyglot._plan(mvn, 8301)
    assert "docker_pre" not in p2 and "note" not in p2


def test_docker_command_installs_node_inside_container(tmp_path, monkeypatch):
    _w(tmp_path, "gradlew", "#!/bin/sh")
    _w(tmp_path, "server/build.gradle", "task npmBuild(type: Exec) { commandLine 'npm', 'run', 'build' }")
    _w(tmp_path, "build.gradle", "apply plugin: 'application'\nmainClassName = 'a.Main'")
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 8301, [], [])
    assert info.framework == "java_gradle_docker"
    cmd = info.run_command
    assert cmd.startswith("docker run") and ("eclipse-temurin" in cmd or "gradle:" in cmd)
    script = cmd.split(" sh -c ", 1)[1]
    assert script.index("apt-get install") < script.index("./gradlew build")  # Node, derlemeden once
    assert any("Fix #250" in m for m in info.detected_files)


# Fix #276: kendi gorev sinifi ProcessBuilder ile npm calistirdiginda da sinyal sayilir (stapi NpmRunBuild).
_PB_CLASS = ("class NpmRunBuild extends DefaultTask {\n  @TaskAction\n  def run() {\n"
             "    ProcessBuilder pb\n    if (windows) {\n      pb = new ProcessBuilder(['cmd', '/c', 'npm', 'run', 'build-prod'])\n"
             "    } else {\n      pb = new ProcessBuilder(['npm', 'run', 'build-prod'])\n    }\n  }\n}")


def test_processbuilder_npm_detected(tmp_path):
    _w(tmp_path, "server/build.gradle", _PB_CLASS)
    assert polyglot._java_build_calls_node(tmp_path) == "server/build.gradle"


@pytest.mark.parametrize("text", [
    "def pb = new ProcessBuilder(['git', 'rev-parse', 'HEAD'])",
    "// new ProcessBuilder(['npm', 'ci'])\napply plugin: 'java'",
    "plugins { id 'com.github.node-gradle.node' }\nnew ProcessBuilder(['npm', 'ci'])",
])
def test_processbuilder_other_not_detected(tmp_path, text):
    _w(tmp_path, "build.gradle", text)
    assert polyglot._java_build_calls_node(tmp_path) is None


def test_processbuilder_plan_gets_node_prelude(tmp_path):
    _w(tmp_path, "gradlew", "#!/bin/sh")
    _w(tmp_path, "build.gradle", "apply plugin: 'java'")
    _w(tmp_path, "server/build.gradle", _PB_CLASS)
    plan = polyglot._plan(tmp_path, 8301)
    assert plan["docker_pre"] == polyglot.JAVA_NODE_PRELUDE
