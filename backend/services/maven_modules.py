"""Cok modullu Maven deposunda calistirilacak modulu secer; calisacak bir sey yoksa kutuphane der (Fix #421).

Kok pom `<packaging>pom</packaging>` + `<modules>` ise `spring-boot:run` / `exec:java` kokte hicbir zaman uygulama
baslatmaz: hedef once kok pom'da kosar ("Unable to find a suitable main class"). Kokteki `package` ise gerekmeyen
modulleri de derler (rajadilipkolli/...-series-v2: baska bir servisin jOOQ uretimi Docker soketi istedigi icin durdu).

- `select_module`: @SpringBootApplication tasiyan moduller arasindan ada, web bagimliligina ve dis servis ihtiyacina gore
  biri secilir; yalniz o modul ve bagimliliklari derlenir (`-pl X -am`), uygulama o modulde baslatilir.
- `library_reason`: hicbir modul sunucu/uygulama eklentisi, war paketi ya da mainClass bildirmiyorsa depo kutuphanedir
  (Gradle'daki Fix #242'nin Maven karsiligi).
"""
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from backend.services.stack_info import read_text_any

_MAX_MODULES = 300
_MAX_SOURCES = 3000
_MAX_BYTES = 400_000
_SAFE_PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)*")
# Urunun kendisi olmayan moduller: test, ornek, arac, belge
_NOT_PRODUCT = frozenset({"test", "tests", "e2e", "it", "its", "integration", "example", "examples", "sample", "samples", "demo",
                          "demos", "benchmark", "benchmarks", "tool", "tools", "docs", "documentation", "archetype", "archetypes", "image", "images"})
_APP_NAMES = frozenset({"server", "app", "application", "api", "web", "webapp", "standalone", "main", "backend", "boot",
                        "bootstrap", "start", "starter", "launcher"})
_PLATFORM_NAMES = frozenset({"config", "configuration", "gateway", "registry", "discovery", "eureka", "naming", "admin",
                             "monitor", "monitoring", "executor", "worker", "agent", "job", "batch", "cli"})
_RUN_PLUGINS = re.compile(r"^(?:spring-boot|quarkus|micronaut|jetty|jetty-ee\d+|tomcat\d*|cargo-maven\d*|liberty|wildfly|payara-micro|"
                          r"payara|helidon|vertx|wildfly-jar|appassembler|jib|javafx)-(?:maven-)?plugin$|^helidon-cli-maven-plugin$")
_APP_PACKAGING = frozenset({"war", "ear", "hpi", "quarkus", "native-image"})
_SPRING_APP = re.compile(r"^\s*@(?:org\.springframework\.boot\.autoconfigure\.)?(?:SpringBootApplication|EnableAutoConfiguration)\b", re.M)
_JAVA_MAIN = re.compile(r"\bstatic\s+(?:final\s+)?void\s+main\s*\(|^\s*fun\s+main\s*\(|\bvoid\s+main\s*\(\s*(?:String|\))", re.M)
_COMMENT = re.compile(r"^\s*/\*.*?\*/|^\s*//[^\n]*", re.S | re.M)  # belge ornegindeki `main` sayilmaz (turismo)
_WEB_DEP = re.compile(r"starter-(?:web|webmvc|webflux|jersey|graphql|undertow|jetty|tomcat)\b|spring-cloud-(?:config-server|starter-gateway)")
# Depo icinden karsilanamayan ya da ek sunucu isteyen bagimliliklar secimi geriletir
_NEEDS = ((re.compile(r"starter-(?:security-)?oauth2-client"), 6), (re.compile(r"starter-(?:amqp|kafka)|spring-kafka"), 2),
          (re.compile(r"<artifactId>testcontainers-jooq-codegen-maven-plugin"), 20))
