"""Fix #830: Gradle'in istedigi bellek kapsayici sinirina sigmiyorsa derleme bastan hafif ayarla baslar.

Kanit (hononeko/miru 6da2257): `org.gradle.jvmargs=-Xmx2g -XX:MaxMetaspaceSize=768m`, `org.gradle.parallel=true`. Kotlin derleyicisi ayni
ayarla ikinci bir surec acar: 2 x 2816 MB > 4147 MB (#804 siniri). Kapsayici 35 dk 4,04/4,05 GB'ta takildi; cekirdek sureci
oldurmedigi icin #813 de devreye giremedi. Hafif ayar: is paralelligi yok, Kotlin Gradle'in kendi surecinde derler; yigin tek
basina sinirin payini asiyorsa kisilir. Ayar kapsayicinin `~/.gradle/gradle.properties` dosyasina yazilir (belgelenen oncelik: proje
dosyasinin ustundedir); depo dosyalari degismez. `-e ORG_GRADLE_PROJECT_kotlin...` kullanilmaz: `sh` noktali adlari gecirmeyebilir.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.container_memory import RESERVED_MB
from backend.services.stack_info import iter_repo_files, read_text_any

_MB = 1024 * 1024
DEFAULT_HEAP_MB, DEFAULT_METASPACE_MB = 512, 384  # Gradle'in jvmargs verilmediginde kullandigi degerler
HEAP_SHARE = 0.6  # tek surecin yiginina ayrilabilecek pay; kalan metaspace, uygulama ve derleyici alt surecleri icin
_CALM = ("org.gradle.parallel=false", "org.gradle.workers.max=1", "kotlin.compiler.execution.strategy=in-process")
_JVMARGS = re.compile(r"^\s*org\.gradle\.jvmargs\s*[=:]\s*(.+)$", re.M)
_SIZE = r"(\d+)\s*([kKmMgG])"
NOTE = "Fix #830: Gradle/Kotlin'in istediği bellek kapsayıcı sınırına sığmıyor; paralelsiz ve tek süreçte derleniyor"


def _megabytes(text: str, flag: str, default: int) -> int:
    found = re.search(re.escape(flag) + _SIZE, text)
    if not found:
        return default
    size, unit = int(found.group(1)), found.group(2).lower()
    return {"k": size // 1024, "m": size, "g": size * 1024}[unit]


def write_properties(lines) -> str:
    """Kabuk parcasi: satirlari kapsayicidaki kullanici ayarina ekler."""
    body = "; ".join(f"echo '{line}'" for line in lines)
    return f"mkdir -p ~/.gradle && {{ {body}; }} >> ~/.gradle/gradle.properties"


CALM_PRELUDE = write_properties(_CALM)


def prelude(repo_dir: Path, engine_bytes: Optional[int]) -> str:
    """Bellek yetmeyecekse ayari yazan kabuk parcasi; yetiyorsa ya da motorun bellegi bilinmiyorsa ''."""
    limit = (engine_bytes or 0) // _MB - RESERVED_MB
    if limit <= 0:
        return ""
    properties = repo_dir / "gradle.properties"
    found = _JVMARGS.search(read_text_any(properties)) if properties.is_file() else None
    args = found.group(1).strip() if found else ""
    heap = _megabytes(args, "-Xmx", DEFAULT_HEAP_MB)
    metaspace = _megabytes(args, "-XX:MaxMetaspaceSize=", DEFAULT_METASPACE_MB)
    kotlin = any("src/main" in f.as_posix() or "src/jvmMain" in f.as_posix() for f in iter_repo_files(repo_dir, (".kt",)))
    if (heap + metaspace) * (2 if kotlin else 1) <= limit:
        return ""
    most = int(limit * HEAP_SHARE)
    return write_properties((*_CALM, f"org.gradle.jvmargs=-Xmx{most}m -XX:MaxMetaspaceSize={DEFAULT_METASPACE_MB * 2}m")) if heap > most else CALM_PRELUDE
