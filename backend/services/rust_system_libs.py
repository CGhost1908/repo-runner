"""Fix #536: GTK `-sys` crate'leri resmi `rust:1` imajinda bulunmayan sistem kutuphanesi ister; derlemeden once kurulur.

davefx/clipboardwire (551180a.log:557-597): `cargo run` `gdk-sys v0.18.2` derlerken `pkg-config --libs --cflags gdk-3.0`
"Package gdk-3.0 was not found" ile durdu; imajda libgtk-3-dev yok (apt'ta var). Neden Cargo.lock'ta gorulur: `gtk-sys` /
`gdk-sys` (GTK 3) ya da `gtk4-sys` / `gdk4-sys` (GTK 4) crate'lerinin kendisi, bunlar derleme betiginde pkg-config'e sorar.
Cargo.lock'ta bu crate'lerden biri varsa YALNIZ Docker yolunda derlemeden once ilgili -dev paketi kurulur (#192 libclang ile
ayni `docker_pre` yolu; apt hatasi uyari yazar, derleme surer). Bu crate'ler yoksa komut birebir eskisi gibi kalir.
"""
import re
from pathlib import Path

# crate -> Debian paketi (sabit tablo: shell komutuna girer, kullanici girdisi degil)
CRATE_PACKAGES = {
    "gtk-sys": "libgtk-3-dev",
    "gdk-sys": "libgtk-3-dev",
    "gtk4-sys": "libgtk-4-dev",
    "gdk4-sys": "libgtk-4-dev",
}
_LOCK_NAME = re.compile(r'^name = "([^"]+)"', re.MULTILINE)


def packages(repo_dir: Path) -> list[str]:
    """Cargo.lock'taki GTK -sys crate'lerinin ister paketler (sirali, tekrarsiz); yoksa bos."""
    lock = repo_dir / "Cargo.lock"
    try:
        text = lock.read_text(encoding="utf-8", errors="ignore") if lock.is_file() else ""
    except OSError:
        return []
    names = set(_LOCK_NAME.findall(text))
    return sorted({pkg for crate, pkg in CRATE_PACKAGES.items() if crate in names})


def prelude(repo_dir: Path) -> tuple[str, str]:
    """(konteyner on komutu, gunluk notu); sinyal yoksa ("", "")."""
    pkgs = packages(repo_dir)
    if not pkgs:
        return "", ""
    joined = " ".join(pkgs)
    pre = (f"(apt-get update && apt-get install -y --no-install-recommends {joined}"
           f" || echo 'UYARI: {joined} kurulamadi, derlemeye devam ediliyor')")
    return pre, f"Fix #536: GTK -sys bağımlılığı (pkg-config gerekir); konteynerde {joined} kurulur"
