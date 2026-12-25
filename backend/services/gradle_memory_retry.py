"""Fix #813: Gradle derlemesi bellek yetmedigi icin oldurulduyse ayni komut paralelsiz bir kez surdurulur (Rust'ta #578).

Kanit (hononeko/miru 38e81f0): `Gradle build daemon disappeared unexpectedly (it may have been killed or may have crashed)`;
depo `org.gradle.parallel=true` ve 2 GB'lik yigin istiyor, Kotlin ayrica ikinci bir surec acar. Biten isler derleme
birimlerinde (#762) kaldigindan tekrarlanmaz. Depo dosyalarina yazilmaz: ayarlar yalniz bu kosunun ortamindan gecer.
"""
import re
from typing import Optional

RETRY_KEY = "gradle_memory_retry"
_KILLED = re.compile(r"Gradle build daemon disappeared unexpectedly|Expiring Daemon because JVM heap space is exhausted"
                     r"|Kotlin compile daemon.*(?:disappeared|OutOfMemory)|insufficient memory for the Java Runtime Environment")
_GRADLE = re.compile(r"\bgradlew?\b")
CALM_ENV = ('-e GRADLE_OPTS="-Dorg.gradle.parallel=false -Dorg.gradle.workers.max=1" '
            "-e ORG_GRADLE_PROJECT_kotlin.compiler.execution.strategy=in-process ")


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    command = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not command.startswith("docker run ") or not _GRADLE.search(command) or "GRADLE_OPTS=" in command:
        return None
    if not any(_KILLED.search(str(line)) for line in lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None, "run_command": command.replace("docker run ", f"docker run {CALM_ENV}", 1)}
