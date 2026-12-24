"""Maven derlemesinin konteynerdeki hazirligi (Fix #420): `mvnw` butunluk denetimi icin `unzip`.

`mvnw` (only-script 3.3.x) `unzip` komutu yoksa `-bin.zip` yerine `-bin.tar.gz` indirir, ama maven-wrapper.properties'teki
`distributionSha256Sum` degeri zip'e aittir. Resmi JDK/Maven imajlarinda `unzip` yoktur; dogru dosya inse bile denetim
"Failed to validate Maven distribution SHA-256 ... might be compromised" ile durur (ghosthack/turismo,
ChoMinGi/langfuse-otel-java: repodaki ozet Maven Central'daki zip'in ozetiyle birebir ayni). Denetim KAPATILMAZ:
konteynere `unzip` kurulur, betik ozetin ait oldugu zip'i indirir.
"""
import re
from pathlib import Path

from backend.services.stack_info import read_text_any

WRAPPER_PROPERTIES = ".mvn/wrapper/maven-wrapper.properties"
_ZIP_URL = re.compile(r"^\s*distributionUrl\s*=\s*\S+\.zip\s*$", re.M)
_SHA256 = re.compile(r"^\s*distributionSha256Sum\s*=\s*[0-9a-fA-F]{64}\s*$", re.M)
_TAR_FALLBACK = re.compile(r"command -v unzip.*?\.tar\.gz", re.S)
# Fix #422: `-q` derlemeyi tamamen sessiz yapiyordu, saglik beklemesi ilerlemeyi goremeyip kesiyordu. Hedef satirlari
# yazilir, dosya basina indirme satirlari susturulur (`-ntp` yerine ozellik: eski mvnw surumleri de tanir).
BUILD_FLAGS = "-B -DskipTests -Dorg.slf4j.simpleLogger.log.org.apache.maven.cli.transfer.Slf4jMavenTransferListener=warn"
UNZIP_PRELUDE = ("(apt-get update && apt-get install -y --no-install-recommends unzip"
                 " || echo 'UYARI: unzip kurulamadi, derlemeye devam ediliyor')")
UNZIP_NOTE = "Fix #420: maven-wrapper özeti zip dosyasına ait; mvnw zip'i indirsin diye konteynere unzip kurulur"


def mvnw_needs_unzip(repo_dir: Path) -> bool:
    """`mvnw` ozetli zip dagitimini unzip'siz ortamda tar.gz'ye ceviriyorsa True."""
    script, props = repo_dir / "mvnw", repo_dir / WRAPPER_PROPERTIES
    if not script.is_file() or not props.is_file():
        return False
    try:
        text = read_text_any(props)
        return bool(_ZIP_URL.search(text) and _SHA256.search(text) and _TAR_FALLBACK.search(read_text_any(script)))
    except OSError:
        return False


def with_unzip(repo_dir: Path, extras: dict) -> dict:
    """Maven planinin ek alanlarina ({docker_pre, note}) unzip adimini one ekler; gerekmiyorsa `extras` aynen doner."""
    if not mvnw_needs_unzip(repo_dir):
        return extras
    pre, note = extras.get("docker_pre"), extras.get("note")
    return {**extras, "docker_pre": f"{UNZIP_PRELUDE}; {pre}" if pre else UNZIP_PRELUDE,
            "note": f"{UNZIP_NOTE} | {note}" if note else UNZIP_NOTE}
