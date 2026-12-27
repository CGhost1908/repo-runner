"""Fix #922: Dockerfile yolu deponun kendi hatasiyla dustu -> README'nin kaynak komut dizisi kapsayicida tek deneme.

Kanit (ChurtLabs/FlintTrade, leftovers.md:1748): imaj derlendi, kapsayici `start.sh: line 62: exec: gunicorn: not found` ile cikti;
README:114-123 'Build from source' basliginda `uv sync`, `pnpm install`, `pnpm --filter ... build`, `python scripts/ft.py start`.
Genel neden: deponun Dockerfile'i eskimis, README ise dagitimin gercek yolunu veriyor.

Kural (hepsi koda degil depoya bakar; ad, yol ya da komut gomulu degildir):
- Yalniz Dockerfile yolunda (`docker build -t rr_... .` + `docker run`) ve hata deponun kendisindendir: derleme hatasi ya da
  `exec: X: not found`. Docker/ag/disk/bellek hatasi (urun kaynakli) bunlari tetiklemez.
- Kaynak: eslesen basligin (build from source, development, local setup ...) altindaki ILK kod blogu.
- Satirlar yalniz uv, pip, pnpm, npm, yarn ya da `python <depo ici betik>` ile baslar. `git clone` ve ardindan gelen `cd` yalniz
  atlanir. Dizide `&&`, `|`, `;`, `$( )`, yonlendirme, curl/wget, sudo, apt/apk/brew, indirme betigi, URL ya da depo disi yol
  varsa dizi TUMUYLE reddedilir (None; davranis birebir ayni).
- Dizi yalniz kapsayicida kosar (python imaji + gerekirse Node, ya da yalniz Node ise node imaji); port yalniz 127.0.0.1'e baglanir.
  Sure, bellek siniri ve basari olcutu bu modulde degismez.
- Sir uydurulmaz: gunluk parola/anahtar dosyasi istiyorsa ve dizideki depo betigi onu uretmiyorsa koşu insan girdisi kalir (None).
"""
import re
from pathlib import Path
from typing import Callable, Optional

RETRY_KEY = "readme_source_fallback"
MAX_STEPS = 8
TAIL = 400
_PYTHON = ("uv", "pip", "pip3", "python", "python3")
_NODE = ("pnpm", "npm", "yarn")
_BUILD = re.compile(r'^docker build -t (rr_[a-z0-9]+)(?: -f "[^"]+")? \.$')
_EXEC_NOT_FOUND = re.compile(r"""exec: ["']?[\w./+-]+["']?: (?:executable file )?not found""")
_BUILD_FAILED = re.compile(r"failed to solve|did not complete successfully|returned a non-zero code")
_PRODUCT = re.compile(
    r"Cannot connect to the Docker daemon|error during connect|no space left on device|TLS handshake timeout|i/o timeout|"
    r"connection refused|toomanyrequests|pull access denied|context deadline exceeded|dial tcp|failed to resolve source metadata|"
    r"unauthorized|exit code: 137|Out of memory|\bOOM\b", re.IGNORECASE)
_HEADING = re.compile(r"^(#{1,6})\s*(.*)$")
_TITLE = re.compile(r"build(?:ing)? from source|from source|development|developing|local (?:setup|development)|dev(?:elopment)? setup",
                    re.IGNORECASE)
_FENCE = re.compile(r"^\s*(```|~~~)")
_SKIPPED = re.compile(r"^(?:git clone\b|cd\s+[\w.-]+$)")
_FORBIDDEN = re.compile(
    r"&|\||;|\$|`|[<>\\]|://|\.\./|(?:^|\s)[/~]|\b(?:curl|wget|sudo|apt|apt-get|apk|brew|bash|sh|zsh|eval|source|chmod|dlx|npx|exec)\b"
    r"|\.sh\b", re.IGNORECASE)
