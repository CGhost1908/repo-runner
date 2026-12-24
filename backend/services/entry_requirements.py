"""Fix #620: calistirilan giris betiginin adini andigi baska gereksinim dosyasi kurulur.

Kanit (mason369/AI-RVC d8c67a7.log:9, :676): `pip install -r requirements.txt` kuruldu, `app.py` ise
`[ERROR] audio-separator ...: No module named 'onnxruntime'` deyip cikti. requirements.txt `audio-separator==0.47.0` (eksiz)
yaziyor; app.py:21 `# requirements_hf.txt ... audio-separator[cpu]` diyor ve o dosya eki tasiyor.

Kurallar (biri tutmazsa komut degismez):
  * Betik, KENDI klasorunde var olan tek bir `requirements*.txt` adini anar; standart dosyayi ya da birden cogunu
    aniyorsa secim belirsizdir. Gelistirme/test/belge dosyalari sayilmaz.
  * Anilan dosya, kurulacak dosyanin BUTUN paketlerini tasir: yalniz ek paket listesi olan dosya asil dosyanin yerine gecmez.
"""
import re
from dataclasses import replace
from pathlib import Path

from backend.services import path_guard
from backend.services.stack_info import StackInfo, _PURPOSE_QUALIFIERS, _requirement_names, read_text_any

_NAME = re.compile(r"(?<![\w./\\-])(?:\./)?(requirements[\w.-]*\.txt)(?![\w.-])", re.IGNORECASE)
_INSTALL = re.compile(r"(?<=-r )(\S+)")
MAX_BYTES = 200_000


def _is_purpose(name: str) -> bool:
    return bool(set(re.split(r"[-_.]+", name.lower())) & _PURPOSE_QUALIFIERS)


def _names(path: Path) -> set[str]:
    """Dosyadaki paket adlari; cozulemeyen satir (URL, yol) ya da okunamayan dosya -> bos kume."""
    try:
        return set(_requirement_names(read_text_any(path)) or ())
    except OSError:
        return set()


def mentioned(repo_dir: Path, entry: str) -> str:
    """Betigin andigi, yaninda duran tek gereksinim dosyasi (repo kokune gore yol); yoksa ''."""
    script = repo_dir / entry
    if not path_guard.is_inside(repo_dir, script) or not script.is_file():
        return ""
    try:
        text = read_text_any(script)[:MAX_BYTES]
    except OSError:
        return ""
    found = {n for n in _NAME.findall(text) if (script.parent / n).is_file() and not _is_purpose(n)}
    if len(found) != 1:
        return ""
    path = script.parent / found.pop()
    return path.relative_to(repo_dir).as_posix() if path_guard.is_inside(repo_dir, path) else ""


def apply(repo_dir: Path, info: StackInfo) -> StackInfo:
    """Kurulum komutundaki `-r <dosya>`, giris betiginin andigi dosyayla degisir; kosul tutmazsa `info` aynen doner."""
    used = _INSTALL.findall(info.install_command or "")
    if len(used) != 1 or not info.entrypoint or not info.entrypoint.endswith(".py"):
        return info
    chosen = mentioned(repo_dir, info.entrypoint)
    current = _names(repo_dir / used[0])
    if not chosen or chosen == used[0] or not current or not current <= _names(repo_dir / chosen):
        return info
    note = f"Fix #620: {info.entrypoint} {chosen} dosyasını anıyor; {used[0]} yerine o kuruluyor"
    notes = info.detected_files if note in info.detected_files else [*info.detected_files, note]
    return replace(info, install_command=_INSTALL.sub(lambda _m: chosen, info.install_command), detected_files=notes)