_LOOPBACK_DB = re.compile(r"(?:jdbc|r2dbc):(?:pool:)?(?:postgresql|mysql|mariadb)://(?:localhost|127\.0\.0\.1)[:/]")
_ANY_DB_URL = re.compile(r"\b(?:jdbc|r2dbc):\w+")
_LOCAL_PROFILES = ("local", "dev")
_OTHER_LANGS = ("scala", "groovy", "clojure")  # `main` taramasi bu dilleri okumaz; karar verilmez
_PUBLISH = re.compile(r"central-publishing-maven-plugin|nexus-staging-maven-plugin|<distributionManagement>")


@dataclass(frozen=True)
class Module:
    path: str       # repo-goreli dizin; kok icin ""
    pom: str
    root: ET.Element


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _child(el: Optional[ET.Element], *names: str) -> Optional[ET.Element]:
    for name in names:
        el = next((c for c in el if _tag(c) == name), None) if el is not None else None
    return el


def _items(el: ET.Element, *names: str) -> list[ET.Element]:
    found = _child(el, *names)
    return list(found) if found is not None else []


def _text(el: Optional[ET.Element]) -> str:
    return (el.text or "").strip() if el is not None else ""


def _load(pom: Path) -> Optional[tuple[str, ET.Element]]:
    try:
        if pom.stat().st_size > _MAX_BYTES:
            return None
        text = read_text_any(pom)
        if "<!DOCTYPE" in text or "<!ENTITY" in text:  # guvenilmeyen XML: varlik acilimi yok
            return None
        return text, ET.fromstring(text.strip())
    except (OSError, ET.ParseError, ValueError):
        return None


def modules(repo_dir: Path) -> list[Module]:
    """Kok pom + `<modules>` zinciri (profil modulleri haric), depo disina cikan yollar atlanir. Okunamazsa []."""
    base = repo_dir.resolve()
    queue, seen, out = [""], set(), []
    while queue and len(out) < _MAX_MODULES:
        rel = queue.pop(0)
        if rel in seen:
            continue
        seen.add(rel)
        loaded = _load(base / rel / "pom.xml")
        if loaded is None:
            if not rel:
                return []
            continue
        out.append(Module(rel, *loaded))
        for item in _items(loaded[1], "modules"):
            try:
                target = (base / rel / _text(item)).resolve()
                child = (target.parent if target.name == "pom.xml" else target).relative_to(base).as_posix()
            except (ValueError, OSError):
                continue
            if child != "." and _SAFE_PATH.fullmatch(child):
                queue.append(child)
    return out


def _tokens(path: str) -> list[str]:
    return [t for t in re.split(r"[/._-]+", path.lower()) if t]


def _is_product(path: str) -> bool:
    return not _NOT_PRODUCT.intersection(_tokens(path))


def _packaging(m: Module) -> str:
    return _text(_child(m.root, "packaging")) or "jar"


def _is_aggregator(mods: list[Module]) -> bool:
    return bool(mods) and _packaging(mods[0]) == "pom" and len(mods) > 1


def _sources(module_dir: Path) -> Iterator[str]:
    seen = 0
    for lang in ("java", "kotlin"):
        for root, dirs, files in os.walk(module_dir / "src" / "main" / lang, followlinks=False):
            dirs.sort()
            for name in sorted(files):
                if not name.endswith((".java", ".kt")):
                    continue
                seen += 1
                if seen > _MAX_SOURCES:
                    return
                try:
                    yield read_text_any(Path(root) / name)
                except OSError:
                    continue


def _score(m: Module, repo_name: str) -> int:
    last = _tokens(m.path.rsplit("/", 1)[-1])
    score = -5 if _PLATFORM_NAMES.intersection(last) else 3 * bool(_APP_NAMES.intersection(last))
    score += 2 * (set(last) <= set(_tokens(repo_name))) + 2 * bool(_WEB_DEP.search(m.pom))
    return score - sum(cost for pattern, cost in _NEEDS if pattern.search(m.pom))


