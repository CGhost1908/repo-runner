"""Fix #813: Gradle derlemesi bellek yetmedigi icin oldurulduyse ayni komut paralelsiz bir kez surdurulur (Rust'ta #578).

Kanit (hononeko/miru 38e81f0): `Gradle build daemon disappeared unexpectedly (it may have been killed or may have crashed)`;
depo `org.gradle.parallel=true` ve 2 GB'lik yigin istiyor, Kotlin ayrica ikinci bir surec acar. Biten isler derleme
birimlerinde (#762) kaldigindan tekrarlanmaz. Ayarlar kapsayicinin kullanici dosyasina yazilir (gradle_memory, Fix #830).
"""
import re
from typing import Optional

from backend.services.gradle_memory import CALM_PRELUDE

RETRY_KEY = "gradle_memory_retry"
_KILLED = re.compile(r"Gradle build daemon disappeared unexpectedly|Expiring Daemon because JVM heap space is exhausted"
                     r"|Kotlin compile daemon.*(?:disappeared|OutOfMemory)|insufficient memory for the Java Runtime Environment")
_GRADLE = re.compile(r"\bgradlew?\b")
_SHELL = re.compile(r'\bsh -c "')


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    command = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not command.startswith("docker run ") or not _GRADLE.search(command) or CALM_PRELUDE in command \
            or not _SHELL.search(command):
        return None
    if not any(_KILLED.search(str(line)) for line in lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None, "run_command": _SHELL.sub(lambda m: f"{m.group(0)}{CALM_PRELUDE}; ", command, count=1)}
