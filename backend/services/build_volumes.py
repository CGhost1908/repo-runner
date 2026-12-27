"""Fix #762: kapsayicida derleme ciktisi Windows baglama noktasi yerine adli Docker biriminde durur.

Olcum (#760, ayni npm kurulumu): baglama noktasi 165/181 sn, birim 23/24 sn. Rust `target/` ayni klasore binlerce kucuk dosya
yazar (AsterYggdrasil 2700 sn'de bitmedi). Hiz kazanci Rust'ta ayrica olculmedi.
Neden anonim degil: `--rm` anonim birimi siler; bellek yetersizligi (#578), eksik ortam (#441), yan servis gibi yeniden denemeler
derlenmis paketlerin kalmasina dayanir. Ad, klasorun tam yolundan turer: ayni depoda sabit, depolar arasinda ayri.
Omur: durdurma istegi, hicbir kapsayicinin kullanmadigi `rr_cache_` birimlerini siler; yarida kalan kosununki de boylece toplanir.
"""
import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Collection, Iterable, Optional

from backend.services.stack_info import iter_repo_files, read_text_any

logger = logging.getLogger(__name__)

PREFIX = "rr_cache_"
_NAME = re.compile(rf"\b{PREFIX}[a-z0-9_]+")
_INSIDE_APP = re.compile(r"^(?:[A-Za-z0-9_.-]+:)?/app/[^:]+$")


def named(repo_dir: Path, rel: str) -> str:
    """`docker run -v` degeri: /app/<rel> icin bu depoya ozgu adli birim."""
    root = hashlib.sha256(repo_dir.resolve().as_posix().lower().encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^a-z0-9]+", "_", rel.lower()).strip("_")
    if len(slug) > 40:  # Fix #882: kesilen ad `X/bin` ile `X/obj`yi ayni birime bagliyordu
        slug = f"{slug[:31]}_{hashlib.sha256(rel.encode('utf-8')).hexdigest()[:8]}"
    return f"{PREFIX}{root}_{slug}:/app/{rel}"


def cargo_target(repo_dir: Path) -> tuple:
    """`target/` yoksa, bossa ya da cargo'nun kendi ciktisiysa (CACHEDIR.TAG) birim; kaynak klasoruyse ()."""
    target = repo_dir / "target"
    try:
        if target.exists() and not (target / "CACHEDIR.TAG").is_file() and (not target.is_dir() or any(target.iterdir())):
            return ()
    except OSError:
        return ()
    return (named(repo_dir, "target"),)


def ruby_gems(repo_dir: Path, image: str) -> tuple:
    """Fix #912 (manyfold3d/manyfold fa14d29): eksik kutuphane yuzunden yinelenen kapsayici 337 gem'i her seferinde (3 kez)
    bastan kuruyordu. Resmi ruby imaji GEM_HOME'u surumsuz /usr/local/bundle'a koyar; imaj adda durur ki yerel uzantilar karismasin."""
    if not image.startswith("ruby:"):
        return ()
    return (f"{named(repo_dir, f'gems {image}').split(':', 1)[0]}:/usr/local/bundle",)


def without_app_volumes(cmd: list[str]) -> list[str]:
    """/app icine baglanan birimler olmadan ayni komut: konteynerde `git clone ... /app` bos klasor ister (Fix #530/#539)."""
    out, skip = [], False
    for i, arg in enumerate(cmd):
        if skip:
            skip = False
        elif arg == "-v" and i + 1 < len(cmd) and _INSIDE_APP.match(cmd[i + 1]):
            skip = True
        else:
            out.append(arg)
    return out


def _docker(args: list[str]) -> str:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=40, check=False).stdout or ""
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("derleme birimi temizligi: docker %s basarisiz: %s", args[0], exc)
        return ""


def names_in(cmd: list[str]) -> set[str]:
    return {name for arg in cmd for name in _NAME.findall(arg)}


def discard(keep: Collection[str]) -> None:
    """Kullanilmayan `rr_cache_` birimlerini siler; suren kosularin (iki deneme arasinda bos gorunebilir) birimleri kalir."""
    listed = _docker(["volume", "ls", "-q", "--filter", "dangling=true", "--filter", f"name={PREFIX}"]).split()
    unused = [name for name in listed if name.startswith(PREFIX) and name not in keep]
    if unused:
        _docker(["volume", "rm", *unused])


# --- Fix #763/#764 ---------------------------------------------------------------------------------------------------------
# Go (/go/pkg, /root/.cache), pip (site-packages), Maven (/root/.m2) ve NuGet zaten kapsayicinin
# kendi diskine yazar; Composer vendor'i #150'de. Baglama noktasinda kalanlar asagida.
MAX_VOLUMES = 40
_NODE_TOOL = re.compile(r"\b(?:npm|pnpm|yarn|bun)\b")
_NODE_INSTALL = re.compile(r"\b(?:npm|pnpm|yarn|bun) (?:ci|install|i)\b(?! -g)|\bnodejs npm\b")
_CD = re.compile(r"\bcd '?([\w./-]+)'? &&")
_LOCKS = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "npm-shrinkwrap.json")
_SAFE_REL = re.compile(r"^[A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)*$")
_MAX_NODE_DIRS = 8


