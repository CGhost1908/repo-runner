"""Basarisiz bir denemenin gunluk kuyrugundan deterministik hata sinifi cikarir.

Siniflar duzenli ifadelerle, ozelden genele sirayla aranir; ilk eslesen sinif kazanir. Eslesme yoksa
asamaya gore genel bir sinif (or. "install_other") verilir. Siniflar duzeltme onceliginin belirlenmesi
ve tezdeki hata dagilimi tablolari icin kullanilir; yeni sinif eklendikce eski sonuclar yeniden
siniflandirilabilir (report.py her zaman gunluk kuyrugundan yeniden hesaplar).
"""
import re
from pathlib import Path
from typing import Optional

# (sinif, desen). Sira onemlidir: ortamsal ve ozel siniflar once gelir.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [(c, re.compile(p, re.IGNORECASE)) for c, p in [
    ("env_disk_full", r"No space left on device|ortamsal \(disk\)|ENOSPC"),
    ("env_network", r"Could not resolve host|getaddrinfo (ENOTFOUND|EAI_AGAIN)|ETIMEDOUT|Connection reset by peer"
                    r"|TLS handshake timeout|Temporary failure in name resolution"
                    # Fix #909: Maven ayni kuyrukta BUILD FAILURE yazdigi icin build_failed'a golgeleniyordu
                    r"|Remote host terminated the handshake|Could not transfer artifact"),
    ("clone_failed", r"git clone (failed|timeout)|Repository not found|yarım klon"),
    ("docker_unavailable", r"Cannot connect to the Docker daemon|docker daemon is not running"
                           r"|Docker (Desktop )?(çalışmıyor|başlatılamadı)|error during connect.*docker"),
    ("oom", r"JavaScript heap out of memory|MemoryError|out of memory|Killed\s*$|exit code 137"
            r"|Application process exited unexpectedly \(Exit code: 137\)"),  # Fix #654: openwaka, rust-ui (e7d2f80)
    ("needs_approval", r"onay gerekiyor|riskli komut"),
    ("missing_script", r"ERR_PNPM_NO_SCRIPT|Missing script:|npm ERR! missing script|error Command \"[\w:-]+\" not found"
                       r"|Command \"[\w:-]+\" not found"),
    ("node_engine_mismatch", r"Unsupported engine|engine \"node\" is incompatible|requires? (a )?node(\.js)? (version )?[>=^~]"
                             r"|The engine \"node\""),
    ("npm_peer_conflict", r"(?-i:\bERESOLVE\b)|peer dep(endency)? conflict|Conflicting peer dependency"),
    ("python_version_mismatch", r"requires a different Python|Requires-Python|python_requires|"
                                r"is not supported on this version of Python|No matching distribution found for python"),
    ("pip_build_failed", r"Failed building wheel|subprocess-exited-with-error|error: Microsoft Visual C\+\+"
                         r"|metadata-generation-failed|legacy-install-failure"),
    ("pip_resolve_failed", r"Could not find a version that satisfies|ResolutionImpossible|No matching distribution"),
    ("posix_only", r"No module named '(fcntl|termios|pwd|grp|resource|readline|curses)'"),
    ("ruby_version_mismatch", r"Your Ruby version is [\d.]+, but your Gemfile specified"),
    ("integrity_check_failed", r"Failed to validate Maven distribution SHA-256|distributionSha256Sum"
                               r"|checksum mismatch|integrity checksum failed|EINTEGRITY"),
    ("missing_system_lib", r"Unable to find libclang|fatal error: [\w/.-]+\.h: No such file|Package [\w.-]+ was not found in the pkg-config"
                           r"|Could not find (directory of )?OpenSSL|cannot find -l\w+|error while loading shared libraries"),
    ("php_ext_missing", r"requires (the )?ext-\w+|--ignore-platform-req=ext-|PHP extension \w+ is missing"),
    ("node_workspace_protocol", r"Unsupported URL Type \"workspace:\""),
    ("go_sum_missing", r"missing go\.sum entry"),
    ("missing_config_file", r"Failed to load config(uration)?|config(uration)? file[^\n]*(not found|missing|does not exist)"
                            r"|Could not (find|load) config|No such file or directory[^\n]*config"
                            r"|config[^\n]{0,20}: open [^\n]*no such file|pattern [^\n]*: no matching files found"),
    ("java_version_mismatch", r"UnsupportedClassVersionError|invalid target release|release version \d+ not supported"
                              r"|requires Java \d+|Cannot find a Java installation on your machine"),
    ("dotnet_sdk_mismatch", r"NETSDK1045|does not support targeting \.NET|compatible \.NET SDK was not found"
                            r"|A compatible installed \.NET"),
    ("missing_toolchain", r"is not recognized as an internal or external command|command not found"
                          r"|komutu bulunamadı|not found in PATH|No such file or directory: '(npm|node|go|cargo|java|mvn|dotnet|ruby|bundle|php|composer)'"),
    # Fix #654: derlenemeyen Rust kaynagi; tur adlari ve kaynak alintilari (`Pool<ConnectionManager>`) db/ortam desenine uyuyordu
    ("build_failed", r"error: could not compile `"),
    ("db_unreachable", r"ECONNREFUSED [^\n]*:(5432|3306|27017|6379)|could not connect to server|connection to server at"
                       r"|MongooseServerSelectionError|MongoNetworkError|OperationalError|Can't connect to MySQL"
                       r"|Connection refused[^\n]*(postgres|mysql|mongo|redis)|SQLSTATE"
                       r"|dial tcp [^\n]*:(5432|3306|27017|6379)[^\n]*connection refused|failed to connect to `user="
                       r"|LocalDB is not supported|unable to open database file|A network-related or instance-specific error occurred while establishing a connection to SQL Server"),
    ("companion_service_down", r"ECONNREFUSED (::1|127\.0\.0\.1|localhost):\d{2,5}"),
    # Fix #811: `st.secrets[...]` degeri yok (saccofrancesco/crosswords 38e81f0: OpenAI anahtari); Streamlit'in "running" satiri yaniltiyordu
    ("missing_env_or_secret", r"StreamlitSecretNotFoundError|No secrets found\. Valid paths for a secrets\.toml|KeyError: '[A-Z][A-Z0-9_]+'|environment variable[^\n]*(not set|missing|required|undefined)"
                              r"|Missing (required )?(env|environment)|API[_ ]?KEY[^\n]*(not|missing|required|undefined)"
                              r"|ValidationError[^\n]*\n?[^\n]*Field required|must be (set|provided)|Invalid `?(supabase|firebase)"
                              r"|key must be \d+ bytes|secret_key_base|RAILS_MASTER_KEY|MissingKeyError"),
    # Madde 9e: kosucunun kendi son durum satiri ("sunucu ayakta ama HTTP 500") ilk baslangic satirlarindaki
    # "Server running on [http://0.0.0.0:N]" ile eslesmesin diye listens_elsewhere'den once gelir.
    ("server_error_5xx", r"ayakta ama isteklere HTTP 5\d\d|answers HTTP 5\d\d: application error"),
    ("listens_elsewhere", r"(listening|Listening|running|Running|started|Started|serving|Serving|bound)[^\n]{0,60}"
                          r"(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::\]):\d+|Local:\s+https?://\S+:\d+"),
    ("port_in_use", r"EADDRINUSE|address already in use|Port \d+ is already in use|Only one usage of each socket address"),
    ("module_not_found", r"ModuleNotFoundError|Cannot find module|ImportError|Module not found|cannot find package"),
    ("build_failed", r"error TS\d+|Build failed|compilation failed|error\[E\d+\]|BUILD FAILURE|Failed to compile"
                     r"|SyntaxError|go: build|undefined: |npm ERR! code ELIFECYCLE"),
    ("install_failed", r"npm ERR!|ERR_PNPM|error An unexpected error occurred|Bundler::|composer[^\n]*(error|failed)"),
]]