_SCRIPT = re.compile(r"^python3? ([\w./-]+\.py)(?: .*)?$")
_STARTS = re.compile(r"^(?:python3? \S+\.py\b.*|uv run\b.*|(?:pnpm|npm|yarn)(?: --filter \S+)?(?: run)? (?:start|dev|serve|preview)\b.*)$")
_WANTS_SECRET = re.compile(
    r"(?:password|passphrase|master key|secret key|api[_ -]?key|key ?file|\.key|token)\b[^\n]{0,80}"
    r"(?:missing|not found|required|does not exist|no such file|not set|empty)|"
    r"(?:missing|no|required|set|provide)[^\n]{0,40}(?:password|passphrase|master key|secret key|api[_ -]?key|key ?file)",
    re.IGNORECASE)
_GENERATES = re.compile(r"token_hex|token_urlsafe|urandom|generate|secrets\.|keygen|getpass|openssl rand", re.IGNORECASE)


def _tail(lines) -> list[str]:
    items = [str(x) for x in (lines or ())]
    start = max((i for i, x in enumerate(items) if x.startswith("$ docker ")), default=0)
    return items[start:][-TAIL:]


def own_failure(items: list[str]) -> bool:
    """Deponun kendi hatasi: `exec: X: not found` ya da derleme hatasi; urun kaynakli imza varsa hayir."""
    text = "\n".join(items)
    if _PRODUCT.search(text):
        return False
    return bool(_EXEC_NOT_FOUND.search(text) or _BUILD_FAILED.search(text))


def _section(readme: str) -> Optional[tuple[str, list[str]]]:
    """(baslik, ilk kod blogunun satirlari): eslesen ilk baslik altinda kod blogu olan ilk bolum."""
    rows = readme.splitlines()
    for i, row in enumerate(rows):
        head = _HEADING.match(row)
        if not head or not _TITLE.search(head.group(2)):
            continue
        level, block, inside = len(head.group(1)), [], False
        for nxt in rows[i + 1:]:
            if not inside and (m := _HEADING.match(nxt)) and len(m.group(1)) <= level:
                break
            if _FENCE.match(nxt):
                if inside:
                    return head.group(2).strip(), block
                inside = True
            elif inside:
                block.append(nxt)
    return None


def steps_from(block: list[str], repo_dir: Path) -> Optional[list[str]]:
    """Kabul edilen komut satirlari ya da None (tek yasak nokta dizinin tamamini reddeder)."""
    steps, cloned = [], False
    for raw in block:
        line = re.sub(r"\s+#.*$", "", raw.strip().removeprefix("$ ").strip())
        if not line or line.startswith("#"):
            continue
        if line.startswith("git clone") and not _FORBIDDEN.search(re.sub(r"\S+://\S+|git@\S+", "", line)):
            cloned = True
            continue
        if cloned and _SKIPPED.match(line):
            continue
        tool = line.split(" ", 1)[0]
        if _FORBIDDEN.search(line) or tool not in (*_PYTHON, *_NODE):
            return None
        if tool in ("python", "python3") and not ((m := _SCRIPT.match(line)) and (repo_dir / m.group(1)).is_file()):
            return None
        steps.append(line)
    return steps if 0 < len(steps) <= MAX_STEPS and _STARTS.match(steps[-1]) else None


def _generates_secret(steps: list[str], repo_dir: Path) -> bool:
    for step in steps:
        if (m := _SCRIPT.match(step)):
            try:
                if _GENERATES.search((repo_dir / m.group(1)).read_text(encoding="utf-8", errors="ignore")):
                    return True
            except OSError:
                pass
    return False


RUST_PREINSTALL = ("(cd /app && { rustup show active-toolchain > /dev/null 2>&1 || rustc --version > /dev/null; }) || "
                   "echo 'UYARI: rust arac zinciri onceden kurulamadi, devam ediliyor'")


