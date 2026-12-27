"""Fix #830: Gradle + Kotlin kapsayici sinirina sigmiyorsa derleme bastan hafif ayarla baslar (hononeko/miru)."""
import shutil
import subprocess

import pytest

from backend.services import container_memory, gradle_memory, polyglot

ENGINE = 4915 * 1024 * 1024  # sinir 4147 MB
MIRU = "org.gradle.parallel=true\norg.gradle.jvmargs=-Xmx2g -XX:MaxMetaspaceSize=768m\n"


def _repo(tmp_path, properties, source="App.kt"):
    main = tmp_path / "app" / "src" / "main" / "kotlin"
    main.mkdir(parents=True)
    (main / source).write_text("class App", encoding="utf-8")
    (tmp_path / "gradle.properties").write_text(properties, encoding="utf-8")
    (tmp_path / "build.gradle.kts").write_text('plugins { application }\napplication { mainClass.set("AppKt") }\n', encoding="utf-8")
    (tmp_path / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    return tmp_path


def test_two_compilers_that_do_not_fit_build_serially(tmp_path):
    assert gradle_memory.prelude(_repo(tmp_path, MIRU), ENGINE) == gradle_memory.CALM_PRELUDE


@pytest.mark.parametrize("properties, source, engine", [
    (MIRU, "App.java", ENGINE),       # tek surec sigar
    ("", "App.kt", ENGINE),           # varsayilan 512 MB
    (MIRU, "App.kt", 4 * ENGINE),     # bellek bol
    (MIRU, "App.kt", None),           # bilinmiyor
])
def test_enough_or_unknown_memory_changes_nothing(tmp_path, properties, source, engine):
    assert gradle_memory.prelude(_repo(tmp_path, properties, source), engine) == ""


def test_a_heap_larger_than_the_share_is_lowered(tmp_path):
    out = gradle_memory.prelude(_repo(tmp_path, "org.gradle.jvmargs=-Xmx4g\n", "App.java"), ENGINE)
    assert "org.gradle.jvmargs=-Xmx2488m" in out


def test_container_command_starts_with_the_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/bin/docker" if name == "docker" else None)
    monkeypatch.setattr(container_memory, "engine_memory", lambda: ENGINE)
    info = polyglot.analyze_polyglot(_repo(tmp_path, MIRU), 8301, [], [])
    assert info.framework == "java_gradle_docker"
    assert 0 < info.run_command.index("workers.max=1") < info.run_command.index("./gradlew")


@pytest.mark.skipif(not shutil.which("sh"), reason="sh yok")
def test_shell_writes_the_lines(tmp_path):
    subprocess.run(["sh", "-c", f'HOME="{tmp_path.as_posix()}"; {gradle_memory.CALM_PRELUDE}'], check=True)
    assert (tmp_path / ".gradle" / "gradle.properties").read_text().split() == list(gradle_memory._CALM)