# Fix #170: "start" asamasinda PATTERNS'in hicbiri eslesmediyse bu alt kurallar sirayla denenir (ozelden genele).
# Boylece eski sonuclar degismez: yalniz eskiden "start_other" olan kayitlar alt sinif ya da "start_unknown" olur.
# Mevcut siniflarin adlari yeniden kullanilir (missing_env_or_secret, db_unreachable, ...); yeni ad yalniz gercek
# kanit satiri bulunan davranislar icindir.
START_PATTERNS: list[tuple[str, re.Pattern[str]]] = [(c, re.compile(p, re.IGNORECASE | re.MULTILINE)) for c, p in [
    ("posix_only", r"this stack needs WSL2|cannot continue in this shell"),
    ("java_version_mismatch", r"RequireJavaVersion failed|which is not in the allowed range"),
    ("php_version_mismatch", r"requires php [\^>=~]*[\d.]+ but your php version|requi\s*re a PHP version \"?>=? ?[\d.]+"),
    ("ruby_version_mismatch", r"Ruby >= [\d.]+ is required"),
    # Fix #191b: konteyner ici Testcontainers/docker.sock ihtiyaci (ana makinede Docker calisiyor) kesinti degildir.
    ("needs_docker_socket", r"Could not find a valid Docker environment"),
    ("env_network", r"Could not transfer artifact"),
    ("missing_toolchain", r"git was not found in your PATH|syscall: 'spawn \w+'"),
    ("hugo_template_error", r"error building site: render|html/template:[^\n]*no such template|execute of template failed"),
    ("db_unreachable", r"Failed to connect to database|Failed to initialize database|failed to initialize database"
                       r"|Access denied for user|Invalid DB Port|PG::ConnectionBad|Schema\\Builder::hasTable"
                       r"|Application startup failed[\s\S]*(asyncpg|sqlalchemy)|(asyncpg|sqlalchemy)[\s\S]*Application startup failed"),
    ("missing_env_or_secret", r"MissingEnvironmentVariable|(?-i:\b[A-Z][A-Z0-9_]{3,}: Required\b)|--[\w-]+ is required"
                              r"|No signing secret|Configuration is invalid: (?-i:[A-Z_]+) |Could not load the default credentials"
                              r"|You're missing the client_id and client_secret|(?-i:[A-Z][A-Z0-9_]{3,}) (must be|is required|is not set)"
                              r"|must be exactly \d+ characters"),
    ("missing_config_file", r"\.env: not found"),
    ("asset_not_built", r"Failed to resolve entry for package|No known conditions for"),
    ("wrong_entrypoint", r"Detected factory '[\w.]+'[^\n]*could not call it|Could not import '\w+'|is not a main package"
                         r"|a bin target must be available|No module named [\w.]+\.__main__|No start script defined"
                         r"|Başlatma komutu 0 koduyla bitti|start command exited with code 0|Unknown option `--[\w-]+`"
                         r"|cannot call wasm-bindgen imported functions on non-wasm targets"),
    ("build_failed", r"Found \d+ compilation error|fatal error LNK\d+"),
    ("port_never_opened", r"portu yanıt vermedi|No response on :\d+ after"),
    # Fix #184: start_unknown ikinci alt siniflandirma. Hepsi sona eklendi; yukaridaki kurallarin sonucu degismez.
    # Her desen en az bir gercek log_tail satirindan turetildi (tests/test_classify_start_unknown_fix184.py).
    ("asset_not_built", r"panic: open [^\n]*[/\\]dist[/\\][^\n]*: no such file or directory"),
    ("companion_service_down", r"Dalli::RingError|dial tcp \[::1\]:\d+: connect: connection refused"),
    ("db_unreachable", r"UnknownHostException: (mariadb|mysql|postgres(ql)?|mongo(db)?|redis|db)\b"),
    ("missing_env_or_secret", r"key not found: \"(?-i:[A-Z][A-Z0-9_]{2,})\" \(KeyError\)|Unable to detect a Project Id"),
    ("missing_system_lib", r"cannot open shared object file"),
    ("needs_docker_socket", r"Connection to the Docker daemon at"),
    ("missing_toolchain", r"Executable not found in \$PATH"),
    ("cli_not_server", r"^Usage: \S+ \[flags\]"),
    # Fix #321: Rust/Go istemcisi docker.sock bulamayinca (fluidbox-server: "Socket not found: /var/run/docker.sock")
    ("needs_docker_socket", r"Socket not found: /var/run/docker\.sock"),
    # Fix #323: cok servisli kosuda arka uc cikti/dinlemedi, yalniz on yuz yanit verdi (urunun kendi satiri)
    ("backend_exited", r"Backend service exited or never listened"),
    # Fix #924a: `exec: <ad>: not found` (ya da `<ad>: not found`) + cikis kodu 127. PATTERNS'taki `command not found` bu
    # bicimi tutmaz. Etiket module_not_found (ust sinif arac_siniri): imajda/ortamda kurulu olmayan sey cogunlukla
    # bir paket bagimliligidir (gunicorn gibi), ana makine arac zinciri degildir; missing_toolchain (ortam) olsaydi
    # sinif kumeden cikip orani gevsetirdi. Iki imza birlikte aranir; yalniz biri yetmez. En sonda: onceki kurallar degismez.
    ("module_not_found", r"(?:exec: |\b)[\w.+-]+: not found\b[\s\S]*(?:exit code:?|exit status|exited with code) ?127\b"
                         r"|(?:exit code:?|exit status|exited with code) ?127\b[\s\S]*(?:exec: |\b)[\w.+-]+: not found\b"),
]]
START_SUBCLASSES = frozenset(c for c, _ in START_PATTERNS) | {"start_unknown"}

