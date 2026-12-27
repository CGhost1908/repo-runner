"""Fix #802: Gradle derlemesi test, kapsam ve stil denetimi kosmaz; `build`e bagli gorevler kalir (hononeko/miru)."""
from backend.services import polyglot


def test_gradle_install_skips_verification_tasks(tmp_path):
    (tmp_path / "build.gradle.kts").write_text('plugins { id("org.jetbrains.kotlinx.kover") }\n', encoding="utf-8")
    plan = polyglot._plan(tmp_path, 8301)
    assert plan["framework"] == "java_gradle"
    assert plan["install"].endswith(" build -x test -x check")
