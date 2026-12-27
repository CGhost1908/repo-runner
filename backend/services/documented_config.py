"""Fix #472: belgede tam ornegi verilen ama depoda bulunmayan yapilandirma dosyasi o ornekten uretilir.

opendatateam/udata: `ConfigError: API_TOKEN_SECRET must be set to a unique, random value.` Uygulama calisma dizininde
`udata.cfg` ariyor; docs/getting-started.md "A sample content of `udata.cfg` for local development is shown below."
cumlesinin altinda dosyanin tamamini veriyor. Uc kosul birden aranir: belge cumlesi dosya adini ve ornek/icerik
sozcugunu tasir ve hemen ardindan kod blogu gelir; ayni ad kaynak kodda dizge olarak gecer; dosya depoda yoktur.
"""
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard
from backend.services.stack_info import iter_repo_files, read_text_any

_EXT = r"(?:cfg|ini|toml|ya?ml|json|conf)"
_BLOCK = re.compile(
    rf"^(?P<line>[^\n]*`(?P<name>[A-Za-z0-9_-][\w.-]*\.{_EXT})`[^\n]*)\n[ \t]*\n?```[^\n]*\n(?P<body>.*?)\n```", re.M | re.S)
_SAMPLE = re.compile(r"\b(?:samples?|examples?|content|contents)\b", re.IGNORECASE)
_EDIT_ONLY = re.compile(r"\b(?:add|append|output|snippet|section|part|existing)\b", re.IGNORECASE)
_SOURCE_EXTS = (".py", ".rb", ".js", ".ts", ".go", ".rs", ".php")
_MAX_DOCS, _MAX_SOURCES, _MAX_BYTES = 40, 1500, 64 * 1024


def _docs(repo_dir: Path) -> list[Path]:
    files = sorted(repo_dir.glob("README*.md"))
    for name in ("docs", "doc"):
        files += sorted((repo_dir / name).glob("*.md"))
    return [f for f in files if f.is_file() and path_guard.is_inside(repo_dir, f)][:_MAX_DOCS]


def _samples(repo_dir: Path) -> dict[str, tuple[str, str]]:
    """{dosya adi: (govde, belge yolu)}; ilk belge kazanir. Kesik (`...`) ya da ekleme anlatan ornek alinmaz."""
    out: dict[str, tuple[str, str]] = {}
    for doc in _docs(repo_dir):
        try:
            text = doc.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
        except OSError:
            continue
        for m in _BLOCK.finditer(text):
            body = m.group("body")
            if (not _SAMPLE.search(m.group("line")) or _EDIT_ONLY.search(m.group("line")) or len(body) > _MAX_BYTES
                    or re.search(r"^\s*(?:#\s*)?(?:\.\.\.|…)\s*$", body, re.M) or body.lstrip().startswith("$ ")):
                continue
            out.setdefault(m.group("name"), (body, doc.relative_to(repo_dir).as_posix()))
    return out


def _named_in_source(repo_dir: Path, names: set[str]) -> set[str]:
    found: set[str] = set()
    for f in iter_repo_files(repo_dir, _SOURCE_EXTS, max_files=_MAX_SOURCES):
        try:
            text = read_text_any(f)
        except OSError:
            continue
        found |= {n for n in names if f'"{n}"' in text or f"'{n}'" in text}
        if found == names:
            break
    return found


def provision(repo_dir: Path, log_cb: Optional[Callable[[str], None]] = None) -> list[str]:
    """Kok dizinde olusturulan dosya adlari. Var olan dosyaya dokunulmaz."""
    samples = {n: v for n, v in _samples(repo_dir).items() if not (repo_dir / n).exists()}
    created = []
    for name in sorted(_named_in_source(repo_dir, set(samples)) if samples else ()):
        body, doc = samples[name]
        dest = repo_dir / name
        if not path_guard.is_inside(repo_dir, dest):
            continue
        try:
            dest.write_text(body + "\n", encoding="utf-8")
        except OSError:
            continue
        created.append(name)
        if log_cb:
            log_cb(f"[CONFIG] Fix #472: {name} depodaki belge örneğinden oluşturuldu ({doc})")
    return created