# Fix #181b: bu siniflarin desenleri yalniz kurulum ciktisinda anlamlidir. Baska asamada (start/health) ayni metin
# (ELIFECYCLE sonrasi ERR_PNPM, NiceGUI "ready" satiri yanindaki wheel gurultusu vb.) yanlis sinif uretiyordu.
# Asama bilinmiyorsa (None) eski davranis korunur.
INSTALL_ONLY = frozenset({"pip_build_failed", "install_failed"})

GENERIC_BY_STAGE = {
    "detect": "detect_error",
    "install": "install_other",
    "start": "start_unknown",
    "health": "no_health_response",
}


NPM_WARN_LINE = re.compile(r"\s*npm warn\b", re.IGNORECASE)

# Fix #825: "listens_elsewhere" yalniz uygulamanin ISTENEN portun DISINDA dinledigini gosteren satirla kurulur.
# (1) Yan uc (metrics/prometheus/exporter/healthcheck) satiri uygulamanin dinleme kanitidir diye sayilmaz.
# (2) Docker kosusunda `-p H:C` konteyner portu C'dir; uygulama C'yi dinliyorsa tam istenen yerde dinliyordur
#     (OD2 2667a2c: "Listening on tcp://0.0.0.0:8308", `-p 8308:8308`; sorun dinlememek degil yanit vermemekti).
LISTEN_SIDE_ENDPOINT = re.compile(r"metrics|prometheus|exporter|health[-_ ]?check|/healthz?\b|/status\b", re.IGNORECASE)
DOCKER_PORT_MAP = re.compile(r"\bdocker run\b[^\n]*?\s-p\s+(?:[\d.]+:)?\d+:(\d+)")
# Fix #867: Docker olmayan kosuda da istenen port kosucunun kendi satirindan okunur; o portu bildiren banner
# (Nuxt/Vite `Local: http://localhost:N/`) "baska yerde" kaniti degildir (besidka 40b11cf: istenen :8308, banner :8308).
REQUESTED_PORT = re.compile(r"Awaiting port response: https?://[^\s:/]+:(\d+)|Launching application \(Port: (\d+)\)")


