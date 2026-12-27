"""Fix #787: cok dosyali derleme/yorumlama agirlikli depolarda kaynak, Windows baglama noktasi yerine Docker biriminde durur.

Olcum (OregonDigital/OD2 `app/`, 200 dosya <= 64 KB, ruby:3.2.2, 2026-12-26): okuma bagli 1366 ms / kapsayici ici 9 ms, stat 829 / 16,
50 dosya yazma 315 / 4. geoserver/geoserver-cloud 57 dakikada 33/44 modul derledi, islemci %6: bekleyen dosya erisimiydi.
Dosyalari tek tek tasimak da yavas (arsiv 100 sn'de bitmedi); git deposu birkac buyuk dosya oldugundan ayni commit kapsayicida
klonlanir: geoserver-cloud, alt modulu ile 21.608 dosya 15,6 sn (ag yok; alt modul nesneleri de yerel `.git/modules`tan).
Repo Runner'in hazirladigi (izlenmeyen/degisen) dosyalar her baslatmada kopyalanir. Birim adlidir: yeniden denemelerde derleme
ciktisi kalir; commit degistiyse bosaltilir; omru build_volumes ile ayni (`rr_cache_`).
Kural yalniz Maven/Gradle/Rails/PHP/.NET/Go kapsayici komutunda ve en az MIN_FILES izlenen dosyada calisir; LFS, commit'siz klasor,
gorulmeyen komut bicimi ya da cok fazla hazirlanmis dosyada komut AYNEN kalir.
Fix #847 (euanwm/OpenWeightlifting 89178f3): Go da dahil. `//go:embed` binlerce CSV okurken bagli klasor `cannot allocate
memory` verdi. Servis alt klasordeyse (`<repo>/backend:/app`) depo REPO_DIR'e klonlanir, /app o alt klasore baglanir.
Fix #848 (ayni repo): 22.301 CSV'yi #690 kokteki `event_data`dan `backend/event_data`ya kopyalamisti; git izlemedigi icin
sayima girmiyordu. Izlenen bir kok klasorun birebir kopyasi olan hazirlik klasoru birimde `cp` ile yeniden uretilir.
Fix #940 (letsrevel/revel-backend 3a9c62f): `pip install .` paketi `build/lib`, `build/bdist` ve wheel olarak uc kez yazar; 3695
dosyada yalniz bu adim 13+ dk surdu (islemci %14). `-e .` ve `-r` dosya kopyalamaz, kapsam disi.
Bedel: calisirken klasorde yapilan degisiklik uygulamaya yansimaz (gunluge yazilir).
"""
import re
from pathlib import Path

from backend.services import build_volumes
from backend.services.symlink_clone import _SAFE, _git

SOURCE = "/rr-src"
REPO_DIR = "/rr-repo"
MIN_FILES = 1000
MAX_PREPARED = 200
_TOOL = re.compile(r"\bmvnw?\b|\bgradlew?\b|\brails\b|\bartisan\b|\btestbench\b|\bcomposer (?:install|run)\b|\bdotnet (?:run|build|watch|restore)\b"
                   r"|\bgo (?:run|build)\b|\bpip install \.(?=[\s;&|)[]|$)")
_GENERATED = {"node_modules", "tmp", "log", "vendor", ".bundle", ".git", "coverage", "target", "build", "bin", "obj", ".gradle", "logs",
              ".next", ".nuxt", ".svelte-kit", ".turbo"}
_SUBMODULE_PATH = re.compile(r"^\s*path\s*=\s*(\S+)\s*$", re.M)
NOTE = ("[INFO] Kaynak ({count} dosya) kapsayıcının kendi diskine kopyalanıyor; bağlı klasör bu boyutta çok yavaş (Fix #787). "
        "Çalışırken klasörde yapılan değişiklikler uygulamaya yansımaz. / Copying the source into the container's own disk.")


def _prepared(repo_dir: Path, tracked: set[str], submodules: list[str]) -> list[str]:
    paths = [*_git(repo_dir, "ls-files", "-z", "-o"), *_git(repo_dir, "ls-files", "-z", "-m")]
    return [p for p in dict.fromkeys(paths)
            if (p in tracked or not _GENERATED & set(p.split("/"))) and not any(p == s or p.startswith(f"{s}/") for s in submodules)
            and (repo_dir / p).is_file() and not (repo_dir / p).is_symlink()]