def select_module(repo_dir: Path) -> Optional[str]:
    """Kok toplayici pom ise baslatilacak Spring Boot modulunun yolu; tek modullu depoda ya da aday yoksa None."""
    mods = modules(repo_dir)
    if not _is_aggregator(mods):
        return None
    apps = [m for m in mods[1:] if _packaging(m) in ("jar", "war") and _is_product(m.path)
            and any(_SPRING_APP.search(text) for text in _sources(repo_dir / m.path))]
    if not apps:
        return None
    return max(apps, key=lambda m: _score(m, repo_dir.name)).path  # esitlikte pom sirasindaki ilk modul


def _config_text(folder: Path, stem: str) -> str:
    return "\n".join(read_text_any(f) for ext in ("properties", "yml", "yaml") if (f := folder / f"{stem}.{ext}").is_file())


def local_profile(module_dir: Path) -> Optional[str]:
    """Ana yapilandirma veritabani adresi vermiyor, `application-local|dev` yerel bir adres veriyorsa o profil."""
    folder = module_dir / "src" / "main" / "resources"
    if _ANY_DB_URL.search(_config_text(folder, "application")):
        return None
    return next((p for p in _LOCAL_PROFILES if _LOOPBACK_DB.search(_config_text(folder, f"application-{p}"))), None)


def run_goal(repo_dir: Path) -> str:
    """Eklenti hicbir pom'da gecmiyorsa `spring-boot:` kisaltmasi cozulemez; tam koordinat verilir."""
    declared = any("spring-boot-maven-plugin" in m.pom for m in modules(repo_dir))
    return "spring-boot:run" if declared else "org.springframework.boot:spring-boot-maven-plugin:run"


def module_note(module: str, profile: Optional[str]) -> str:
    return (f"Fix #421: çok modüllü Maven; yalnız `{module}` modülü ve bağımlılıkları derlenip başlatılır"
            + (f", yerel veritabanı adresini veren `{profile}` profiliyle" if profile else ""))


def _declares_run(m: Module) -> bool:
    """Uygulama bildirimi: war/ear, sunucu eklentisi ya da mainClass. Derleme evresine bagli exec eklentisi (kod uretimi) sayilmaz."""
    if _packaging(m) in _APP_PACKAGING or any("mainclass" in _tag(p).lower() or _tag(p) in ("start-class", "main.class")
                                              for p in _items(m.root, "properties")):
        return True
    for plugin in _items(m.root, "build", "plugins"):
        name = _text(_child(plugin, "artifactId"))
        if _RUN_PLUGINS.match(name):
            return True
        phases = [_text(e) for e in plugin.iter() if _tag(e) == "phase"]
        if name == "exec-maven-plugin" and phases and "none" not in phases:
            continue
        if any(_tag(e).lower() == "mainclass" or _tag(e) == "Main-Class" for e in plugin.iter()):
            return True
    return False


def library_reason(repo_dir: Path) -> Optional[str]:
    """Hicbir urun modulu calistirilabilir bir uygulama bildirmiyorsa gerekce, aksi halde None.

    Bildirim yoksa bile kaynakta `main` varsa karar ancak depo Maven Central'a yayimlanan bir toplayici ise verilir
    (citrusframework/citrus: test cercevesi; `main`'ler komut satiri yardimcilari)."""
    mods = modules(repo_dir)
    if not mods:
        return None
    product = [m for m in mods if _is_product(m.path)]
    if any(_declares_run(m) or any((repo_dir / m.path / "src" / "main" / d).is_dir() for d in _OTHER_LANGS) for m in product):
        return None
    published = _is_aggregator(mods) and _PUBLISH.search(mods[0].pom)
    if not published and any(_JAVA_MAIN.search(_COMMENT.sub("", t)) for m in product for t in _sources(repo_dir / m.path)):
        return None
    if any(_SPRING_APP.search(t) for m in product for t in _sources(repo_dir / m.path)):
        return None
    return ("library: Maven modüllerinde uygulama bildirimi yok (Spring Boot/Quarkus/Jetty vb. eklentisi, war paketi, mainClass); "
            "çalıştırılacak sunucu yok — Fix #421")
