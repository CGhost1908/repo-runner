"""Fix #561: gomulu arayuzu WebAssembly olarak derleyen depo betigi (`scripts/build-web.sh`) cargo'dan once calisir.

Kanit (MateoCerquetella/agentum): README `scripts/build-web.sh && cargo build -p agentum`; betik `crates/agentum-web/dist`i
wasm-bindgen + wasm-opt ile uretir. #196 bos klasor actigi icin sunucu derlendi ama kok 404 verdi. Betigin istedigi
araclar yalniz konteynere kurulur; derleme basarisizsa bos klasor kalir ve akis eskisi gibi surer.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import command_risk, container_node
from backend.services.stack_info import read_text_any

_TARGET = "wasm32-unknown-unknown"
_BINDGEN = re.compile(r'name = "wasm-bindgen"\s*\nversion = "([\d.]+)"')
_RELEASE = ("https://github.com/rustwasm/wasm-bindgen/releases/download/{v}/"
            "wasm-bindgen-{v}-$(uname -m)-unknown-linux-musl.tar.gz")
_APT_TOOLS = {"wasm-opt": "binaryen", "brotli": "brotli"}
_SAFE_PATH = re.compile(r"[\w./-]+")
NOTE = "Fix #561: gömülü WebAssembly arayüzü deponun {script} betiğiyle konteynerde derlenir"


def build_script(repo_dir: Path, embed_dir: str) -> Optional[str]:
    """Eksik gomulu klasoru wasm-bindgen ile ureten TEK depo betigi."""
    parent = Path(embed_dir).parent.as_posix()
    found = []
    for path in sorted([*repo_dir.glob("*.sh"), *repo_dir.glob("scripts/*.sh")]):
        text = read_text_any(path)
        if "wasm-bindgen" in text and _TARGET in text and parent not in (".", "") and parent in text:
            found.append((path, text))
    if len(found) != 1 or command_risk.assess(found[0][1].splitlines()):
        return None
    rel = found[0][0].relative_to(repo_dir).as_posix()
    return rel if _SAFE_PATH.fullmatch(rel) else None


def prelude(repo_dir: Path, embed_dirs: list[str]) -> tuple[str, str]:
    """(konteyner on komutu, not); kosullar tutmazsa ('', '')."""
    lock = repo_dir / "Cargo.lock"
    version = _BINDGEN.search(read_text_any(lock).replace("\r\n", "\n")) if lock.is_file() else None
    script = build_script(repo_dir, embed_dirs[0]) if len(embed_dirs) == 1 and version else None
    if not script:
        return "", ""
    text = read_text_any(repo_dir / script)
    packages = [pkg for tool, pkg in sorted(_APT_TOOLS.items()) if re.search(rf"^[^#\n]*\b{tool}\b", text, re.M)]
    bun = bool(re.search(r"^[^#\n]*\bbun\b", text, re.M))
    node = bun or bool(re.search(r"^[^#\n]*\b(?:npm|node)\b", text, re.M))
    v = version.group(1)
    steps = [f"rustup target add {_TARGET}"]
    if packages:
        steps.append(f"apt-get update && apt-get install -y --no-install-recommends {' '.join(packages)}")
    if node:
        steps.append(container_node.prelude(container_node.major_in(repo_dir)))  # Fix #783
    if bun:
        steps.append("npm install -g bun")
    steps.append(f"(curl -fsSL {_RELEASE.format(v=v)} | tar xz --strip-components=1 -C /usr/local/cargo/bin "
                 f"|| cargo install --locked wasm-bindgen-cli --version {v})")
    steps.append(f"bash {script}")
    return (f"({' && '.join(steps)} || echo 'UYARI: WebAssembly arayuzu derlenemedi, bos klasorle devam')",
            NOTE.format(script=script))
