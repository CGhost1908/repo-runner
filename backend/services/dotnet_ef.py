"""Fix #780: commit'li EF Core gocleri, uygulama kendisi uygulamiyorsa sunucudan once bir kez `dotnet ef database update`.

Kanit (Deali-Axy/StarBlog cd4ffcc): `SQLite Error 1: 'no such table: visit_record'`, web koku HTTP 500. Gocler
src/StarBlog.Data/Migrations altinda; `Database.Migrate()` cagrisi yok, README adimi elle yaptiriyor.
Kosullar: (a) sunucu yerel `dotnet run --project X`; X'in ProjectReference zincirinde bir `ModelSnapshot` (goc + baglam adi) var;
(b) zincirdeki hicbir kod `Migrate()`/`EnsureCreated()` cagirmiyor, bellek ici veritabani secmiyor; (c) baglamin calisma
anindaki baglanti dizesi acikca bulunuyor; (d) dotnet-ef'in actigi baslangic projesinde EFCore.Design/Tools var.
Guvenlik: hedef yalniz repo icindeki SQLite dosyasi ya da bu kosunun pod'unun docker'in bildirdigi portudur; adres `--connection`
ile acikca verilir, tasarim fabrikasinin ya da kullanici sirlarinin gosterdigi baska adrese goc uygulanmaz. Uzak ya da belirsiz
adreste adim atlanir. Baglanti dizesi parola tasiyabilir: gunluge yazilmaz.
Arac genel kurulmaz: ~/.repo-runner/tools/dotnet-ef/<surum> altina, projenin EF Core surumuyle.
"""
import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from backend.services import dotnet_culture, step_stream
from backend.services.dotnet_docker import _project_closure
from backend.services.stack_info import iter_repo_files, read_text_any

MIN_MAJOR = 5  # `database update --connection` EF Core 5 ile geldi
MAX_CONTEXTS = 3
MAX_SOURCES = 3000
INSTALL_TIMEOUT_S = 180
_SKIP_DIRS = frozenset({"bin", "obj", "node_modules", ".git", "wwwroot"})

_RUN = re.compile(r'^\s*dotnet\s+run\b.*?--project\s+(?:"([^"]+)"|(\S+))')
_SNAPSHOT = re.compile(r"\[DbContext\(typeof\((?:[\w.]+\.)?(\w+)\)\)\]\s*(?:public\s+|internal\s+)?partial\s+class\s+\w+\s*:\s*ModelSnapshot\b")
_SELF_MIGRATES = re.compile(r"\.\s*(?:Migrate|EnsureCreated)(?:Async)?\s*\(|\bUseInMemoryDatabase\s*\(")
_EF_PACKAGE = re.compile(
    r"""<Package(?:Reference|Version)\b[^>]*\b(?:Include|Update)\s*=\s*"Microsoft\.EntityFrameworkCore(?:\.(?:Sqlite|SqlServer|Design|Tools|Relational))?"[^>]*"""
    r"""\bVersion\s*=\s*"\[?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)\]?\"""", re.I)
_DESIGN = re.compile(r'Include\s*=\s*"Microsoft\.EntityFrameworkCore\.(?:Design|Tools)"', re.I)
_COMMENT = re.compile(r"/\*.*?\*/|(?<![:\"])//[^\n]*", re.S)
_PROVIDER = re.compile(r"\.Use(Sqlite|SqlServer|Npgsql|MySql|MySQL)\s*\(\s*(?P<arg>[^;]*)", re.S)
_NAMED = re.compile(r'GetConnectionString\(\s*"([\w.-]+)"\s*\)|\[\s*"ConnectionStrings:([\w.-]+)"\s*\]')
_LITERAL = re.compile(r'^@?"([^"\\{}]*)"')
_DB_PORT = {"npgsql": 5432, "sqlserver": 1433, "mysql": 3306}
_LOCAL = frozenset({"localhost", "127.0.0.1", "[::1]"})
_SQLITE_KEYS = frozenset({"data source", "datasource", "filename"})
_HOST_KEYS = frozenset({"host", "server", "data source", "address", "addr", "network address"})
_WINDOWS_LOGIN = frozenset({"integrated security", "trusted_connection"})
_INSTALL_LOCK = threading.Lock()


class Step(NamedTuple):
    context: str
    project: str          # goclerin projesi (goreli)
    startup: str          # dotnet-ef'in actigi proje (goreli)
    version: str          # dotnet-ef surumu
    connection: str       # sabitlenmis adres; gunluge yazilmaz
    env: dict[str, str]

    @property
    def label(self) -> str:
        return f"dotnet ef database update --project {self.project} --startup-project {self.startup} --context {self.context}"

    def command(self, tool: Path) -> list[str]:
        return [str(tool), "database", "update", "--project", self.project, "--startup-project", self.startup,
                "--context", self.context, "--no-build", "--connection", self.connection]


def _pairs(conn: str) -> list[tuple[str, str]]:
    return [(k.strip(), v.strip()) for k, sep, v in (item.partition("=") for item in conn.split(";")) if sep]


