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
        names += [b.get("name") for b in data.get("bin") or [] if b.get("name")]
        pkg_name = (data.get("package") or {}).get("name")
        if pkg_name:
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


def _subcmd_rank(args: list) -> int:
    """0 = server subcommand, 1 = flags only / other positional (README order kept), 2 = init/one-shot."""
    first = args[0] if args else ""
    if first in _SERVER_SUBCMDS:
        return 0
    if first in _ONESHOT_SUBCMDS:
        return 2
    return 1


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
        line = _TRAILING_BG_AMP.sub("", line)  # Fix #65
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
        if head not in binary_names:
            continue
        yield head, tokens[1:]


def diagnose_early_exit(output_tail: str) -> Optional[str]:
    """TR+EN hint when an early exit looks like a missing required argument, else None."""
    if output_tail and _EARLY_EXIT_PATTERNS.search(output_tail):
        return _EARLY_EXIT_HINT
    return None