def _listens_elsewhere_matches(pattern: re.Pattern[str], tail: str, all_lines: list[str]) -> bool:
    """Gercek 'baska portta dinliyor' kaniti var mi: yan uc satirlari ve Docker'in istedigi konteyner portu sayilmaz."""
    container_ports: set[str] = set()
    for ln in all_lines:
        m = DOCKER_PORT_MAP.search(ln)
        if m:
            container_ports = {m.group(1)}  # son docker run satiri gecerli
    if not container_ports:  # Fix #867: Docker degil; kosucunun bildirdigi istenen port
        for ln in all_lines:
            m = REQUESTED_PORT.search(ln)
            if m:
                container_ports = {m.group(1) or m.group(2)}
    for m in pattern.finditer(tail):
        line_start = tail.rfind("\n", 0, m.start()) + 1
        line_end = tail.find("\n", m.end())
        line = tail[line_start:line_end if line_end != -1 else len(tail)]
        if LISTEN_SIDE_ENDPOINT.search(line):
            continue
        port = re.search(r":(\d+)(?!.*:\d)", m.group(0))
        if port and port.group(1) in container_ports:
            continue
        return True
    return False


# Fix #924b: `Error: X not set`, `X is not set`, `missing required env(ironment) [variable] X` imzalari. Yalniz degisken
# deponun .env.example dosyasinda degerle verilmemisse (ya da hic yoksa) insan girdisidir; degerli ise yerelde uretilir.
# .env.example bilgisi gunlukte yoktur: `env_example` verilmezse (None) sinif DEGISMEZ, yalniz suggest_unset_env onerir.
UNSET_ENV_SIGNATURE = re.compile(
    r"Error:\s*(?-i:([A-Z][A-Z0-9_]{2,}))\s+not set\b|(?-i:\b([A-Z][A-Z0-9_]{2,}))\s+is not set\b"
    r"|(?i:missing required env(?:ironment)?(?: variables?)?):?\s*[`'\"]?(?-i:([A-Z][A-Z0-9_]{2,}))")