def _join(pairs: list[tuple[str, str]]) -> str:
    return ";".join(f"{k}={v}" for k, v in pairs)


def _pin_sqlite(conn: str, base: Path, root: Path) -> Optional[str]:
    """Goreli dosya sunucunun calisma klasorune (Web SDK `dotnet run`: proje klasoru) gore cozulur; repo disi ya da bellek -> None."""
    pairs = _pairs(conn)
    values = [v for k, v in pairs if k.lower() in _SQLITE_KEYS]
    if len(values) != 1 or any(k.lower() == "mode" and v.lower() in ("memory", "readonly") for k, v in pairs):
        return None
    value = values[0].strip("'\"")
    if not value or value.startswith((":", "file:", "|")):
        return None
    path = Path(os.path.normpath(base / value.replace("\\", "/"))).resolve()
    if root not in path.parents or not path.parent.is_dir():
        return None
    return _join([(k, str(path)) if k.lower() in _SQLITE_KEYS else (k, v) for k, v in pairs])


def _pin_server(conn: str, provider: str, published: dict[int, int]) -> Optional[str]:
    """Yerel sunucu adresi pod'un gercek ana makine portuna cevrilir; uzak/adlandirilmis ornek, Windows oturumu ya da podsuz -> None."""
    pairs = _pairs(conn)
    port = published.get(_DB_PORT[provider])
    hosts = [v for k, v in pairs if k.lower() in _HOST_KEYS]
    if port is None or len(hosts) != 1:
        return None
    if any(k.lower() in _WINDOWS_LOGIN and v.lower() in ("true", "sspi", "yes") for k, v in pairs):
        return None
    if hosts[0].lower().removeprefix("tcp:").split(",", 1)[0].strip() not in _LOCAL:
        return None
    address = f"127.0.0.1,{port}" if provider == "sqlserver" else "127.0.0.1"
    kept = [(k, address if k.lower() in _HOST_KEYS else v) for k, v in pairs if k.lower() != "port"]
    return _join(kept if provider == "sqlserver" else [*kept, ("Port", str(port))])


def _settings(folder: Path) -> dict[str, str]:
    """Baslangic projesinin ConnectionStrings degerleri; Development dosyasi ustun gelir."""
    out: dict[str, str] = {}
    for name in ("appsettings.json", "appsettings.Development.json"):
        try:
            text = (folder / name).read_text(encoding="utf-8-sig", errors="replace")
            data = json.loads(re.sub(r"(?m)^\s*//.*$", "", text))
        except (OSError, ValueError):
            continue
        conns = data.get("ConnectionStrings") if isinstance(data, dict) else None
        if isinstance(conns, dict):
            out.update({str(k).lower(): v for k, v in conns.items() if isinstance(v, str)})
    return out


def _connection_source(context: str, sources: dict[Path, str]) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    """(saglayici, baglanti adi, sabit dize): baglamin kaydindaki ya da OnConfiguring'indeki tek `Use<Saglayici>(...)`; yoksa None."""
    register = re.compile(rf"AddDbContext(?:Pool|Factory)?<[^<>()]*\b{context}\b\s*>\s*\(|AddPooledDbContextFactory<\s*{context}\s*>\s*\(")
    own = re.compile(rf"\bclass\s+{context}\b[^{{]*:")
    found: set[tuple[str, Optional[str], Optional[str]]] = set()
    for text in sources.values():
        blocks = [text[m.end():m.end() + 1500].split("AddDbContext", 1)[0] for m in register.finditer(text)]
        if own.search(text) and "OnConfiguring" in text:
            blocks.append(text[text.index("OnConfiguring"):])
        for block in blocks:
            m = _PROVIDER.search(block)
            if m is None:
                continue
            arg = m.group("arg").strip()
            literal = _LITERAL.match(arg)
            named = _NAMED.search(arg)
            if not literal and not named and (ident := re.match(r"\w+", arg)):  # var cs = ...GetConnectionString("X")
                assigned = re.search(rf"\b{ident.group(0)}\s*=\s*([^;]*)", text)
                literal = _LITERAL.match(assigned.group(1).strip()) if assigned else None
                named = _NAMED.search(assigned.group(1)) if assigned else None
            if not literal and not named:
                return None
            found.add((m.group(1).lower(), (named.group(1) or named.group(2)) if named and not literal else None,
                       literal.group(1) if literal else None))
    return found.pop() if len(found) == 1 else None


def _version(repo_dir: Path, projects: list[Path]) -> Optional[str]:
    """Projenin EF Core surumu (merkezi Directory.Packages.props dahil), en yenisi; cozulemiyorsa None."""
    files = [*projects, *(p for d in {a for f in projects for a in f.parents if a == repo_dir or repo_dir in a.parents}
                          if (p := d / "Directory.Packages.props").is_file())]
    found = {v for f in files for v in _EF_PACKAGE.findall(read_text_any(f))}
    best = max(found, key=lambda v: ([int(x) for x in v.split("-")[0].split(".")], "-" not in v), default=None)
    return best if best and int(best.split(".")[0]) >= MIN_MAJOR else None


