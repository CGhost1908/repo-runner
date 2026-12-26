"""Fix #787: cok dosyali derleme/yorumlama agirlikli depolarda kaynak, Windows baglama noktasi yerine Docker biriminde durur.

Olcum (OregonDigital/OD2 `app/`, 200 dosya <= 64 KB, ruby:3.2.2, 2026-12-26): okuma bagli 1366 ms / kapsayici ici 9 ms, stat 829 / 16,
50 dosya yazma 315 / 4. geoserver/geoserver-cloud 57 dakikada 33/44 modul derledi, islemci %6: bekleyen dosya erisimiydi.
Dosyalari tek tek tasimak da yavas (arsiv 100 sn'de bitmedi); git deposu birkac buyuk dosya oldugundan ayni commit kapsayicida
klonlanir: geoserver-cloud, alt modulu ile 21.608 dosya 15,6 sn (ag yok; alt modul nesneleri de yerel `.git/modules`tan).
Repo Runner'in hazirladigi (izlenmeyen/degisen) dosyalar her baslatmada kopyalanir. Birim adlidir: yeniden denemelerde derleme
ciktisi kalir; commit degistiyse bosaltilir; omru build_volumes ile ayni (`rr_cache_`).
Kural yalniz Maven/Gradle/Rails/PHP/.NET kapsayici komutunda ve en az MIN_FILES izlenen dosyada calisir; LFS, commit'siz klasor,
gorulmeyen komut bicimi ya da cok fazla hazirlanmis dosyada komut AYNEN kalir.
Bedel: calisirken klasorde yapilan degisiklik uygulamaya yansimaz (gunluge yazilir).
"""
import re
from pathlib import Path

from backend.services import build_volumes
from backend.services.symlink_clone import _SAFE, _git

SOURCE = "/rr-src"
MIN_FILES = 1000
MAX_PREPARED = 200
_TOOL = re.compile(r"\bmvnw?\b|\bgradlew?\b|\brails\b|\bartisan\b|\btestbench\b|\bcomposer (?:install|run)\b|\bdotnet (?:run|build|watch|restore)\b")
_GENERATED = {"node_modules", "tmp", "log", "vendor", ".bundle", ".git", "coverage", "target", "build", "bin", "obj", ".gradle", "logs"}
_SUBMODULE_PATH = re.compile(r"^\s*path\s*=\s*(\S+)\s*$", re.M)
NOTE = ("[INFO] Kaynak ({count} dosya) kapsayıcının kendi diskine kopyalanıyor; bağlı klasör bu boyutta çok yavaş (Fix #787). "
        "Çalışırken klasörde yapılan değişiklikler uygulamaya yansımaz. / Copying the source into the container's own disk.")


def _prepared(repo_dir: Path, tracked: set[str], submodules: list[str]) -> list[str]:
    paths = [*_git(repo_dir, "ls-files", "-z", "-o"), *_git(repo_dir, "ls-files", "-z", "-m")]
    return [p for p in dict.fromkeys(paths)
            if (p in tracked or not _GENERATED & set(p.split("/"))) and not any(p == s or p.startswith(f"{s}/") for s in submodules)
            and (repo_dir / p).is_file() and not (repo_dir / p).is_symlink()]


def _submodules(repo_dir: Path) -> list[str]:
    """Yerelde gercekten alinmis alt moduller (`.git/modules` + dolu klasor)."""
    listing = repo_dir / ".gitmodules"
    if not listing.is_file() or not (repo_dir / ".git" / "modules").is_dir():
        return []
    paths = _SUBMODULE_PATH.findall(listing.read_text(encoding="utf-8", errors="ignore"))
    return [p for p in paths if _SAFE.match(p) and ".." not in p.split("/") and (repo_dir / p / ".git").exists()]


def _copy_script(head: str, submodules: list[str], prepared: list[str]) -> str:
    clone = f"git clone -q {SOURCE} /app"
    if submodules:
        fallback = " && ".join(f"mkdir -p {s} && cp -r {SOURCE}/{s}/. {s}/" for s in submodules)
        clone += (f" && cp -r {SOURCE}/.git/modules /app/.git/modules && cd /app && for c in $(find .git/modules -name config); do "
                  "git config -f $c core.autocrlf false; git config -f $c core.filemode true; git config -f $c --unset core.symlinks; done; "
                  f"git submodule update -q --init --recursive --no-fetch --force || {{ {fallback}; }}")
    script = ("{ command -v git > /dev/null || { apt-get update && apt-get install -y --no-install-recommends git; } || apk add --no-cache git; }"
              f" && git config --global --add safe.directory '*' && {{ [ \"$(git -C /app rev-parse HEAD 2>/dev/null)\" = {head} ] || "
              f"{{ find /app -mindepth 1 -delete; {clone}; }}; }}")
    if prepared:
        script += f" && cd {SOURCE} && tar cf - {' '.join(prepared)} | tar xf - -C /app"
    return script


def rewrite(cmd: list[str], repo_dir: Path) -> tuple[list[str], str]:
    """(komut, gunluk satiri). Kural uymuyorsa (cmd, '')."""
    if len(cmd) < 6 or cmd[0] != "docker" or cmd[-3:-1] != ["sh", "-c"] or not _TOOL.search(cmd[-1]):
        return cmd, ""
    inner = build_volumes.without_app_volumes(cmd)  # /app'in tamami birimde; icindeki ayri birimler klonu engeller
    mounts = [i + 1 for i, arg in enumerate(inner[:-1]) if arg == "-v" and inner[i + 1].endswith(":/app")]
    if len(mounts) != 1 or "-w" not in inner:
        return cmd, ""
    host, workdir = inner[mounts[0]][:-len(":/app")], inner[inner.index("-w") + 1]
    if not _SAFE.match(workdir) or not (workdir == "/app" or workdir.startswith("/app/")):
        return cmd, ""
    try:
        if Path(host).resolve() != repo_dir.resolve():
            return cmd, ""
        attributes = repo_dir / ".gitattributes"
        if attributes.is_file() and "filter=lfs" in attributes.read_text(encoding="utf-8", errors="ignore"):
            return cmd, ""
    except OSError:
        return cmd, ""
    tracked = _git(repo_dir, "ls-files", "-z")
    head = "".join(_git(repo_dir, "rev-parse", "HEAD")).strip()
    if len(tracked) < MIN_FILES or not re.fullmatch(r"[0-9a-f]{40}", head):
        return cmd, ""
    submodules = _submodules(repo_dir)
    prepared = _prepared(repo_dir, set(tracked), submodules)
    if len(prepared) > MAX_PREPARED or not all(_SAFE.match(p) and not p.startswith("-") for p in prepared):
        return cmd, ""
    volume = build_volumes.named(repo_dir, "src").split(":", 1)[0]
    out = [*inner]
    out[out.index("-w") + 1] = "/"  # birim bosaltilirken calisma klasoru silinmesin
    out[mounts[0]] = f"{host}:{SOURCE}:ro"
    out[mounts[0] + 1:mounts[0] + 1] = ["-v", f"{volume}:/app"]
    out[-1] = f"{_copy_script(head, submodules, prepared)} && cd {workdir} && {{ {inner[-1]}; }}"
    return out, NOTE.format(count=len(tracked))
