"""README-derived CLI arguments for projects that require them (e.g. hashicorp/http-echo -text=...)."""
import re
import shlex
from pathlib import Path
from typing import Optional

_DANGEROUS = re.compile(r"[;|&><`]|\$\(|<[A-Za-z_][^<>\s]*>")
# Fix #65: README'deki `cmd ... &` (frugalos `start --data-dir example/ &`) sondaki tek `&` arka plan isareti;
# yalniz o soyulur, kalan satir yine _DANGEROUS'tan gecer. `&&` sonu eslesmez (onceki karakter `&` olamaz).
_TRAILING_BG_AMP = re.compile(r"(?:\s+|(?<=[^&\s]))&\s*$")
_FENCE = re.compile(r"^\s*```")
_PORT_FLAGS = ("-listen", "--listen", "-addr", "--addr", "-port", "--port", "-p")

_EARLY_EXIT_PATTERNS = re.compile(
    r"missing\b.*\boption|required flag|usage:|flag provided but not defined", re.IGNORECASE)
_EARLY_EXIT_HINT = ("Uygulama zorunlu bir argüman bekliyor; blueprint'te çalıştırma komutuna ekleyin / "
                    "The app expects a required argument; add it to the run command in the blueprint")


def _toml(path: Path) -> dict:
    import tomllib
    try:
        return tomllib.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return {}


def binary_names(repo_dir: Path) -> list:
    """Candidate binary names: dir name, go.mod module's last segment, Cargo [[bin]]/[package] names."""
    names = [repo_dir.name]
    gomod = repo_dir / "go.mod"
    if gomod.exists():
        m = re.search(r"^\s*module\s+(\S+)", gomod.read_text(encoding="utf-8", errors="ignore"), re.M)
        if m:
            names.append(m.group(1).strip('"').rstrip("/").split("/")[-1])
    cargo = repo_dir / "Cargo.toml"
    if cargo.exists():
        data = _toml(cargo)
        raw_bins = data.get("bin") if isinstance(data.get("bin"), list) else []
        names += [b.get("name") for b in raw_bins if isinstance(b, dict) and isinstance(b.get("name"), str) and b.get("name")]
        pkg = data.get("package")
        pkg_name = pkg.get("name") if isinstance(pkg, dict) else None
        if isinstance(pkg_name, str) and pkg_name:
            names.append(pkg_name)
    return list(dict.fromkeys(n for n in names if n))


def _candidate_lines(text: str):
    in_fence = False
    for raw in text.splitlines():
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence or raw.startswith("    ") or raw.startswith("\t"):
            yield raw.strip()


# Fix #66: frugalos README'si sunucunun 3000'de dinledigini yalniz `curl http://localhost:3000/...` orneginde
# gosteriyor (komutta port bayragi yok). Cit icindeki curl/wget/http satirlarindan tek, altyapi olmayan port cikarilir.
_HEALTH_CMD = re.compile(r"^(?:curl|wget|http)\b", re.IGNORECASE)
_LOCAL_URL_PORT = re.compile(r"\b(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d+)\b", re.IGNORECASE)
_INFRA_PORTS = {3306, 5432, 6379, 9200, 27017, 11211, 5672}
_HEALTH_PORT_NOTE = "README sağlık portu: {} (curl örneğinden)"


def readme_health_port(readme_text: Optional[str]) -> Optional[int]:
    """The single non-infra 1024-65535 port of localhost URLs in fenced curl/wget/http lines, else None."""
    if not readme_text:
        return None
    ports, in_fence = set(), False
    for raw in readme_text.splitlines():
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        line = raw.strip()
        if line.startswith("$ "):
            line = line[2:].strip()
        if not in_fence or not _HEALTH_CMD.match(line):
            continue
        for m in _LOCAL_URL_PORT.finditer(line):
            p = int(m.group(1))
            if 1024 <= p <= 65535 and p not in _INFRA_PORTS:
                ports.add(p)
    return ports.pop() if len(ports) == 1 else None


def _has_port_flag(args: str) -> bool:
    try:
        tokens = shlex.split(args)
    except ValueError:
        return True  # unparsable: do not override
    return any(t.partition("=")[0] in _PORT_FLAGS for t in tokens)


def readme_plan_health_port(repo_dir: Path, readme_args: str) -> tuple:
    """(port, note) when the README-derived command has no remappable port flag and a curl example names one."""
    if not readme_args or _has_port_flag(readme_args):
        return None, None
    readme = next((Path(repo_dir) / n for n in ("README.md", "README", "readme.md", "README.txt")
                   if (Path(repo_dir) / n).is_file()), None)
    if not readme:
        return None, None
    port = readme_health_port(readme.read_text(encoding="utf-8", errors="ignore"))
    return (port, _HEALTH_PORT_NOTE.format(port)) if port else (None, None)