def _root_copies(prepared: list[str], tracked: set[str], sub: str) -> dict[str, int]:
    """Fix #848: `<sub>/<ad>` hazirlik klasoru izlenen kok `<ad>`in kopyasiysa {ad: dosya sayisi}."""
    groups: dict[str, list[str]] = {}
    for path in prepared:
        name, _, rest = path.removeprefix(f"{sub}/").partition("/")
        if path.startswith(f"{sub}/") and rest and path not in tracked:
            groups.setdefault(name, []).append(f"{name}/{rest}")
    return {name: len(files) for name, files in groups.items() if tracked.issuperset(files)}


def _submodules(repo_dir: Path) -> list[str]:
    """Yerelde gercekten alinmis alt moduller (`.git/modules` + dolu klasor)."""
    listing = repo_dir / ".gitmodules"
    if not listing.is_file() or not (repo_dir / ".git" / "modules").is_dir():
        return []
    paths = _SUBMODULE_PATH.findall(listing.read_text(encoding="utf-8", errors="ignore"))
    return [p for p in paths if _SAFE.match(p) and ".." not in p.split("/") and (repo_dir / p / ".git").exists()]


def _copy_script(head: str, submodules: list[str], prepared: list[str], dest: str) -> str:
    clone = f"git clone -q {SOURCE} {dest}"
    if submodules:
        fallback = " && ".join(f"mkdir -p {s} && cp -r {SOURCE}/{s}/. {s}/" for s in submodules)
        clone += (f" && cp -r {SOURCE}/.git/modules {dest}/.git/modules && cd {dest} && for c in $(find .git/modules -name config); do "
                  "git config -f $c core.autocrlf false; git config -f $c core.filemode true; git config -f $c --unset core.symlinks; done; "
                  f"git submodule update -q --init --recursive --no-fetch --force || {{ {fallback}; }}")
    script = ("{ command -v git > /dev/null || { apt-get update && apt-get install -y --no-install-recommends git; } || apk add --no-cache git; }"
              f" && git config --global --add safe.directory '*' && {{ [ \"$(git -C {dest} rev-parse HEAD 2>/dev/null)\" = {head} ] || "
              f"{{ find {dest} -mindepth 1 -delete; {clone}; }}; }}")
    if prepared:
        script += f" && cd {SOURCE} && tar cf - {' '.join(prepared)} | tar xf - -C {dest}"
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
        sub = Path(host).resolve().relative_to(repo_dir.resolve()).as_posix()
        sub = "" if sub == "." else sub
        attributes = repo_dir / ".gitattributes"
        if attributes.is_file() and "filter=lfs" in attributes.read_text(encoding="utf-8", errors="ignore"):
            return cmd, ""
    except (OSError, ValueError):  # ValueError: baglanan klasor deponun disinda
        return cmd, ""
    if sub and (not _SAFE.match(sub) or sub.startswith("/")):
        return cmd, ""
    tracked = _git(repo_dir, "ls-files", "-z")
    head = "".join(_git(repo_dir, "rev-parse", "HEAD")).strip()
    if len(tracked) < MIN_FILES or not re.fullmatch(r"[0-9a-f]{40}", head):
        return cmd, ""
    submodules = _submodules(repo_dir)
    prepared = _prepared(repo_dir, set(tracked), submodules)
    copies = _root_copies(prepared, set(tracked), sub) if sub else {}
    count = sum(p.startswith(f"{sub}/") for p in tracked) + sum(copies.values()) if sub else len(tracked)
    prepared = [p for p in prepared if not any(p.startswith(f"{sub}/{name}/") for name in copies)]
    if count < MIN_FILES or not all(_SAFE.match(name) and not name.startswith("-") for name in copies):
        return cmd, ""
    if len(prepared) > MAX_PREPARED or not all(_SAFE.match(p) and not p.startswith("-") for p in prepared):
        return cmd, ""
    volume = build_volumes.named(repo_dir, "src").split(":", 1)[0]
    out = [*inner]
    out[out.index("-w") + 1] = "/"  # birim bosaltilirken calisma klasoru silinmesin
    dest = REPO_DIR if sub else "/app"
    out[mounts[0]] = f"{repo_dir.as_posix() if sub else host}:{SOURCE}:ro"
    out[mounts[0] + 1:mounts[0] + 1] = ["-v", f"{volume}:{dest}"]
    duplicate = "".join(f" && rm -rf {dest}/{sub}/{name} && cp -r {dest}/{name} {dest}/{sub}/{name}" for name in copies)
    enter = f"{{ rmdir /app 2>/dev/null; ln -sfn {REPO_DIR}/{sub} /app; }} && cd {REPO_DIR}/{sub}{workdir[len('/app'):]}" if sub else f"cd {workdir}"
    out[-1] = f"{_copy_script(head, submodules, prepared, dest)}{duplicate} && {enter} && {{ {inner[-1]}; }}"
    return out, NOTE.format(count=count)
