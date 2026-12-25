"""Fix #785: deponun Dockerfile'i ile yapilan `docker build`de Rust'in agir release profili hafifletilir.

Kanit (kromatv/kroma 658a627.log:5976): `RUN touch src/main.rs && cargo build --locked --release` 538. sn'de basladi, 1621. sn'de
hala suruyordu ve kosu kesildi. server/Cargo.toml `lto = true`, `codegen-units = 1`: son paket butun bagimliliklarla tek parca, tek
cekirdekte iyilestirilir; calisan programin davranisi degismez, yalniz hizi. (Bagimlilik derlemesi 422 sn, `bun install` 147 sn.)
Kural: baglamdaki bir Cargo.toml bu ayarlardan birini istiyorsa Dockerfile'in KOPYASINDA `cargo build/install` komutlarinin basina
cargo'nun kendi ortam degiskenleri yazilir. Depodaki dosya ve satir sayisi degismez (#581 satir numarasina bakar).
"""
import re
import tomllib
from pathlib import Path
from typing import Callable

from backend.services import path_guard
from backend.services.stack_info import iter_repo_files, read_text_any

_PROFILE = "CARGO_PROFILE_RELEASE_LTO=off CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16"
# Yalniz komut konumundaki cargo: `time cargo`, `echo "cargo ..."` ve yorum satirlari eslesmez
_CARGO = re.compile(r"((?:^[ \t]*RUN(?:\s+--\S+)*\s|&&|\|\||;|\()\s*(?:\\\s*\n\s*)?)(cargo\s+(?:\+\S+\s+)?(?:build|install|chef\s+cook)\b)", re.M | re.I)


def copies_dir() -> Path:
    return Path.home() / ".repo-runner" / "dockerfiles"


def _light(text: str) -> str:
    return _CARGO.sub(lambda m: f"{m.group(1)}{_PROFILE} {m.group(2)}", text)


def _heavy_profile(folder: Path) -> bool:
    for path in iter_repo_files(folder, (".toml",)):
        if path.name != "Cargo.toml":
            continue
        try:
            release = tomllib.loads(read_text_any(path)).get("profile", {}).get("release", {})
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(release, dict) and (release.get("lto") in (True, "fat") or release.get("codegen-units") == 1):
            return True
    return False


def lighten(repo_dir: Path, tokens: list[str], log: Callable[[str], None]) -> list[str]:
    """`docker build` komutu; kural uygulanmiyorsa aynen doner."""
    if tokens[:2] != ["docker", "build"] or len(tokens) < 3 or tokens[-1].startswith("-"):
        return tokens
    at = tokens.index("-f") + 1 if "-f" in tokens else None
    context = repo_dir / tokens[-1]
    source = repo_dir / tokens[at] if at else context / "Dockerfile"
    known = path_guard.is_inside(repo_dir, source) or path_guard.is_inside(copies_dir(), source)
    if not known or not source.is_file() or source.with_name(source.name + ".dockerignore").exists():
        return tokens
    try:
        text = read_text_any(source)
        light = _light(text)
        if light == text or not _heavy_profile(context):
            return tokens
        target = copies_dir() / re.sub(r"[^\w.-]", "_", repo_dir.name) / "Dockerfile.hafif"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(light, encoding="utf-8", newline="\n")
    except OSError:
        return tokens
    log("[RULE] Cargo release profili ağır (lto/codegen-units=1): imaj, geçici bir Dockerfile kopyasıyla hızlı profilde "
        "derleniyor; depo dosyaları değişmedi (Fix #785).")
    if at:
        return [*tokens[:at], target.as_posix(), *tokens[at + 1:]]
    return [*tokens[:-1], "-f", target.as_posix(), tokens[-1]]
