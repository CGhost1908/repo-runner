"""Fix #549-#554: hicbir calistirma kurali tutmayan deponun kapsam disi oldugunu depodan kanitlayan kurallar.

Yalniz komutsuz biten ve `unknown` kalacak sonuca, butun calistirma kurallarindan SONRA uygulanir: komutu olan bir
repo bu kurallarla kapsam disina dusemez. Her kural (etiket, kanit notu) ya da None dondurur.
"""
import ast
import json
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services.stack_info import (
    REPO_SKIP_DIRS, StackInfo, dockerfile_serves, iter_repo_files, read_text_any,
)

Reason = Optional[tuple[str, str]]
_PY_PACKAGING = ("pyproject.toml", "setup.py", "setup.cfg")
_PY_FRAMEWORKS = {"generic_python", "streamlit", "gradio", "flask", "django", "fastapi"}
_CODE = (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".astro", ".html", ".htm", ".php", ".go",
         ".rs", ".rb", ".java", ".kt", ".kts", ".scala", ".sc", ".groovy", ".clj", ".cljs", ".cs", ".fs", ".vb", ".razor",
         ".cshtml", ".ex", ".exs", ".erl", ".hs", ".elm", ".lua", ".pl", ".pm", ".r", ".jl", ".dart", ".swift", ".m",
         ".c", ".cc", ".cpp", ".h", ".hpp", ".zig", ".nim", ".cr", ".ml", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".sql",
         ".ipynb", ".wasm", ".jar", ".hbs", ".ejs", ".liquid", ".jinja", ".j2", ".tf", ".coffee", ".rmd", ".qmd", ".d")
_BUILD_FILES = ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "Makefile",
                "Procfile", "package.json", "Gemfile", "_config.yml", "mkdocs.yml", "book.toml", "hugo.toml",
                "config.toml", "index.html", "SUMMARY.md", "antora.yml", "shard.yml", "deno.json", "conf.py")


def _setup_call(repo_dir: Path) -> dict[str, ast.expr]:
    """setup.py'deki `setup(...)` anahtar sozcukleri."""
    try:
        tree = ast.parse(read_text_any(repo_dir / "setup.py"))
    except (OSError, SyntaxError, ValueError):
        return {}
    for node in ast.walk(tree):
        name = getattr(node.func, "attr", getattr(node.func, "id", "")) if isinstance(node, ast.Call) else ""
        if name == "setup":
            return {k.arg: k.value for k in node.keywords if k.arg}
    return {}


