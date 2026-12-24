"""Fix #529: Rust paketi depoda OLMAYAN uretilmis bir dosyayi gomuyorsa ve deponun kendi calistirma talimati ayni aracin
npm'de yayimlanmis ikilisini kullanan bir workspace uygulamasini gosteriyorsa o uygulama calistirilir.

Kanit (rari-build/rari 5e1f387): `couldn't read .../snapshots/RARI_SNAPSHOT.bin` + `include_bytes!`; dosyayi ayri bir V8
derlemesi uretir (justfile `build-snapshot`). README "There's no Rust to write or compile. The runtime installs from npm as
a prebuilt binary"; justfile `dev: pnpm --filter @rari/web dev`; web betikleri `rari build` / `rari start`.
Uretim betikleri secilir: gelistirme sunuculari konteynerde localhost'a baglanir, `start` ise PORT'u okur.
"""
import json
import re
from pathlib import Path
from typing import Optional

_MISSING_INCLUDE = re.compile(r"error: couldn't (?:read|find file) `([^`]+)`")
_INCLUDE = re.compile(r"\binclude(?:_bytes|_str)?!\s*\(")
_FILTER = re.compile(r"(?m)^[ \t]*pnpm (?:--filter|-F)[ =](@?[\w./-]+) (?:run )?(?:dev|start)[ \t]*$")
_DOCS = ("justfile", "Justfile", "README.md", "CONTRIBUTING.md", ".github/CONTRIBUTING.md")
_HOST_ARG = re.compile(r"""\.long\(\s*"host"\s*\)""")
_MAX_FILE = 400_000


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:_MAX_FILE] if path.is_file() else ""
    except OSError:
        return ""


def _json(path: Path) -> dict:
    try:
        data = json.loads(_read(path) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def missing_include(lines) -> Optional[str]:
    items = [str(x) for x in lines or ()]
    for i, line in enumerate(items):
        if (m := _MISSING_INCLUDE.search(line)) and any(_INCLUDE.search(x) for x in items[i:i + 5]):
            return m.group(1)
    return None


def _rust_crate(repo_dir: Path, name: str) -> Optional[Path]:
    from backend.services.polyglot import _toml
    for manifest in (repo_dir / "Cargo.toml", *sorted(repo_dir.glob("crates/*/Cargo.toml"))):
        if manifest.is_file() and (_toml(manifest).get("package") or {}).get("name") == name:
            return manifest.parent
    return None


def plan(lines, repo_dir: Path, port: int) -> Optional[dict]:
    """Node servisi (yerel bicim; cagiran konteynere cevirir) ya da None."""
    from backend.services.detector_node import _workspace_package_jsons
    missing = missing_include(lines)
    if not missing or (repo_dir / missing).exists() or not (repo_dir / "pnpm-lock.yaml").is_file():
        return None
    named = {n for doc in _DOCS for n in _FILTER.findall(_read(repo_dir / doc))}
    if len(named) != 1:
        return None
    name = named.pop()
    pkg = next((p for p in _workspace_package_jsons(repo_dir) if _json(p).get("name") == name), None)
    data = _json(pkg) if pkg else {}
    scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    tool = (str(scripts.get("start") or "").split() or [""])[0]
    crate = _rust_crate(repo_dir, tool) if tool in (data.get("dependencies") or {}) and scripts.get("build") else None
    if crate is None:
        return None
    host = " --host 0.0.0.0" if any(_HOST_ARG.search(_read(crate / "src" / f)) for f in ("main.rs", "cli.rs", "args.rs")) else ""
    return {"framework": "node", "working_dir": ".", "install_command": "pnpm install", "port": port,
            "package_dir": pkg.parent, "run_command": f"pnpm --filter {name} run build && pnpm --filter {name} start{host}"}
