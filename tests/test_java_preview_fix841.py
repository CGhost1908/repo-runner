"""Fix #841: onizleme ozelligiyle derlenen Java projesi calisirken de bayragi alir."""
import subprocess

import pytest

from backend.services import java_preview


@pytest.mark.parametrize("name, text, expected", [
    ("lib/pom.xml", "<configuration><enablePreview>true</enablePreview></configuration>", True),
    ("pom.xml", "<arg>--enable-preview</arg>", True),
    ("build.gradle", "tasks.withType(JavaCompile) { options.compilerArgs += '--enable-preview' }", True),
    ("app/build.gradle.kts", "tasks.withType<JavaExec> { jvmArgs(\"--enable-preview\") }", True),
    ("pom.xml", "<enablePreview>false</enablePreview>", False),
    ("pom.xml", "<!-- <enablePreview>true</enablePreview> -->", False),
    ("build.gradle", "// options.compilerArgs += '--enable-preview'", False),
    ("pom.xml", "<project/>", False),
    ("README.md", "--enable-preview", False),
])
def test_flag_follows_the_build_files(tmp_path, name, text, expected):
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True, capture_output=True)
    assert java_preview.prelude(tmp_path) == (java_preview.PRELUDE if expected else "")
