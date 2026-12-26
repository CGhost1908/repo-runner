"""Fix #813: bellekten oldurulen Gradle derlemesi paralelsiz bir kez surdurulur (hononeko/miru)."""
import inspect
import shlex

import pytest

from backend.services import gradle_memory_retry as rule

LOG = ["> Task :miru-app:compileKotlin", "Gradle build daemon disappeared unexpectedly (it may have been killed or may have crashed)"]
DOCKER = 'docker run --rm --name rr_miru_8301 -w /app eclipse-temurin:25 sh -c "./gradlew build -x test && ./gradlew run"'


def test_reruns_once_without_parallel_work():
    run = {}
    out = rule.plan_retry(run, LOG, {"run_command": DOCKER, "install_command": "x"})
    script = shlex.split(out["run_command"])[-1]
    assert "echo 'org.gradle.workers.max=1'" in script and "echo 'kotlin.compiler.execution.strategy=in-process'" in script
    assert script.endswith(">> ~/.gradle/gradle.properties; ./gradlew build -x test && ./gradlew run") and out["install_command"] is None
    assert rule.plan_retry(run, LOG, {"run_command": DOCKER}) is None


@pytest.mark.parametrize("lines, command", [
    (["BUILD FAILED in 9m 2s"], DOCKER),
    (LOG, "./gradlew run"),
    (LOG, "docker run --rm maven:3 mvn package"),
    (LOG, DOCKER.replace('sh -c "', 'sh -c "' + rule.CALM_PRELUDE + "; ")),
])
def test_other_cases_are_left_alone(lines, command):
    assert rule.plan_retry({}, lines, {"run_command": command}) is None


def test_rule_is_wired_into_the_retry_chain():
    from backend.api import routes
    assert "_try_gradle_memory_retry,  # Fix #813" in inspect.getsource(routes)