def python_package(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #549: yayimlanan Python paketi. Sunucu baslatmayan Dockerfile (yalniz test imaji) karari degistirmez."""
    if info.framework not in _PY_FRAMEWORKS or dockerfile_serves(repo_dir):
        return None
    if not any((repo_dir / f).is_file() for f in _PY_PACKAGING):
        return None
    from backend.services.detector import _python_framework_extension
    if _python_framework_extension(repo_dir):  # streamlit-extras, streamlit-authenticator, djangorestframework-gis
        return "library", "library: web çatısı eklentisi olan Python paketi; sunucu giriş noktası yok — Fix #549"
    managers = [p for p in repo_dir.glob("*/manage.py")]
    if managers and all(p.parent.name in ("tests", "test") for p in managers) and any(repo_dir.glob("*/apps.py")):
        return "library", ("library: yeniden kullanılabilir Django uygulaması; manage.py yalnız tests/ altındaki "
                           "geliştirme projesinde — Fix #549")
    return None


def python_cli(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #550: setup.py konsol betigi bildiriyor, bagimliliklarinda web catisi yok. `keywords`/`classifiers`
    icindeki "flask", "django" sozcukleri bagimlilik sayilmaz (zappa); sunucu baslatmayan Dockerfile da engel degildir."""
    if info.framework != "generic_python" or dockerfile_serves(repo_dir):
        return None
    from backend.services.detector import StackDetector
    call = _setup_call(repo_dir)
    entry_points = ast.unparse(call["entry_points"]) if "entry_points" in call else ""
    pyproject = repo_dir / "pyproject.toml"
    toml = read_text_any(pyproject) if pyproject.is_file() else ""
    if "console_scripts" not in entry_points and not re.search(r"^\[(?:project|tool\.poetry)\.scripts\]", toml, re.M):
        return None
    deps = StackDetector._pyproject_deps_text(pyproject) if toml else ""
    if "install_requires" in call:
        deps += " " + ast.unparse(call["install_requires"]).lower()
    for name in ("requirements.txt", "Pipfile"):
        deps += " " + read_text_any(repo_dir / name).lower() if (repo_dir / name).is_file() else ""
    if any(re.search(rf"(?:^|[\"'\s]){d}\b", deps) for d in StackDetector.PY_WEB_DEPS):
        return None
    return "cli", "cli: Python konsol betiği var, bağımlılıklarda web çatısı yok — Fix #550"


def no_source_code(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #551: depoda program kaynagi, sayfa ya da yapilandirilmis belge sitesi yok (profil README'si, Markdown kitap)."""
    if info.framework != "unknown" or any((repo_dir / f).exists() for f in _BUILD_FILES):
        return None
    if not any(p.is_file() and p.name.lower().startswith("readme") for p in repo_dir.iterdir()):
        return None  # bos ya da yarim inmis klasor hakkinda karar verilmez
    skip = REPO_SKIP_DIRS - {"docs", "tests", "dist", "build", "bin"} | {".github"}
    if any(not _not_an_app(p, repo_dir) for p in iter_repo_files(repo_dir, _CODE, skip_dirs=frozenset(skip))):
        return None
    return "no_web_entry", "no_web_entry: depoda program kaynağı ya da web sayfası yok (yalnız metin/görsel) — Fix #551"


def _not_an_app(path: Path, repo_dir: Path) -> bool:
    """Arama motoru dogrulama dosyasi (`google<kod>.html`) ve belge ureten yardimci betik (kok `tools/`, `scripts/`
    altinda, sunucu acmiyor: liberusoftware/documentation) uygulama kaynagi degildir."""
    if re.fullmatch(r"google[0-9a-f]{12,}\.html", path.name):
        return True
    top = path.relative_to(repo_dir).parts[0].lower()
    if top not in ("tools", "scripts") or path.suffix not in (".py", ".sh", ".js", ".mjs", ".ps1", ".bat"):
        return False
    return not re.search(r"http\.server|\bserve\b|\blisten\(|flask|fastapi|django|uvicorn|streamlit|gradio|express",
                         read_text_any(path)[:200_000], re.I)


def _profile_repo(repo_dir: Path) -> bool:
    """GitHub profil deposu: uzak adreste sahip adi ile depo adi ayni (ahmershahdev/ahmershahdev)."""
    config = repo_dir / ".git" / "config"
    text = read_text_any(config) if config.is_file() else ""
    if any(p.suffix not in (".html", ".htm", ".sh") for p in iter_repo_files(repo_dir, _CODE)):
        return False  # ayni adli kurulusun gercek projesi (grafana/grafana) profil sayilmaz
    m = re.search(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?\s*$", text, re.M)
    return bool(m) and m.group(1).lower() == m.group(2).lower()


def published_modules_only(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #552: kokte proje yok, alt projelerin hepsi yayimlanan kitaplik (sveltekit-i18n/parsers, tx7do/kratos-transport:
    50+ go.mod) ya da kok `build.sbt` yayin ayarli bir Scala kitapligi (scalatra)."""
    if info.framework != "unknown":
        return None
    if (repo_dir / "build.sbt").is_file():
        text = " ".join(read_text_any(f) for f in (*repo_dir.glob("*.sbt"), *repo_dir.glob("project/*.sbt")))
        served = re.search(r"enablePlugins\([^)]*(?:PlayScala|PlayJava|PlayService|JettyPlugin|TomcatPlugin|SbtWar"
                           r"|JavaAppPackaging|JavaServerAppPackaging)", text)
        if re.search(r"\bpublishTo\b|sbt-ci-release|sbt-sonatype", text) and not served:
            return "library", "library: build.sbt Maven'e yayımlanan Scala kitaplığı; sunucu eklentisi yok — Fix #552"
        return None
    return _all_library_packages(repo_dir) or _all_library_go_modules(repo_dir)


def _all_library_packages(repo_dir: Path) -> Reason:
    from backend.services.detector import StackDetector
    packages = [p.parent for p in sorted(repo_dir.glob("*/package.json")) if not _is_private(p)]
    if len(packages) < 2 or any(repo_dir.glob("*/*/package.json")):
        return None
    if not all(StackDetector().analyze(d, 0).framework == "library" for d in packages):
        return None
    return "library", f"library: kökte proje yok; {len(packages)} alt klasörün hepsi yayımlanan npm kitaplığı — Fix #552"


def _is_private(package: Path) -> bool:
    try:
        return bool(json.loads(read_text_any(package)).get("private"))
    except (ValueError, AttributeError, OSError):
        return False


def _all_library_go_modules(repo_dir: Path) -> Reason:
    """Modul kokunde `package main` olmayan en az uc go.mod; ornek sunucular yalniz modullerin kendi cmd/ klasorunde."""
    modules = [p.parent for pattern in ("*/go.mod", "*/*/go.mod") for p in repo_dir.glob(pattern)]
    if len(modules) < 3:
        return None
    for module in modules:
        sources = [read_text_any(f) for f in module.glob("*.go") if not f.name.endswith("_test.go")]
        if any(re.search(r"^package\s+main\b", t, re.M) for t in sources):
            return None
    return "library", f"library: kökte modül yok; {len(modules)} alt Go modülünün hepsi kitaplık paketi — Fix #552"


_ENTRY_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".jsx")
_SERVER_CALL = re.compile(r"\.listen\s*\(|\bcreateServer\s*\(|\bnew\s+(?:http|https|net)\.Server\b|\bserve\s*\(")
_RELATIVE_IMPORT = re.compile(r"""(?:from|import|require\s*\()\s*['"](\.{1,2}/[^'"]+)['"]""")
_SCAN_LIMIT = 400


def _strip_comments(text: str) -> str:
    """Satir/blok yorumlarini atar (JSDoc ornegindeki `app.listen(3000)` sunucu sayilmaz); `://` bir adres olarak kalir."""
    return re.sub(r"(?<![:\w])//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))


def _resolve_module(base: Path, spec: str) -> Optional[Path]:
    target = (base / spec).resolve()
    stem = target.with_suffix("") if target.suffix in _ENTRY_EXTS else target
    for cand in (target, *(stem.with_suffix(e) for e in _ENTRY_EXTS), *(target / f"index{e}" for e in _ENTRY_EXTS)):
        if cand.is_file():
            return cand
    return None


def _entry_source(repo_dir: Path, main: str) -> Optional[Path]:
    """`main` dosyasi (varsa) ya da derleme klasoru atilmis kaynak karsiligi (dist/index.js -> src/index.ts)."""
    rel = Path(main.strip().removeprefix("./"))
    if (repo_dir / rel).is_file() and rel.suffix in _ENTRY_EXTS:
        return repo_dir / rel
    if len(rel.parts) < 2:
        return None
    stem = Path(*rel.with_suffix("").parts[1:]).as_posix()
    return next((f for root in ("src", "lib", "source") if (f := _resolve_module(repo_dir / root, stem))), None)


def _serves_http(entry: Path) -> bool:
    """Giris kaynagi ve goreli iceri aktardiklari (en cok `_SCAN_LIMIT` dosya) hicbir yerde sunucu acmiyor mu."""
    seen, queue = set(), [entry]
    while queue and len(seen) < _SCAN_LIMIT:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        text = _strip_comments(read_text_any(path)[:300_000])
        if _SERVER_CALL.search(text):
            return True
        queue += [m for spec in _RELATIVE_IMPORT.findall(text) if (m := _resolve_module(path.parent, spec))]
    return not seen or len(seen) >= _SCAN_LIMIT


def node_library_start(repo_dir: Path, package_json: Path) -> Reason:
    """Fix #872: kok `start` betigi paketin kendi `main` dosyasini calistiriyor, ama o dosya (ve goreli iceri aktardiklari)
    sunucu acmiyor: paket `exports`/`main` ile dagitilan kitaplik/ara katman; derleme biter, sunucu hic baslamaz, surec 0
    ile cikar. Calisan sunucu kodu gorulurse (listen/createServer), baska bir betik (dev/serve) varsa ya da `main` `start`
    ile ayni dosya degilse kural tutmaz."""
    try:
        data = json.loads(read_text_any(package_json))
    except (ValueError, OSError):
        return None
    scripts = data.get("scripts") if isinstance(data, dict) else None
    main = data.get("main") if isinstance(data, dict) else None
    if not isinstance(scripts, dict) or not isinstance(main, str) or not main.strip() or not data.get("exports"):
        return None
    if any(k in scripts for k in ("dev", "serve", "server", "develop", "preview", "start:dev", "start:prod")):
        return None
    m = re.fullmatch(r"node\s+(?:--\S+\s+)*(\S+)", str(scripts.get("start", "")).strip())
    if not m or m.group(1).removeprefix("./") != main.strip().removeprefix("./"):
        return None
    entry = _entry_source(repo_dir, main)
    if entry is None or _serves_http(entry):
        return None
    return "library", (f"library: `start` = `node {main}` paketin dışa aktardığı `main`/`exports` dosyası; "
                       f"{entry.relative_to(repo_dir).as_posix()} ve içe aktardıkları sunucu açmıyor — Fix #872")


def launcher_or_collection(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #553: calistirilacak uygulama bu depoda degil ya da tek bir uygulama yok."""
    if info.framework != "unknown":
        return None
    if _profile_repo(repo_dir):
        return "no_web_entry", "no_web_entry: GitHub profil deposu (sahip adı = depo adı); uygulama yok — Fix #553"
    if (repo_dir / "pinokio.js").is_file() and (repo_dir / "install.js").is_file():
        return "no_web_entry", "no_web_entry: Pinokio başlatıcısı; uygulama kodu kurulumda başka depodan iner — Fix #553"
    electron = _only_electron_package(repo_dir)
    if electron:
        return "desktop", f"desktop: tek uygulama paketi Electron ({electron}) — Fix #553"
    chapters = [d for d in repo_dir.iterdir() if d.is_dir() and re.fullmatch(r"(?:chapter|ch|bolum|lesson)[-_ ]?\d+\w*",
                                                                             d.name.lower())]
    if len(chapters) >= 3:
        return "no_web_entry", f"no_web_entry: {len(chapters)} bölümlük kitap/ders örnekleri; tek bir uygulama yok — Fix #553"
    gitmodules = repo_dir / ".gitmodules"
    count = len(re.findall(r"^\s*path\s*=", read_text_any(gitmodules), re.M)) if gitmodules.is_file() else 0
    if count >= 3:
        return "no_web_entry", f"no_web_entry: {count} bağımsız projeyi git alt modülü olarak toplayan depo — Fix #553"
    return None


def no_start_script(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #553: Node paketlerinin hicbirinde (kok ve iki seviye) calistirma ya da derleme betigi yok; Fix #158 dinleyen
    sunucu dosyasi da bulamadi (loophalt/seo-agent-tools: `test`, `typecheck`; sayfalar baska bir sitenin kaynagi)."""
    if info.framework != "node" or not any((repo_dir / p).is_file() for p in ("README.md", "readme.md", "README")):
        return None
    for package in (p for pattern in ("package.json", "*/package.json", "*/*/package.json") for p in repo_dir.glob(pattern)):
        try:
            scripts = json.loads(read_text_any(package)).get("scripts") or {}
        except (ValueError, AttributeError, OSError):
            return None
        if any(re.match(r"(?:dev|start|serve|server|preview|develop|build|watch|up|run)\b", str(k)) for k in scripts):
            return None
    return "no_web_entry", "no_web_entry: hiçbir package.json'da çalıştırma/derleme betiği yok — Fix #553"


def host_platform(repo_dir: Path, info: StackInfo) -> Reason:
    """Fix #554: tek kurulum yolu ana makinenin kendisi (root + systemd: e2ret/NOEMA-RNSGate-FULL `sudo bash install.sh`)
    ya da Kubernetes kumesi (shiroyk/crdt-editor: README yalniz minikube; uygulama servisleri compose'ta yok)."""
    if info.framework != "unknown":
        return None
    installer = repo_dir / "install.sh"
    text = read_text_any(installer) if installer.is_file() else ""
    units = any(repo_dir.glob("*.service")) or any(repo_dir.glob("systemd/*.service"))
    if units and "systemctl" in text and re.search(r"EUID|\bid -u\b|\bsudo\b", text):
        return "system_service", "system_service: kurulum root ve systemd istiyor (install.sh) — Fix #554"
    readme = next((read_text_any(repo_dir / n) for n in ("README.md", "readme.md") if (repo_dir / n).is_file()), "")
    manifests = any((repo_dir / d).is_dir() for d in ("k8s", "kubernetes", "manifests", "helm"))
    if manifests and re.search(r"\bminikube\b|\bkubectl apply\b", readme) and not _compose_builds(repo_dir):
        return "kubernetes", "kubernetes: README'deki tek kurulum yolu Kubernetes kümesi (minikube/kubectl) — Fix #554"
    return None


def _compose_builds(repo_dir: Path) -> bool:
    return any(re.search(r"^\s+build\s*:", read_text_any(f), re.M)
               for pattern in ("docker-compose*.y*ml", "compose*.y*ml") for f in repo_dir.glob(pattern))


def _only_electron_package(repo_dir: Path) -> str:
    from backend.services.detector_node import _is_electron_package_json
    packages = [p for pattern in ("*/package.json", "*/*/package.json") for p in repo_dir.glob(pattern)
                if "node_modules" not in p.parts]
    if len(packages) != 1 or not _is_electron_package_json(packages[0]):
        return ""
    return packages[0].parent.relative_to(repo_dir).as_posix()


SCOPE_RULES: tuple[Callable[[Path, StackInfo], Reason], ...] = (
    python_package, python_cli, published_modules_only, launcher_or_collection,
    no_start_script, host_platform, no_source_code)


def out_of_scope(repo_dir: Path, info: StackInfo) -> Optional[StackInfo]:
    reason = next((r for rule in SCOPE_RULES if (r := rule(repo_dir, info))), None)
    if reason is None:
        return None
    return StackInfo(framework=reason[0], is_standard=True, install_command=None, run_command=None,
                     has_dockerfile=info.has_dockerfile, detected_files=[*(info.detected_files or []), reason[1]],
                     services=[], env_vars=[])
