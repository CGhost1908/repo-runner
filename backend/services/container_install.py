"""Fix #682: kapsayicida SESSIZ suren paket kurulumunu surec listesinden (`docker top`) tanir.

Imza: OpenLightingProject/open-fixture-library (751ecea): `node:26` icinde `npm install` uyarilardan sonra hic satir yazmadi,
989 sn'de kesildi. build_progress yalniz gunluk satirina bakiyordu.
Kural: kabuklar disindaki HER surec bir kurulum araci ya da onun cocugu ise kurulum suruyor demektir. Baska bir surec
(sunucu, derleme betigi) varsa ya da liste okunamazsa False: bekleme eski sinirinda kalir. Kabuk satiri sayilmaz, cunku
`sh -c "npm install && npm start"` metni arac adini kurulum bittikten sonra da tasir.
Fix #784 (euanwm/OpenWeightlifting 658a627): `go mod download && go run .` hicbir satir yazmaz; imaj 25 sn'de indi, sonraki 880 sn
sessiz gecti ve kosu kesildi. Go indirmesi/derlemesi de sayilir; `go run`in derledigi ikili (`/tmp/go-build*/.../exe/`) basladiysa sayilmaz.
Fix #792 (liberusoftware/project-real-estate 658a627): her `php artisan` hazirlik komutu bagli klasorde ~40 sn sessiz surdu. Sunucudan
once kosan tek seferlik artisan komutlari, apt ve PHP eklentisi derlemesi de sayilir; `serve`, `queue:work` ve taninmayan komut sayilmaz.
"""
import re
import subprocess

TOP_TIMEOUT_S = 10.0
_SHELL = re.compile(r"^(?:timeout \d+ )?(?:\S*/)?(?:sh|bash|ash|dash|tini|docker-init|dumb-init)(?:\s|$)")
_RUNTIME = r"^(?:\S*/)?(?:(?:node|nodejs|bun|python[\d.]*|ruby[\d.]*|php[\d.]*)(?:\s+-\S+)*\s+)?"
_TOOL = re.compile(
    _RUNTIME + r"(?:\S*/)?(?:"
    r"(?:npm|pnpm|yarn|bun)(?:-cli)?(?:\.c?js)?\s+(?:-\S+\s+)*(?:install|ci|i)\b|yarn(?:\.js)?\s*$|"
    r"(?:pip[\d.]*|uv\s+pip|uv|poetry)\s+(?:-\S+\s+)*(?:install|sync)\b|"
    r"go\s+(?:mod\s+(?:download|tidy)|build|run|install)\b|"
    r"(?:bundle|bundler|composer(?:\.phar)?)\s+(?:-\S+\s+)*(?:install|update)\b)")
_PREPARE = re.compile(
    r"^(?:\S*/)?php[\d.]*\s+(?:-\S+\s+)*(?:\S*/)?artisan\s+(?:migrate|db:|key:generate|config:|cache:|route:|view:|event:|optimize|"
    r"package:discover|storage:link|vendor:publish|filament:(?:upgrade|assets))|"
    r"^(?:\S*/)?(?:apt-get|apt|dpkg)\s|"
    r"^(?:(?:\S*/)?(?:ba)?sh\s+)?\S*/(?:install-php-extensions|docker-php-ext-(?:install|configure))\b")
_GO_APP = re.compile(r"^\S*/go-build\d+/\S*exe/")
_JAVA_BUILD = re.compile(r"^(?:\S*/)?java\s.*(?:plexus\.classworlds\.launcher\.Launcher|GradleWrapperMain|GradleMain|GradleDaemon)\b")
_JAVA_RUN = re.compile(r"\s\S*(?:bootRun|:run|:dev|:start|exec:java|jettyRun)\b|\srun(?:\s|$)")


def _rows(output: str) -> list[tuple[str, str, str]]:
    """(pid, ust pid, komut) satirlari; ust pid sutunu yoksa bos. Baslik taninmazsa []."""
    lines = [l for l in output.splitlines() if l.strip()]
    header = lines[0].split() if lines else []
    if "PID" not in header or header[-1] not in ("CMD", "COMMAND"):
        return []
    pid, ppid = header.index("PID"), header.index("PPID") if "PPID" in header else None
    cells = [l.split(None, len(header) - 1) for l in lines[1:]]
    return [(c[pid], c[ppid] if ppid is not None else "", c[-1].strip()) for c in cells if len(c) == len(header)]


def _is_tool(command: str) -> bool:
    command = re.sub(r"\s-m\s+(?=pip\b)", " ", command)
    return bool(_TOOL.match(command) or _PREPARE.match(command)) or bool(_JAVA_BUILD.match(command) and not _JAVA_RUN.search(command))


def installing(output: str) -> bool:
    """`docker top` ciktisina gore kapsayicida yalniz paket kurulumu mu suruyor?"""
    rows = _rows(output)
    family = {pid for pid, _, command in rows if _is_tool(command)}
    if not family or any(_GO_APP.match(command) for _, _, command in rows):
        return False
    while grown := {pid for pid, parent, _ in rows if parent in family} - family:
        family |= grown
    return all(pid in family or _SHELL.match(command) for pid, _, command in rows)


def probe(container: str) -> bool:
    """Docker yanit vermezse ya da kapsayici yoksa False."""
    try:
        done = subprocess.run(["docker", "top", container], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              check=False, stdin=subprocess.DEVNULL, timeout=TOP_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and installing(done.stdout or "")
