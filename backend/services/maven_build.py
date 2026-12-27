"""Maven derlemesinin konteynerdeki hazirligi: `mvnw` icin `unzip` (Fix #420), alt modul bagimliliklari (Fix #426).

`mvnw` (only-script 3.3.x) `unzip` komutu yoksa `-bin.zip` yerine `-bin.tar.gz` indirir, ama maven-wrapper.properties'teki
`distributionSha256Sum` degeri zip'e aittir. Resmi JDK/Maven imajlarinda `unzip` yoktur; dogru dosya inse bile denetim
"Failed to validate Maven distribution SHA-256 ... might be compromised" ile durur (ghosthack/turismo,
ChoMinGi/langfuse-otel-java: repodaki ozet Maven Central'daki zip'in ozetiyle birebir ayni). Denetim KAPATILMAZ:
konteynere `unzip` kurulur, betik ozetin ait oldugu zip'i indirir.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

WRAPPER_PROPERTIES = ".mvn/wrapper/maven-wrapper.properties"
_ZIP_URL = re.compile(r"^\s*distributionUrl\s*=\s*\S+\.zip\s*$", re.M)
_SHA256 = re.compile(r"^\s*distributionSha256Sum\s*=\s*[0-9a-fA-F]{64}\s*$", re.M)
_TAR_FALLBACK = re.compile(r"command -v unzip.*?\.tar\.gz", re.S)
# Fix #422: `-q` derlemeyi tamamen sessiz yapiyordu, saglik beklemesi ilerlemeyi goremeyip kesiyordu. Hedef satirlari
# yazilir, dosya basina indirme satirlari susturulur (`-ntp` yerine ozellik: eski mvnw surumleri de tanir).
# Fix #788: `install` imaj uretme adimini da kosar (terrakube-io/terrakube ae91b90: spring-boot `build-image-no-fork`, jib);
# kapsayicida Docker yoktur ve uygulamayi calistirmak icin imaj gerekmez. Eklenti kullanilmiyorsa ozellikler etkisizdir.
# Fix #915: javadoc arsivi de uygulamayi calistirmak icin gerekmez (geoserver-cloud 9b083c7: ilk 13 modulde 82 sn).
_NO_IMAGE = "-Dspring-boot.build-image.skip=true -Djib.skip=true -Dmaven.javadoc.skip=true"
# Fix #842: failsafe 3.6 `-DskipTests`i dinlemez, tumlestirme testleri kosar ve Docker isteyip derlemeyi dusurur
# (rajadilipkolli/spring-boot-microservices-series-v2 658a627); belgelenen bayrak `skipITs`.
# Fix #910: Maven yanit vermeyen indirme baglantisini 30 dk bekler (geoserver-cloud fa14d29: 61/68'de 20+ dk dondu, sure sinirini
# asti). 60 sn veri gelmezse baglanti birakilir, Maven kendi yeniden denemesini yapar. Ilk ad Maven 3.9, ikincisi 3.10+ icindir.
_NO_STALL = "-Daether.connector.requestTimeout=60000 -Daether.transport.http.requestTimeout=60000"
BUILD_FLAGS = ("-B -DskipTests -DskipITs -Dorg.slf4j.simpleLogger.log.org.apache.maven.cli.transfer.Slf4jMavenTransferListener=warn "
               f"{_NO_IMAGE} {_NO_STALL}")
# Fix #914: deponun kendi `make deps` / betigi Maven'i bayraksiz cagirir (geoserver-cloud 9b083c7: orada 10 dk 37 sn dondu); ayni
# sure kapsayicidaki butun Maven'lere MAVEN_OPTS ile ulasir. Deponun `.mvn/jvm.config`i etkilenmez.
OPTS_PRELUDE = f'export MAVEN_OPTS="${{MAVEN_OPTS:-}} {_NO_STALL} -Dmaven.javadoc.skip=true"'
# Fix #796: `<version>${revision}</version>` olan cok modullu projede `install` ust POM'u degisken adiyla yazar; ayri kosan
# `spring-boot:run` kardes modulu cozemez (terrakube cbbe641: "terrakube-platform:pom:${revision} (absent)"). Maven'in belgedeki
# cozumu flatten eklentisidir; repo onu kullanmiyorsa ayni kosuda komut satirindan eklenir.
_CI_VERSION = re.compile(r"<version>[^<]*\$\{(?:revision|sha1|changelist)\}[^<]*</version>")
FLATTEN = ("org.codehaus.mojo:flatten-maven-plugin:1.6.0:flatten "
           "-Dflatten.mode=resolveCiFriendliesOnly -DupdatePomFile=true ")


def flatten_goal(repo_dir: Path) -> str:
    """Kok POM surumu CI degiskeniyse ve flatten eklentisi yoksa `install` oncesine eklenecek hedef; yoksa bos."""
    pom = repo_dir / "pom.xml"
    try:
        text = read_text_any(pom) if pom.is_file() else ""
    except OSError:
        return ""
    return FLATTEN if _CI_VERSION.search(text) and "flatten-maven-plugin" not in text else ""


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


# Fix #426: geoserver-cloud `3.1.0-CLOUD-SNAPSHOT` surumlerini hicbir Maven deposunda yayimlamaz; `geoserver_submodule/`
# kaynagindan deponun kendi `make deps` hedefi uretir ("GeoServer dependencies"). Hedef calismadan bagimlilik cozulemez.
_SUBMODULE_PATH = re.compile(r"^\s*path\s*=\s*([\w./-]+)\s*$", re.M)
_MAKE_VAR = re.compile(r"^([A-Za-z_]\w*)\s*[:?]?=\s*([\w./-]+)\s*$", re.M)
_MAKE_RULE = re.compile(r"^([\w-]+):(?!=)([^#\n]*)[^\n]*\n((?:\t[^\n]*(?:\n|\Z))*)", re.M)


def submodule_target(repo_dir: Path) -> Optional[str]:
    """Git alt modulunu `mvn install -f <alt modul>/...` ile kuran tek Makefile hedefi (ya da yalniz onlari toplayan hedef)."""
    modules, makefile = repo_dir / ".gitmodules", repo_dir / "Makefile"
    if not modules.is_file() or not makefile.is_file():
        return None
    paths = [p for p in _SUBMODULE_PATH.findall(read_text_any(modules)) if (repo_dir / p).is_dir()]
    text = read_text_any(makefile)
    for name, value in _MAKE_VAR.findall(text):
        text = text.replace(f"$({name})", value).replace(f"${{{name}}}", value)
    rules = [(name, deps.split(), recipe) for name, deps, recipe in _MAKE_RULE.findall(text + "\n")]
    installs = {name for name, _deps, recipe in rules
                if any(re.search(rf"\bmvnw?\b[^\n]*\binstall\b[^\n]*\s-f\s+(?:\./)?{re.escape(p)}/", recipe) for p in paths)}
    if len(installs) == 1:
        return next(iter(installs))
    groups = [name for name, deps, recipe in rules if installs and not recipe.strip() and set(deps) == installs]
    return groups[0] if len(groups) == 1 else None


def _submodule_extras(repo_dir: Path, extras: dict) -> dict:
    target = submodule_target(repo_dir)
    if not target:
        return extras
    step = (f"(apt-get update && apt-get install -y --no-install-recommends make git && make {target}"
            f" || echo 'UYARI: make {target} basarisiz, derlemeye devam ediliyor')")
    note = f"Fix #426: bağımlılıklar git alt modülünden üretiliyor; derlemeden önce deponun `make {target}` hedefi çalışır"
    return _merge(extras, step, note)


def _merge(extras: dict, step: str, note: str) -> dict:
    """Hazirlik adimini ve notu one ekleyen yeni sozluk."""
    return {**extras, "docker_pre": "; ".join(x for x in (step, extras.get("docker_pre")) if x),
            "note": " | ".join(x for x in (note, extras.get("note")) if x)}


def prepare(repo_dir: Path, extras: dict) -> dict:
    """Maven planinin ek alanlarina ({docker_pre, note}) gereken hazirliklari one ekler; gerekmiyorsa `extras` aynen doner."""
    out = _submodule_extras(repo_dir, extras)  # `make` hedefi mvnw kullanabilir: unzip ondan once kurulmali
    return _merge(out, UNZIP_PRELUDE, UNZIP_NOTE) if mvnw_needs_unzip(repo_dir) else out