def unset_env_vars(lines: list[str]) -> list[str]:
    """Gunlukteki 'ayarli degil' imzalarindan degisken adlari (sirali, tekrarsiz). Ad cikarilamayan imza adi eksik birakir."""
    found: list[str] = []
    for m in UNSET_ENV_SIGNATURE.finditer("\n".join(lines[-250:])):
        name = next(g for g in m.groups() if g)
        if name not in found:
            found.append(name)
    return found


def env_example_has_value(env_example: str, name: str) -> bool:
    """`NAME=deger` satiri (yorum degil) bos olmayan bir deger tasiyor mu."""
    for ln in env_example.splitlines():
        m = re.match(r"\s*(?:export\s+)?" + re.escape(name) + r"\s*=\s*(.*)$", ln)
        if m:
            value = re.sub(r"\s+#.*$", "", m.group(1)).strip().strip("'\"").strip()
            return bool(value)
    return False


def read_env_example(workspace: Optional[str]) -> Optional[str]:
    """Klonun .env.example metni; klon okunamiyorsa None, klon var ama dosya yoksa '' (degisken hic verilmemis)."""
    if not workspace or not Path(workspace).is_dir():
        return None
    f = Path(workspace) / ".env.example"
    try:
        return f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
    except OSError:
        return None


def suggest_unset_env(lines: list[str], stage: Optional[str], env_example: Optional[str] = None) -> Optional[str]:
    """Fix #924b: 'missing_env_or_secret' ONERISI (sinifi degistirmez). Imza yoksa ya da bir degisken .env.example'da
    degerliyse None. env_example None ise imza yine de onerilir (kosul dogrulanamadi: kayit/klon okunamadi)."""
    names = unset_env_vars(lines)
    if not names:
        return None
    if env_example is not None and any(env_example_has_value(env_example, n) for n in names):
        return None
    return "missing_env_or_secret"