def _container(steps: list[str], repo_dir: Path, port: int, tag_exists: Callable[[str], bool], notes: list[str]) -> Optional[str]:
    from backend.services import container_node, node_pm, polyglot, windows_container
    tools = {s.split(" ", 1)[0] for s in steps}
    python, node = bool(tools & set(_PYTHON)), bool(tools & set(_NODE))
    pre = []
    if python:
        image = windows_container._linux_python_image(repo_dir, "")
        if "uv" in tools:  # Fix #594: resmi Python imajinda uv yok; yalniz konteynere kurulur
            pre.append("pip install -q uv")
        if any((repo_dir / n).is_file() for n in ("rust-toolchain.toml", "rust-toolchain")) or windows_container._needs_rust(repo_dir):
            # Fix #925: `uv sync` deponun Rust eklentilerini derler (FlintTrade), imajda Rust yok; derleme ciktisi bagli klasore
            # yazilmaz (bagli klasor yavas, depo dizini kirlenmez)
            # Fix #929: depodaki rust-toolchain(.toml) arac zinciri, paralel maturin derlemeleri ayni anda cargo metadata cagirinca
            # iki rustup ayni .partial dosyasinda yarisir (os error 2); bu yuzden once /app'te tek ve sirali kurulur
            pre.append(f"{windows_container.RUSTUP}; {RUST_PREINSTALL}; export CARGO_TARGET_DIR=/tmp/rr-target")
        major = container_node.major_in(repo_dir) if node else 0
        if node:
            pre.append(container_node.prelude(major))  # Fix #783: Node tasimayan imajda Node
    else:
        major = node_pm.declared_node_major(repo_dir) or container_node.DEFAULT_MAJOR
        image = f"node:{node_pm.node_image_tag(repo_dir, major)}"
        if not tag_exists(image.split(":", 1)[1]):
            notes.append(f"README kaynak yolu (#922) kapsamıyor: {image} imajı yok; mevcut imajlarla çalıştırılamadı, yedek denenmedi.")
            return None
    if tools & {"pnpm", "yarn"}:
        pin = node_pm.pnpm_engine_pin(repo_dir) if major >= 16 and "pnpm" in tools else ""
        fetch = node_pm.corepack_fetch("pnpm" if "pnpm" in tools else "yarn", pin or "") if major >= 16 else ""
        pre.append("export COREPACK_ENABLE_DOWNLOAD_PROMPT=0 && " + (node_pm._pnpm_prep(major) + fetch).rstrip(" &"))
    install = " && ".join(steps[:-1]) or None
    return polyglot._containerize(repo_dir, port, image, install, steps[-1], pre="; ".join(pre), loopback_publish=True)


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, tag_exists: Optional[Callable[[str], bool]] = None,
               notes: Optional[list[str]] = None) -> Optional[tuple[dict, str]]:
    """(yeni servis, README basligi) ya da None. Donerse `run[RETRY_KEY]` dolmustur; None'da hicbir sey degismez."""
    notes = notes if notes is not None else []
    if run.get(RETRY_KEY) or not _BUILD.match(str(svc.get("install_command") or "")) or \
            not str(svc.get("run_command") or "").startswith("docker run "):
        return None
    items = _tail(lines)
    if not own_failure(items):
        return None
    readme = next((p for p in (repo_dir / n for n in ("README.md", "readme.md", "Readme.md")) if p.is_file()), None)
    try:
        found = _section(readme.read_text(encoding="utf-8", errors="ignore")) if readme else None
    except OSError:
        return None
    if found is None or (steps := steps_from(found[1], repo_dir)) is None:
        return None
    if _WANTS_SECRET.search("\n".join(items)) and not _generates_secret(steps, repo_dir):
        return None  # Sir uydurulmaz: koşu insan girdisi kalir
    from backend.services import node_pm
    cmd = _container(steps, repo_dir, int(svc.get("port") or 0), tag_exists or node_pm.docker_node_tag_exists, notes)
    if cmd is None:
        return None
    run[RETRY_KEY] = found[0]
    return {**svc, "framework": "python_docker" if set(s.split(" ", 1)[0] for s in steps) & set(_PYTHON) else "node_docker",
            "install_command": None, "run_command": cmd}, found[0]
