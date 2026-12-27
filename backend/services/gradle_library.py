"""Fix #423: uygulama yalniz test/ornek projelerindeyse yayimlanan Gradle deposu kutuphanedir.

joinfaces/joinfaces Spring Boot baslaticilari yayimlar; `application` ve `org.springframework.boot` eklentileri yalniz
`test-projects/build.gradle` icinde uygulanir. Fix #242 build dosyalarinda gecen her `spring-boot` sozcugunu (bagimlilik,
buildSrc'deki eklenti bagimliligi) sunucu isareti saydigi icin `gradlew run` deneniyordu.
Dort kosulun hepsi gerekir; biri bile saglanmazsa karar verilmez:
eklenti test/ornek klasorunde uygulanmis, urun projelerinde hicbir uygulama eklentisi (ya da cozulemeyen `alias`) yok,
urun kaynaginda @SpringBootApplication yok, depo paket yayimliyor.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

_MAX_FILES = 400
_APPLIED = re.compile(
    r"""(?:\bid\s*\(?\s*|apply\s*\(?\s*plugin\s*[:=]\s*)['"](?:application|war|org\.springframework\.boot|io\.quarkus|"""
    r"""io\.micronaut\.[\w.]+|io\.ktor\.plugin|org\.gretty|com\.bmuschko\.tomcat[\w.]*)['"](?!\s*\)?(?:\s*version\s*\(?['"][^'"]*['"]\)?)?\s*apply\s*\(?false)"""
    r"""|^\s*application\s*\{|^\s*(?:application|war)\s*$|\balias\s*\(""", re.M)
_PUBLISHES = re.compile(r"maven-publish|jreleaser|maven-central|nexus.publish|vanniktech\.maven", re.I)
_DEMO_DIR = re.compile(r"(?:^|[-_.])(?:tests?|examples?|samples?|demos?|it|e2e|benchmarks?|playground)(?:$|[-_.])", re.I)
_SPRING_APP = re.compile(r"^\s*@SpringBootApplication\b", re.M)


def _is_demo(rel: Path) -> bool:
    return any(_DEMO_DIR.search(part) for part in rel.parts[:-1])


def test_projects_only_reason(repo_dir: Path) -> Optional[str]:
    demo_app, publishes = "", False
    for f in iter_repo_files(repo_dir, (".gradle", ".gradle.kts"), max_files=_MAX_FILES):
        rel, text = f.relative_to(repo_dir), read_text_any(f)
        publishes = publishes or bool(_PUBLISHES.search(text))
        if not _APPLIED.search(text):
            continue
        if not _is_demo(rel):
            return None
        demo_app = demo_app or rel.as_posix()
    if not demo_app or not publishes:
        return None
    for f in iter_repo_files(repo_dir, (".java", ".kt", ".groovy"), max_files=5000):
        rel = f.relative_to(repo_dir)
        if "test" not in rel.parts and not _is_demo(rel) and _SPRING_APP.search(read_text_any(f)):
            return None
    return (f"library: uygulama eklentisi yalnız test/örnek projesinde ({demo_app}) uygulanıyor, depo paket yayımlıyor; "
            "çalıştırılacak ürün sunucusu yok — Fix #423")
