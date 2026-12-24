"""Fix #425: secilen Maven modulunun zorunlu ortam degerlerini deponun kendi `<modul>.env` dosyasindan verir.

terrakube-io/terrakube: `api/.../application.properties` onlarca `${AD}` yer tutucusunu varsayilansiz okur; depo calisan
ornek degerleri `telemetry-compose/api.env` icinde, yaninda redis tanimlayan compose dosyasiyla yayimlar. Deger uydurulmaz:
yalniz depoda acik yazan ve modulun okudugu adlar kullanilir. Birden cok aday dosya varsa karar verilmez.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

COMPOSE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
MIN_COVERED = 3
_REQUIRED = re.compile(r"\$\{([A-Za-z_][\w.]*)\}")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$")
_SAFE_VALUE = re.compile(r"[\w@%+=:,./-]+")  # `sh -c "..."` ve kabuk ayristirmasina tirnaksiz girebilen degerler
_CONFIG_NAMES = ("application.properties", "application.yml", "application.yaml")


def _pairs(path: Path) -> dict[str, str]:
    out = {}
    for line in read_text_any(path).splitlines():
        m = _LINE.match(line)
        if m and not line.lstrip().startswith("#"):
            out[m.group(1)] = m.group(2).strip("'\"")
    return out


def _folders(repo_dir: Path) -> list[Path]:
    return [repo_dir] + sorted(d for d in repo_dir.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith("."))


def module_env(repo_dir: Path, module: str) -> tuple[tuple[str, ...], str]:
    """(`AD=deger` listesi, kaynak dosya); modulun varsayilansiz adlarindan en az MIN_COVERED'i karsilanmiyorsa ((), "")."""
    resources = repo_dir / module / "src" / "main" / "resources"
    required = {name for f in _CONFIG_NAMES if (resources / f).is_file() for name in _REQUIRED.findall(read_text_any(resources / f))}
    if len(required) < MIN_COVERED:
        return (), ""
    name = f"{module.rsplit('/', 1)[-1]}.env"
    files = [f for d in _folders(repo_dir) if (f := d / name).is_file() and not f.is_symlink()]
    if len(files) != 1:
        return (), ""
    pairs = _pairs(files[0])
    if len(required & pairs.keys()) < MIN_COVERED:
        return (), ""
    return tuple(f"{k}={v}" for k, v in pairs.items() if _SAFE_VALUE.fullmatch(v)), files[0].relative_to(repo_dir).as_posix()


def module_compose(repo_dir: Path) -> Optional[Path]:
    """`<modul>.env` dosyalarinin yanindaki tek compose dosyasi (`<modul>/pom.xml` kokte olmali); yoksa ya da coksa None."""
    if not (repo_dir / "pom.xml").is_file():
        return None
    found = [compose for d in _folders(repo_dir)[1:]
             if any((repo_dir / e.stem / "pom.xml").is_file() for e in d.glob("*.env") if e.stem)
             for name in COMPOSE_NAMES if (compose := d / name).is_file()]
    return found[0] if len(found) == 1 else None
