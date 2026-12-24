"""Fix #601: uygulama `.env`yi surec ortamini EZEREK okuyorsa yan servis adresleri ortamdan verilemez; dosyaya yazilir.

Kanit: Monamoxie/metton-app (63cc551). postgres yan servisi hazirdi ve surece `DB_HOST=127.0.0.1` verildi, ama manage.py
`dotenv.read_dotenv(<kok>/.env, override=True)` cagiriyor; kopyalanan `.env`deki `DB_HOST=postgres` geri geldi:
`could not translate host name "postgres" to address`.

Kural: kaynakta `load_dotenv/read_dotenv(..., override=True)` ya da `dotenv.config({override: true})` varsa, kosu icin zaten
surece verilen degerler kok ve servis klasorundeki `.env`de ayni ada yazilir. Yeni ad eklenmez. Eski satir `MARK` yorumuyla
saklanir ve her baslatmadan once geri konur: sonraki kosu (baska port, konteyner) deponun kendi degerinden baslar.
"""
from __future__ import annotations

import re
from pathlib import Path

from backend.services import path_guard, sidecars
from backend.services.stack_info import iter_repo_files, read_text_any

MARK = "# repo-runner onceki deger: "
_OVERRIDES = re.compile(r"\b(?:load_dotenv|read_dotenv)\([^\n]*\boverride\s*=\s*True|"
                        r"\bdotenv\.config\(\s*\{[^}]*\boverride\s*:\s*true")
_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=")
_MAX_FILES = 400


def overrides_process_env(svc_dir: Path) -> bool:
    return any(_OVERRIDES.search(read_text_any(f))
               for f in iter_repo_files(svc_dir, (".py", ".js", ".mjs", ".cjs", ".ts"), max_files=_MAX_FILES))


def _env_files(repo_dir: Path, svc_dir: Path) -> list[Path]:
    files = [d / ".env" for d in dict.fromkeys((repo_dir.resolve(), svc_dir.resolve()))]
    return [f for f in files if f.is_file() and path_guard.is_inside(repo_dir, f)]


def restore(repo_dir: Path, svc_dir: Path) -> None:
    """Onceki kosuda yazilan degerlerin yerine deponun kendi satirlari doner."""
    for path in _env_files(repo_dir, svc_dir):
        lines = read_text_any(path).splitlines()
        if not any(ln.startswith(MARK) for ln in lines):
            continue
        out: list[str] = []
        skip = False
        for ln in lines:
            if skip:
                skip = False
            elif ln.startswith(MARK):
                out.append(ln[len(MARK):])
                skip = True  # hemen altindaki satir bizim yazdigimiz degerdi
            else:
                out.append(ln)
        path.write_text("\n".join(out) + "\n", encoding="utf-8")


def pin(repo_dir: Path, svc_dir: Path, values: dict[str, str], moved: dict[int, int]) -> list[str]:
    """`values` (surece verilen yan servis ortami) `.env`ye yazilir; degisen adlar doner. `moved`: tasinan yan servis portlari."""
    files = _env_files(repo_dir, svc_dir)
    if not files or not (values or moved) or not overrides_process_env(svc_dir):
        return []
    changed: list[str] = []
    for path in files:
        own = sidecars.read_dotenv(path)
        wanted = {**own, **{k: v for k, v in values.items() if k in own}}
        wanted.update(sidecars.remap_env(wanted, moved))
        out: list[str] = []
        for ln in read_text_any(path).splitlines():
            m = _LINE.match(ln)
            key = m.group(1) if m else ""
            if key and wanted.get(key) != own.get(key):
                already = bool(out) and out[-1].startswith(MARK)  # Fix #607: baska servis icin yazilmis; asil satir korunur
                out += [f"{key}={wanted[key]}"] if already else [MARK + ln, f"{key}={wanted[key]}"]
                changed.append(key)
            else:
                out.append(ln)
        if any(ln.startswith(MARK) for ln in out):
            path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return list(dict.fromkeys(changed))
