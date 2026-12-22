"""Fix #196: `#[derive(RustEmbed)] #[folder = "..."]` klasoru depoda yoksa Rust derlenmez.

xichan96/dinotty (`frontend/dist/`) ve MateoCerquetella/agentum (`../agentum-web/dist/`): gomulen arayuz dizini bir
derleme ciktisidir, depoda yoktur. rust-embed-impl `folder '...' does not exist` der, `Assets::get` hic uretilmez ve
cargo `E0599 no associated function named get` ile 101 koduyla duser (iki repo, her biri uc commit'te ayni imza).
Plan analizi yan etkisizdir: yalniz .rs dosyalarini okur ve konteynerde `cargo build`'den once calisacak `mkdir -p`
parcasini uretir. Bos klasor yeter: rust-embed'in hata ayiklama derlemesi dosyalari calisma aninda diskten okur, var olan
klasor ve dosya degismez; arayuz derlenmesi repoya ozeldir ve burada yapilmaz. Klasor yolu manifest dizinine goredir
(`CARGO_MANIFEST_DIR`); repo disina cikan, ortam degiskeni/mutlak yol iceren ya da guvenli olmayan adlar atlanir.
"""
import os
import re
from pathlib import Path
from typing import Optional

_DERIVE = re.compile(r"derive\s*\([^)]*\b(?:Rust)?Embed\b[^)]*\)\s*\]((?:\s*#\s*\[[^\]]*\])*)")
_FOLDER = re.compile(r'folder\s*=\s*"([^"\\]+)"')
_SAFE = re.compile(r"^[A-Za-z0-9_./@+-]+$")
_SKIP_DIRS = {".git", "target", "node_modules", "vendor", ".cargo", "dist", "build"}
_MAX_FILES = 400
_MAX_BYTES = 400_000
_MAX_DIRS = 5

NOTE = "Fix #196: rust-embed klasörü yok (arayüz derleme çıktısı); konteynerde boş klasör açılır"


def _manifest_dir(rs: Path, root: Path) -> Optional[Path]:
    d = rs.parent
    while True:
        if (d / "Cargo.toml").is_file():
            return d
        if d == root or root not in d.parents:
            return None
        d = d.parent


def missing_embed_dirs(repo_dir: Path) -> list[str]:
    """Depo kokune gore, eksik rust-embed klasorleri (posix, en cok _MAX_DIRS)."""
    root = Path(os.path.normpath(repo_dir.resolve()))
    found: list[str] = []
    seen = 0
    for cur, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            if not name.endswith(".rs"):
                continue
            seen += 1
            if seen > _MAX_FILES:
                return found
            path = Path(cur) / name
            try:
                if path.stat().st_size > _MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in _DERIVE.finditer(text):
                f = _FOLDER.search(m.group(1))
                if not f:
                    continue
                folder = f.group(1)
                if "$" in folder or "{" in folder or folder.startswith("/") or ":" in folder:
                    continue
                base = _manifest_dir(path, root)
                if base is None:
                    continue
                target = Path(os.path.normpath(base / folder))
                try:
                    rel = target.relative_to(root).as_posix()
                except ValueError:
                    continue
                if rel in (".", "") or not _SAFE.match(rel) or target.exists() or rel in found:
                    continue
                found.append(rel)
                if len(found) >= _MAX_DIRS:
                    return found
    return found


def embed_prelude(repo_dir: Path) -> str:
    """Konteyner `pre` parcasi; eksik klasor yoksa bos dize (komut degismez)."""
    dirs = missing_embed_dirs(repo_dir)
    return f"mkdir -p {' '.join(dirs)}" if dirs else ""
