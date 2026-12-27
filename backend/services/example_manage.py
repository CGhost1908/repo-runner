"""Fix #875: kök `manage.py` olmayan pakette, `example/` projesinin README'sinde belgelenen sunucu komutu.

Neden: #823 (25c4f0c) kütüphane etiketini kaldırdı ama komut kuralını "ayrı iş" bıraktı; django-bolt (kayıt 1890,
aea9372) generic_python/unknown, komut yok (10,6 sn). Örnek projenin README'si komutu verir
(`python manage.py runbolt --host 127.0.0.1 --port 8001 --processes 1`); bizim planımız hiçbir komut üretmiyordu.

Kapsam: yalnız `runnable_example_project` (örnek dizin + README'sinde `manage.py run*/serve*`) bulunan ve kökte/ortak alt
dizinlerde `manage.py` OLMAYAN depo. Komut README satırından alınır; yalnız `runserver` ya da port bayrağı taşıyan
sunucu komutu kabul edilir (runworker/runscript gibi tek seferlik ya da işçi komutları kabul edilmez); port bayrağı
bizim portumuzla değiştirilir. Kabuk işleçli satır (`;|&><`) reddedilir. Sinyal yoksa `None` (davranış aynı).
"""
import re
import shlex
from pathlib import Path
from typing import Optional

from backend.services.readme_args import _DANGEROUS, _candidate_lines, _has_port_flag, _remap_port
from backend.services.stack_info import read_text_any, runnable_example_project

NOTE = "Fix #875: örnek projenin README'sinde belgelenen sunucu komutu kullanıldı ({})"
_LINE = re.compile(r"^(?:\$\s*)?(?:python3?|py)\s+(?:\./)?manage\.py\s+((?:run|serve)\w*)\b(.*)$", re.IGNORECASE)
_SERVE_NAME = re.compile(r"^(?:runserver\w*|serve\w*|run(?!worker|script|job|cron|task|test|celery)\w+)$", re.IGNORECASE)


def _readmes(example_dir: Path):
    for readme in sorted(example_dir.glob("README*")):
        if readme.is_file():
            yield readme


def example_serve_command(repo_dir: Path, port: int) -> Optional[tuple]:
    """(`python <örnek>/manage.py <komut> ...`, örnek_dizin) ya da None."""
    rel = runnable_example_project(repo_dir)
    if not rel:
        return None
    for readme in _readmes(repo_dir / rel):
        for line in _candidate_lines(read_text_any(readme)):
            m = _LINE.match(line.strip())
            if not m or _DANGEROUS.search(m.group(2)) or not _SERVE_NAME.match(m.group(1)):
                continue
            name, rest = m.group(1), m.group(2).strip()
            try:
                tokens = shlex.split(rest)
            except ValueError:
                continue
            if _has_port_flag(rest):
                tokens = _remap_port(tokens, port)
            elif name.lower() == "runserver":  # Django: adres konumsal (`8001`, `0.0.0.0:8001`); yalnız yerel adres verilir
                tokens = [t for t in tokens if t.startswith("-")] + [f"127.0.0.1:{port}"]
            else:
                continue  # port bayrağı yok: bizim portumuzu veremeyiz, uydurma yapılmaz
            return f"python {rel}/manage.py {name} {shlex.join(tokens)}".strip(), rel
    return None