def classify_log(lines: list[str], stage: Optional[str], env_example: Optional[str] = None) -> str:
    """Gunluk satirlarindan sinif. Son satirlar once taranir: en son hata kok nedene en yakindir.
    `env_example` (Fix #924b) verilirse 5xx/start gunlugundeki 'ayarli degil' imzasi sinifi missing_env_or_secret yapar."""
    text = "\n".join(lines[-250:])
    # Fix #347: `npm warn ERESOLVE overriding peer dependency` (+ its `Conflicting peer dependency` detail lines) is a
    # non-fatal warning; the install went on ("added 1020 packages", Cerea 97924d1.log:11-28). Only error lines count.
    fatal_text = "\n".join(ln for ln in lines[-250:] if not NPM_WARN_LINE.match(ln))
    for name, pattern in PATTERNS:
        if name in INSTALL_ONLY and stage is not None and stage != "install":
            continue
        if name == "listens_elsewhere":
            if _listens_elsewhere_matches(pattern, text, lines):
                return name
            continue
        if pattern.search(fatal_text if name == "npm_peer_conflict" else text):
            if name == "server_error_5xx" and env_example is not None and suggest_unset_env(lines, stage, env_example):
                return "missing_env_or_secret"
            return name
    if stage == "start":
        for name, pattern in START_PATTERNS:
            if pattern.search(text):
                return name
        if env_example is not None and suggest_unset_env(lines, stage, env_example):
            return "missing_env_or_secret"
    return GENERIC_BY_STAGE.get(stage or "", "unclassified")


# Arastirma-Yonu K6: son hatanin uc ust sinifi. "arac_siniri" kuralla cozulebilecek (Repo Runner'in kontrolundeki)
# hatalardir; "ortam" ana makine/kaynak eksikligi; "insan_girdisi" gizli anahtar, veritabani ya da dis servis ister.
SUPERCLASS: dict[str, str] = {
    **{k: "ortam" for k in ("env_disk_full", "env_network", "clone_failed", "docker_unavailable", "oom",
                            "port_in_use", "missing_toolchain", "missing_system_lib", "posix_only")},
    # Fix #170: alt siniflar (db_unreachable/missing_env_or_secret/posix_only mevcut gruplarinda kalir).,
    **{k: "insan_girdisi" for k in ("db_unreachable", "missing_env_or_secret", "companion_service_down",
                                    "integrity_check_failed", "needs_approval")},
}


def superclass(cls: Optional[str]) -> str:
    """Hata sinifinin ust sinifi; listede olmayan her sinif arac_siniri sayilir."""
    return SUPERCLASS.get(cls or "", "arac_siniri")



def log_stem(rec: dict) -> str:
    """Fix #919: `<owner>__<repo>__<commit>` (eski gunluk adinin oneki; degismez)."""
    return str(rec["repo"]).replace("/", "__") + f"__{rec['commit']}"


def unique_log_name(rec: dict) -> str:
    """Fix #919: ayni repo+commit ikinci kez kosunca eskisinin uzerine yazilmasin diye baslangic zaman damgali ad."""
    if rec.get("at") is None:  # gercek kayitta `at` her zaman vardir; yoksa eski ad
        return f"{log_stem(rec)}.log"
    return f"{log_stem(rec)}__{int(rec['at'])}.log"


def record_log_file(rec: dict, log_dir) -> Path:
    """Fix #919: kaydin gunluk dosyasi. Once `log_path` alani, yoksa eski `<stem>.log` yolu (eski kayitlar)."""
    if rec.get("log_path"):
        return Path(rec["log_path"])
    return Path(log_dir) / f"{log_stem(rec)}.log"