def plan(run_command: Optional[str], repo_dir: Path, env: dict[str, str], published: dict[int, int]) -> list[Step]:
    """Uygulanacak gocler. `env`: sunucuya verilen ek ortam; `published`: bu kosunun pod'u, kapsayici portu -> ana makine portu."""
    m = _RUN.match(run_command or "")
    if m is None:
        return []
    root = Path(repo_dir).resolve()
    server = (root / (m.group(1) or m.group(2))).resolve()
    projects = sorted(p for p in _project_closure(root, server) if p.suffix.lower() == ".csproj")
    if server not in projects:
        return []
    owner: dict[Path, Path] = {}
    raw: dict[Path, str] = {}
    for proj in sorted(projects, key=lambda p: len(p.parts)):  # ic ice projede dosya en derindekine ait
        for f in iter_repo_files(proj.parent, (".cs",), MAX_SOURCES, _SKIP_DIRS):
            owner[f] = proj
            if f not in raw:
                raw[f] = read_text_any(f)
    snapshots = [(s.group(1), owner[f]) for f, text in raw.items() if (s := _SNAPSHOT.search(text))]
    if not snapshots:
        return []
    sources = {f: _COMMENT.sub("", text) for f, text in raw.items()}
    version = _version(root, projects)
    if version is None or any(_SELF_MIGRATES.search(t) for t in sources.values()):
        return []
    settings = _settings(server.parent)
    given = {k.lower(): v for k, v in env.items()}
    steps = []
    for context, project in snapshots[:MAX_CONTEXTS]:
        if sum(name == context for name, _ in snapshots) != 1:
            continue  # saglayici basina ayri goc projesi: hangisi oldugu belirsiz
        source = _connection_source(context, sources)
        if source is None:
            continue
        provider, name, literal = source
        conn = literal if literal is not None else given.get(f"connectionstrings__{name}".lower(), settings.get(str(name).lower()))
        pinned = None if not conn else (_pin_sqlite(conn, server.parent, root) if provider == "sqlite"
                                        else _pin_server(conn, provider, published))
        factory = any(owner[f] == project and re.search(rf"IDesignTimeDbContextFactory<\s*(?:[\w.]+\.)?{context}\s*>", t)
                      for f, t in sources.items())
        startup = next((p for p in ([project] if factory else []) + [server] if _DESIGN.search(read_text_any(p))), None)
        if pinned is None or startup is None:
            continue
        steps.append(Step(context, project.relative_to(root).as_posix(), startup.relative_to(root).as_posix(), version, pinned,
                          {f"ConnectionStrings__{name}": pinned} if name else {}))
    return steps


def ensure_tool(version: str, log: Callable[[str], None], base: Optional[Path] = None) -> Optional[Path]:
    """Surume ozel, sistemden ayri dotnet-ef; kurulamazsa None. Repo nuget.config'i okunmasin diye arac klasorunde calisir."""
    folder = (base or Path.home() / ".repo-runner" / "tools" / "dotnet-ef") / version
    tool = folder / ("dotnet-ef.exe" if os.name == "nt" else "dotnet-ef")
    with _INSTALL_LOCK:
        if tool.is_file():
            return tool
        folder.mkdir(parents=True, exist_ok=True)
        log(f"[MIGRATE] dotnet-ef {version} Repo Runner'ın kendi klasörüne indiriliyor (sisteme kurulmaz, Fix #780).")
        code = step_stream.run(["dotnet", "tool", "install", "dotnet-ef", "--version", version, "--tool-path", str(folder)],
                               cwd=str(folder), env=dict(os.environ), timeout=INSTALL_TIMEOUT_S, log=log)
    return tool if code == 0 and tool.is_file() else None


def apply(steps: list[Step], work_dir: Path, env: dict[str, str], log: Callable[[str], None]) -> None:
    """Adimlari bir kez calistirir; basarisizlik yalniz uyari yazar, sunucu yine baslar."""
    for step in steps:
        try:
            tool = ensure_tool(step.version, log)
            if tool is None:
                log("[WARNING] dotnet-ef kurulamadı; EF Core göçleri uygulanmadan sunucu başlatılıyor.")
                return
            log(f"[MIGRATE] Fix #780: `{step.label}` yerel veritabanında sunucudan önce bir kez çalışıyor.")
            tool_env = dotnet_culture.with_neutral_culture(["dotnet"], {**os.environ, **env, **step.env})  # Fix #797
            code = step_stream.run(step.command(tool), cwd=str(work_dir), env=tool_env,
                                   timeout=300, cap=900, log=log)
        except (OSError, subprocess.SubprocessError) as exc:  # metni baglanti dizesini tasir: yalniz turu yazilir
            log(f"[WARNING] EF Core göçü çalıştırılamadı: {type(exc).__name__}; sunucu yine de başlatılıyor.")
            return
        if code != 0:
            log(f"[WARNING] EF Core göçü başarısız (çıkış {code}); sunucu yine de başlatılıyor.")
