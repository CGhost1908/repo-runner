"""Fix #494: Rails olmayan Ruby uygulamasinin kendi SQLite kurulum betigi sunucudan once bir kez calisir.

Imza (Gaeuly/shorty-api, gunluk 982ce24): `SQLite3::CantOpenException: unable to open database file`; README, start.sh ve
entrypoint.sh `ruby db_setup.rb` diyor, `db/` klasoru ve tablo orada olusuyor.
Kural: betik depo kokunde; adi veritabani kurulumu; deponun belge/kabuk/derleme dosyasi onu `ruby <betik>` ile calistiriyor;
icerigi SQLite kullaniyor, tablo olusturuyor ve veri silmiyor (drop/delete/truncate yok). Tam olarak bir aday olmali.
"""
import re
from pathlib import Path
from typing import Optional

_RUN = re.compile(r"\bruby\s+(?:\./)?([A-Za-z_]\w*\.rb)\b")
_NAME = re.compile(r"^(?=.*(?:db|database|schema))(?=.*(?:setup|init|create|migrat|schema)).*\.rb$", re.I)
_CREATES = re.compile(r"create_table|CREATE\s+TABLE", re.I)
_DESTROYS = re.compile(r"create_table!|drop_table|\bDROP\s|\bDELETE\s|\.delete\b|truncate|rm_rf|rm_f\b|File\.delete|unlink", re.I)
_DOCS = ("README.md", "readme.md", "Readme.md", "Makefile", "Rakefile", "Procfile", "Dockerfile", "docker-compose.yml",
         "docker-compose.yaml", "compose.yml", "compose.yaml")
MAX_BYTES = 300_000


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore") if path.is_file() and path.stat().st_size <= MAX_BYTES else ""
    except OSError:
        return ""


def setup_script(repo_dir: Path) -> Optional[str]:
    docs = [repo_dir / n for n in _DOCS] + sorted(repo_dir.glob("*.sh"))
    names = {n for d in docs for n in _RUN.findall(_text(d)) if _NAME.match(n)}
    good = [n for n in names if (body := _text(repo_dir / n)) and "sqlite" in body.lower()
            and _CREATES.search(body) and not _DESTROYS.search(body)]
    return good[0] if len(good) == 1 else None


def with_setup(repo_dir: Path, run: str) -> str:
    script = setup_script(repo_dir)
    return f"bundle exec ruby {script} && {run}" if script else run
