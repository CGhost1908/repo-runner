"""Deponun kendi Dockerfile'indan okunan iki salt-okunur bilgi: apt paketleri ve Python surumu (Fix #460).

Dockerfile calistirilmaz; yalniz yazarin Linux ortami icin bildirdigi paket adlari ve `FROM python:3.X` etiketi okunur.
Kabuk degiskeni, secenek ve gecersiz ad iceren sozcukler atilir; adlar Debian paket adi kalibina uymak zorundadir.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_DEB_NAME = re.compile(r"[a-z0-9][a-z0-9+.\-]{1,63}")
_APT_INSTALL = re.compile(r"\bapt(?:-get)?\s+(?:-\S+\s+)*install\b([^&;|]*)")
_PY_TAG = re.compile(r"(?:^|/)python:3\.(\d{1,2})(?=[.\-@\s]|$)")
_ARG_PY = re.compile(r"^\s*ARG\s+(\w+)=[\"']?(\S+?)[\"']?\s*$", re.I)
_FROM = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", re.I)
MAX_PACKAGES = 40


def _logical_lines(text: str) -> list[str]:
    """Satir sonu `\\` ile birlesen satirlar; aradaki tam yorum satirlari Docker'daki gibi atilir."""
    out, buf = [], ""
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        out.append(buf + line)
        buf = ""
    return out + ([buf] if buf else [])


def _read(repo_dir: Path, wd: str) -> str:
    for base in dict.fromkeys([repo_dir / wd if wd else repo_dir, repo_dir]):
        f = base / "Dockerfile"
        try:
            if f.is_file():
                return f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
    return ""


def apt_packages(repo_dir: Path, wd: str = "") -> list[str]:
    """Calisma dizinindeki (yoksa kokteki) Dockerfile'in `apt-get install` adimlarindaki paket adlari; yoksa bos."""
    names: list[str] = []
    for line in _logical_lines(_read(repo_dir, wd)):
        for m in _APT_INSTALL.finditer(line):
            for tok in m.group(1).split():
                name = tok.split("=", 1)[0]
                if not tok.startswith("-") and _DEB_NAME.fullmatch(name):
                    names.append(name)
    return list(dict.fromkeys(names))[:MAX_PACKAGES]


def python_version(repo_dir: Path, wd: str = "") -> Optional[str]:
    """Son `FROM python:3.X` asamasinin surumu ("3.11"); `ARG X=python:3.10-...` + `FROM ${X}` de cozulur."""
    args: dict[str, str] = {}
    found = None
    for line in _logical_lines(_read(repo_dir, wd)):
        if m := _ARG_PY.match(line):
            args[m.group(1)] = m.group(2)
        if m := _FROM.match(line):
            image = re.sub(r"\$\{?(\w+)\}?", lambda v: args.get(v.group(1), v.group(0)), m.group(1))
            if v := _PY_TAG.search(image):
                found = f"3.{v.group(1)}"
    return found
