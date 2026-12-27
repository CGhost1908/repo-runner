"""Fix #129: yapilandirma sablonlarindan (configs/docker.yaml.sample) eksik yapilandirma dosyasi uretilir.

README'lerin cogu "ornek yapilandirmayi kopyalayin" der; .env icin bu zaten yapiliyordu (.env.example -> .env).
shunwatai/fiber-rest-boilerplate: uygulama configs/docker.yaml arar, depoda yalniz docker.yaml.sample var.
Yalniz hedef yoksa, sablon gercek bir dosyaysa (symlink degil), repo icindeyse ve kucukse kopyalanir.
"""
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard

CONFIG_DIRS = ("", "config", "configs", "conf", "settings")
_EXTS = r"(?:ya?ml|json|toml|ini|conf|cfg|properties)"
# docker.yaml.sample / config.yaml.example / app.yml.dist  ->  docker.yaml / config.yaml / app.yml
_SUFFIX = re.compile(rf"^(?P<stem>.+\.{_EXTS})\.(?:sample|example|dist|template|tmpl)$", re.IGNORECASE)
# config.example.yaml / config.sample.json  ->  config.yaml / config.json
_INFIX = re.compile(rf"^(?P<base>.+)\.(?:sample|example|dist|template)\.(?P<ext>{_EXTS})$", re.IGNORECASE)
MAX_TEMPLATE_BYTES = 256 * 1024


def _target_name(name: str) -> Optional[str]:
    m = _SUFFIX.match(name)
    if m:
        return m.group("stem")
    m = _INFIX.match(name)
    if m:
        base = m.group("base")
        # Fix #945: database.yml.sample.yaml (thape-cn/web) -> database.yml; uzanti sablon ekinden once zaten yazili
        return base if re.search(rf"\.{_EXTS}$", base, re.IGNORECASE) else f"{base}.{m.group('ext')}"
    return None


def provision_config_templates(repo_dir: Path, log_cb: Optional[Callable[[str], None]] = None) -> list[str]:
    """Kopyalanan dosyalarin repo'ya gore yollarini dondurur."""
    created: list[str] = []
    for sub in CONFIG_DIRS:
        d = repo_dir / sub if sub else repo_dir
        if not d.is_dir() or d.is_symlink() or not path_guard.is_inside(repo_dir, d):
            continue
        for tpl in sorted(d.iterdir()):
            target = _target_name(tpl.name)
            if not target or tpl.is_symlink() or not tpl.is_file():
                continue
            dest = d / target
            if dest.exists() or not path_guard.is_inside(repo_dir, dest):
                continue
            try:
                if tpl.stat().st_size > MAX_TEMPLATE_BYTES:
                    continue
                dest.write_bytes(tpl.read_bytes())
            except OSError:
                continue
            rel = dest.relative_to(repo_dir).as_posix()
            created.append(rel)
            if log_cb:
                log_cb(f"[CONFIG] Fix #129: {rel} örnek dosyadan oluşturuldu ({tpl.name})")
    return created
