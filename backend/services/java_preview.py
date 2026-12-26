"""Fix #841: Java onizleme ozelligiyle derlenen sinif, calisirken de `--enable-preview` ister.

Kanit (geoserver/geoserver-cloud 4ba15d7): derleme `BUILD SUCCESS`, ardindan `spring-boot:run` ile acilan surec
`UnsupportedClassVersionError: Preview features are not enabled for org/geoserver/cloud/simplejndi/JNDIInitializer`. pom.xml
`<enablePreview>true` diyor, bayrak yalniz deponun kendi Dockerfile'inda ve `.mvn/jvm.config`te (Maven'in kendisi) var.
Kural: izlenen bir Maven/Gradle dosyasi onizlemeyi aciyorsa kapsayicidaki butun JVM'ler bayragi JAVA_TOOL_OPTIONS ile alir.
Bayrak onizleme kullanmayan siniflari etkilemez.
"""
import re
from pathlib import Path

from backend.services.symlink_clone import _git

PRELUDE = 'export JAVA_TOOL_OPTIONS=--enable-preview'
NOTE = "Proje Java önizleme özellikleriyle derleniyor; çalıştırırken de açıldı (--enable-preview, Fix #841)"
_COMMENT = re.compile(r"<!--.*?-->|/\*.*?\*/|^\s*//[^\n]*", re.S | re.M)
_ENABLED = re.compile(r"<enablePreview>\s*true\s*</enablePreview>|--enable-preview|\benablePreview\s*(?:=|\.set\()\s*true")


def prelude(repo_dir: Path) -> str:
    """Kapsayici betiginin basina eklenecek satir; proje onizleme kullanmiyorsa bos."""
    files = _git(repo_dir, "grep", "-l", "-z", "-I", "-E", "enable-preview|enablePreview", "--",
                 "pom.xml", "*/pom.xml", "*.gradle", "*.gradle.kts")
    for name in files:
        try:
            text = (repo_dir / name).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if _ENABLED.search(_COMMENT.sub("", text)):
            return PRELUDE
    return ""