def _remap_port(tokens: list, port: int) -> list:
    out, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        flag, eq, val = t.partition("=")
        if flag in _PORT_FLAGS:
            colon = ":" if flag in ("-listen", "--listen", "-addr", "--addr") else ""
            if eq:
                out.append(f"{flag}={colon}{port}")
            elif i + 1 < len(tokens):
                out += [flag, f"{colon}{port}"]
                i += 1
            else:
                out.append(t)
        else:
            out.append(t)
        i += 1
    return out


# Fix #42: frugalos README'si once `create` (tek seferlik kurulum), sonra `start` gosteriyordu; ilk satir secilince
# sunucu yerine kurulum komutu calisiyordu. Ayni binary'nin tum cagrilari toplanip sunucu alt komutu one alinir.
_SERVER_SUBCMDS = {"start", "serve", "server", "run", "daemon", "up", "listen", "web"}
_ONESHOT_SUBCMDS = {"create", "init", "setup", "new", "generate", "gen", "migrate", "register",
                    "version", "help", "completion"}
_SETUP_ONLY_NOTE = "README yalnız kurulum alt komutu gösteriyor ({}); çalıştırma argümanı eklenmedi"


# Fix #300: yalniz bilgi basip cikan bayraklar (`bin --version`) alt komut degil ama tek-seferlik cagridir; rank 1 sayilinca
# README'de ilk gorunen `rim_server --version` secilip exit 0 ile sunucu hic baslamiyordu (rim-platform/rim-server).
_INFO_FLAGS = {"--version", "-V", "--help", "-h"}


def _subcmd_rank(args: list) -> int:
    """0 = server subcommand, 1 = flags only / other positional (README order kept), 2 = init/one-shot."""
    first = args[0] if args else ""
    if first in _INFO_FLAGS and len(args) == 1:
        return 2
    if first in _SERVER_SUBCMDS:
        return 0
    if first in _ONESHOT_SUBCMDS:
        return 2
    return 1


# Fix #314: README "Run without arguments, `bin` starts the server. The subcommands ... exit" diyorsa, ornek satirlari yalniz
# yonetim alt komutlaridir (`bin invite list`); ilk satir secilince tek-seferlik komut calisip sunucu baslamiyordu.
_BARE_STARTS_SERVER = re.compile(
    r"\b(?:run|started|launched?|invoked?)\s+without\s+(?:any\s+)?(?:arguments|args|subcommands?)\b"
    r"(?P<span>[^.\n]{0,160}?\b(?:starts?|runs?|launch(?:es)?|serves?)\b[^.\n]{0,40}\bserver\b)", re.IGNORECASE)


def _norm_bin(name: str) -> str:
    return name.replace("_", "-").lower()


def readme_bare_starts_server(repo_dir: Path, binary_names: list) -> bool:
    """True when README prose (outside code fences) says running one of binary_names without arguments starts the server."""
    readme = next((Path(repo_dir) / n for n in ("README.md", "README", "readme.md", "README.txt")
                   if (Path(repo_dir) / n).is_file()), None)
    if not readme or not binary_names:
        return False
    names = {_norm_bin(n) for n in binary_names}
    in_fence = False
    for raw in readme.read_text(encoding="utf-8", errors="ignore").splitlines():
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _BARE_STARTS_SERVER.search(raw)
        if m:
            words = set(re.findall(r"[A-Za-z0-9_.\-/]+", m.group("span")))
            if any(_norm_bin(w.rsplit("/", 1)[-1]) in names for w in words):
                return True
    return False


def readme_cli_args(repo_dir: Path, binary_names: list, port: Optional[int] = None) -> str:
    """Arguments of the best safe README example line starting with one of binary_names, else ''."""
    return readme_cli_plan(repo_dir, binary_names, port)[0]


def readme_cli_plan(repo_dir: Path, binary_names: list, port: Optional[int] = None) -> tuple:
    """(args, note): server subcommands first, init/one-shot last; note is set when only one-shot ones exist."""
    invocations = list(_readme_invocations(repo_dir, binary_names))
    candidates = [args for _, args in invocations]
    if not candidates:
        return "", None
    note = None
    chain = init_server_chain(invocations)  # Fix #52
    if chain:
        args, init_cmd = chain
        note = _INIT_STEP_NOTE.format(init_cmd)
    else:
        args = min(candidates, key=_subcmd_rank)  # min is stable: first of the best rank wins
    if _subcmd_rank(args) == 1 and args and not args[0].startswith("-") and readme_bare_starts_server(repo_dir, binary_names):
        return "", None  # Fix #314: sunucu argumansiz baslar, ornek satirlari yonetim alt komutlari
    if _subcmd_rank(args) == 2:
        return "", _SETUP_ONLY_NOTE.format(args[0])
    if port is not None:
        args = _remap_port(args, port)
    return shlex.join(args), note