_GRADLE_DELETES = re.compile(r"dependsOn\W[^\n]*\bclean\b|\bdelete\W[^\n]*\bbuild(?:Dir|Directory)\b")


def _replaceable(repo_dir: Path, rel: str) -> bool:
    """Birim /app/<rel>'i gizleyebilir: klasor yok, bos ya da git'in izledigi hicbir dosyasi yok."""
    folder = repo_dir / rel
    try:
        if not folder.exists() or (folder.is_dir() and not any(folder.iterdir())):
            return True
        listed = subprocess.run(["git", "-C", str(repo_dir), "ls-files", "--", rel], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    known = listed.returncode == 0 or folder.name == "node_modules"  # git'siz klasorde yalniz node_modules kesin uretilmistir
    return folder.is_dir() and known and not listed.stdout.strip()


def _outputs(repo_dir: Path, rels: list[str]) -> tuple:
    """Cok modullu depoda sinir asilirsa hic birim yok: komut satiri sismesin, davranis tek bicim kalsin."""
    rels = sorted({r for r in rels if _SAFE_REL.match(r)})
    if len(rels) > MAX_VOLUMES:
        return ()
    return tuple(named(repo_dir, r) for r in rels if _replaceable(repo_dir, r))


def _module_dirs(repo_dir: Path, exts: tuple[str, ...], name: str, deletes_output: re.Pattern) -> Optional[list[str]]:
    """Derleme dosyasi tasiyan klasorler ('' kok); derleme kendi cikti klasorunu siliyorsa None (bagli birim silinemez)."""
    files = [f for f in iter_repo_files(repo_dir, exts) if f.name.startswith(name)]
    if any(deletes_output.search(read_text_any(f)) for f in files):
        return None
    return sorted({"" if f.parent == repo_dir else f.parent.relative_to(repo_dir).as_posix() + "/" for f in files})


def maven(repo_dir: Path) -> tuple:
    dirs = _module_dirs(repo_dir, (".xml",), "pom.xml", re.compile(r"maven-clean-plugin"))
    return _outputs(repo_dir, [f"{d}target" for d in dirs or []])


def gradle(repo_dir: Path) -> tuple:
    dirs = _module_dirs(repo_dir, (".gradle", ".gradle.kts"), "", _GRADLE_DELETES)
    return _outputs(repo_dir, [".gradle", *(f"{d}build" for d in dirs or [])])


def dotnet(repo_dir: Path, projects: Iterable[Path]) -> tuple:
    """Projenin ve referanslarinin bin/obj'si; Windows'taki derlemenin obj/project.assets.json'i da kapsayiciya karismaz."""
    root = repo_dir.resolve()
    parents = [p.parent.relative_to(root).as_posix() for p in projects]
    return _outputs(repo_dir, [f"{'' if d == '.' else d + '/'}{out}" for d in parents for out in ("bin", "obj")])


_BUILD_FILES = (".csproj", ".fsproj", ".props", ".targets", ".gradle", ".kts", ".sh")
_INSTALLS_WHEN_MISSING = re.compile(r"!\s*Exists\([^\n]*node_modules|!\s*-[de]\s+[^\s\]]*node_modules", re.IGNORECASE)


def _installs_when_missing(repo_dir: Path) -> bool:
    """Fix #882 (iqasport/referee_hub 957d778): `<Yarn Command="install" Condition="!Exists('node_modules')"/>`. Bagli bos
    birim klasoru var gosterir, kurulum atlanir (`webpack` yok, cikis 127)."""
    return any(_INSTALLS_WHEN_MISSING.search(read_text_any(f)) for f in iter_repo_files(repo_dir, _BUILD_FILES))


def node_modules(repo_dir: Path, script: str) -> tuple[tuple, tuple]:
    """Node disi kapsayicinin ara npm adimi: (birimler, ortam). Betik npm'i hic anmiyorsa bos."""
    if not _NODE_TOOL.search(script):
        return (), ()
    locks = {f.parent for f in iter_repo_files(repo_dir, (".json", ".yaml", ".lock")) if f.name in _LOCKS}
    named_dirs = {repo_dir / m for m in _CD.findall(script) if _SAFE_REL.match(m) and ".." not in m.split("/")}
    dirs = sorted((d.relative_to(repo_dir).as_posix() for d in locks | named_dirs if (d / "package.json").is_file()),
                  key=lambda d: (d.count("/"), d))[:_MAX_NODE_DIRS]
    rels = ["node_modules" if d == "." else f"{d}/node_modules" for d in dirs]
    if not _NODE_INSTALL.search(script):  # kurulum yoksa hazir moduller gizlenmez
        if _installs_when_missing(repo_dir):
            return (), ()
        rels = [r for r in rels if not (repo_dir / r).exists() or not any((repo_dir / r).iterdir())]
    volumes = _outputs(repo_dir, rels)
    pnpm = "pnpm" in script and len(volumes) == 1  # pnpm deposu da baglama noktasina yazilmasin (#760)
    store = volumes[0].split(":", 1)[1] + "/.rr-pnpm-store" if pnpm else ""
    return volumes, tuple(f"{name}={store}" for name in ("npm_config_store_dir", "pnpm_config_store_dir") if store)
