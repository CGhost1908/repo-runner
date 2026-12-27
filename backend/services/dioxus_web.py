"""Fix #528: Dioxus web/fullstack uygulamasi `cargo run` ile degil, deponun araci `dx` ile derlenir.

Kanit (rust-ui/ui e6e34ee): `cargo run` 9 dk derleyip `cannot call wasm-bindgen imported functions on non-wasm targets`
ile 134 koduyla cikti. README ve Dockerfile `dx` kullaniyor; Dockerfile `dx build --fullstack` ciktisindaki
`target/dx/<ad>/.../web/server`i calistiriyor. Ayni yol burada uygulanir. `dx serve` bilerek secilmedi: derleme surerken
"Building" sayfasini 200 ile verir (serve/server.rs build_status_middleware), saglik kontrolu yanlis basari sayar.
Fix #650 (rust-ui/ui e7d2f80): `dx` istemciyi (559 paket) ve sunucuyu (523) AYNI ANDA derler; CARGO_BUILD_JOBS=2 ikisine ayri ayri
uygulanir ve bellek 509. sn'de tukenir (exit 137). `--force-sequential` ile sirayla derlenir (e6e34ee: sunucu tek basina 9 dk'da bitti).
CLI surumu Cargo.lock'taki dioxus surumudur (ayni surum olmazsa wasm varliklari uyusmaz) ve yalniz konteynere kurulur.
"""
import re
from pathlib import Path
from typing import Optional

_RELEASE = "https://github.com/DioxusLabs/dioxus/releases/download/v{v}/dx-$(uname -m)-unknown-linux-gnu.tar.gz"
_VERSION = re.compile(r'name = "dioxus"\s*\nversion = "(\d+)\.(\d+)\.([\w.+-]+)"')
_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
_TARGET = "wasm32-unknown-unknown"
NOTE = "Fix #528: Dioxus web uygulaması `cargo run` yerine `dx build` ile derlenir (dioxus-cli {v}, yalnız konteynerde)"


def _toml(path: Path) -> dict:
    from backend.services.polyglot import _toml as read
    return read(path)


def _features(manifest: dict) -> tuple[set, set]:
    """(varsayilan ozelliklerle acilan her sey, dioxus bagimliligina dogrudan yazilan ozellikler)"""
    table = manifest.get("features") or {}
    seen: set = set()
    todo = list(table.get("default") or [])
    while todo:
        name = str(todo.pop())
        if name not in seen:
            seen.add(name)
            todo.extend(table.get(name) or [])
    dep = (manifest.get("dependencies") or {}).get("dioxus")
    return seen, set((dep.get("features") or []) if isinstance(dep, dict) else [])


def plan(repo_dir: Path, port: int) -> Optional[dict]:
    """`_plan` sozlugunun docker-only parcalari; kokte Dioxus web paketi yoksa None."""
    if not (repo_dir / "Dioxus.toml").is_file():
        return None
    manifest = _toml(repo_dir / "Cargo.toml")
    package = (manifest.get("package") or {}).get("name")
    if not package or "dioxus" not in (manifest.get("dependencies") or {}):
        return None
    enabled, direct = _features(manifest)
    on = enabled | {f"dioxus/{f}" for f in direct}
    if not on & {"web", "dioxus/web"}:
        return None  # masaustu/mobil uygulama ya da platformu bildirilmemis paket
    bins = [b.get("name") for b in manifest.get("bin") or [] if isinstance(b, dict) and b.get("name")]
    name = bins[0] if len(bins) == 1 else package
    lock = repo_dir / "Cargo.lock"
    m = _VERSION.search(lock.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")) if lock.is_file() else None
    if not m or not _NAME.match(name) or len(bins) > 1:
        return None
    version = ".".join(m.groups())
    fullstack = "dioxus/fullstack" in on and "server" in (manifest.get("features") or {})
    install_cli = f"cargo install --locked dioxus-cli --version {version}"
    if (int(m.group(1)), int(m.group(2))) >= (0, 7):  # bu ad kalibiyla hazir ikili 0.7'den beri var
        install_cli = f"(curl -fsSL {_RELEASE.format(v=version)} | tar xz -C /usr/local/cargo/bin dx || {install_cli})"
    out = f"target/dx/{name}/debug/web"
    build = "dx build --web --debug-symbols false" + (" --fullstack --force-sequential true" if fullstack else "")
    serve = f"IP=0.0.0.0 PORT={port} ./{out}/server" if fullstack else f"python3 -m http.server {port} --directory {out}/public"
    return {"run": f"rustup target add {_TARGET} && {install_cli} && {build} && {serve}", "install": None,
            "docker_only": True, "note": NOTE.format(v=version)}