# Fix #52: README `<bin> create ...` (kurulum) + `<bin> start ...` (sunucu) gosteriyorsa run sunucu komutunu alir,
# kurulum komutu ayri bir on adim olarak degil, detected_files notu olarak raporlanir (install_command Rust'ta zaten
# `cargo build`; `&&` ile zincirlemek _DANGEROUS kuralini bozar). Satirlar _DANGEROUS filtresinden gecmis olmali.
_INIT_KIND = {"create", "init", "setup", "bootstrap", "new", "migrate"}
_SERVER_KIND = {"start", "serve", "server", "run", "daemon", "up"}
_INIT_STEP_NOTE = "README init adımı: {} (elle çalıştırılmalı olabilir)"


def init_server_chain(invocations: list) -> Optional[tuple]:
    """Pure: [(binary, args), ...] in README order -> (server_args, init_command) for the first binary whose
    README calls include both an init-kind and a server-kind subcommand (either order), else None."""
    for head in dict.fromkeys(h for h, _ in invocations):
        calls = [a for h, a in invocations if h == head and a]
        init = next((a for a in calls if a[0] in _INIT_KIND), None)
        server = next((a for a in calls if a[0] in _SERVER_KIND), None)
        if init and server:
            return list(server), shlex.join([head] + list(init))
    return None


def _strip_comment(line: str) -> str:
    """Fix #693: tirnak disinda, bosluktan sonraki `#` kabukta yorumdur (`-o openapi.yaml   # YAML, ...`)."""
    quote = ""
    for i, char in enumerate(line):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line


_SAMPLE_PATH = re.compile(r"^(?:\./|/)?(?:(?:my|your)[-_]|path/to/)")


def without_sample_paths(args: str, repo_dir: Path) -> str:
    """Fix #693: degeri depoda olmayan ornek klasor (`--dir ./my-go-project`) olan secenek atilir; uygulamanin varsayilani kalir."""
    out: list[str] = []
    for tok in shlex.split(args):
        flag, eq, value = tok.partition("=")
        if eq and flag.startswith("-") and _SAMPLE_PATH.match(value) and not (repo_dir / value).exists():
            continue
        if out and out[-1].startswith("-") and _SAMPLE_PATH.match(tok) and not (repo_dir / tok).exists():
            out.pop()
            continue
        out.append(tok)
    return shlex.join(out)


def _readme_invocations(repo_dir: Path, binary_names: list):
    """(binary, args) of every safe README example line starting with one of binary_names, in order."""
    repo_dir = Path(repo_dir)
    readme = next((repo_dir / n for n in ("README.md", "README", "readme.md", "README.txt")
                   if (repo_dir / n).is_file()), None)
    if not readme or not binary_names:
        return
    text = readme.read_text(encoding="utf-8", errors="ignore")
    for line in _candidate_lines(text):
        if line.startswith("$ "):
            line = line[2:].strip()
        line = _TRAILING_BG_AMP.sub("", _strip_comment(line))  # Fix #65, #693
        if _DANGEROUS.search(line):
            continue
        try:
            tokens = shlex.split(line)
        except ValueError:
            continue
        if not tokens:
            continue
        head = tokens[0]
        if head.startswith("./"):
            head = head[2:]
        # Fix #70: `cargo <alt>` satiri `cargo-<alt>` binary'si ile eslesir; kismi/farkli binary eslesmez
        if head == "cargo" and len(tokens) >= 2 and f"cargo-{tokens[1]}" in binary_names:
            yield f"cargo-{tokens[1]}", tokens[2:]
            continue
        if head not in binary_names:
            continue
        # Fix #125: `rovo = { version = "0.4.21" }` (Cargo.toml bagimlilik ornegi) ya da `name: value` komut degildir
        if len(tokens) > 1 and (tokens[1][:1] in ("=", ":", "{") or head.endswith(":")):
            continue
        yield head, tokens[1:]


def diagnose_early_exit(output_tail: str) -> Optional[str]:
    """TR+EN hint when an early exit looks like a missing required argument, else None."""
    if output_tail and _EARLY_EXIT_PATTERNS.search(output_tail):
        return _EARLY_EXIT_HINT
    return None
