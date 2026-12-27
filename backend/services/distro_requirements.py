"""Fix #661: kapsayicidaki `pip install -r` dagitim makinesinden alinmis `pip freeze` listesiyle cokmesin.

Kanit (exa-studio/ApiVault 9ba21b4.log:2087): resmi Python imajinda `pip install -r requirements.txt` ->
`InvalidVersion: Invalid version: '0.23ubuntu1'`; satir `distro-info===0.23ubuntu1`. Boyle bir surum PyPI'de olamaz (PEP 440).
Yerel yol ayni dosyada dagitim paketlerini atliyor (#299) ve kurulamayanlari tek tek geciyordu (:508, :588, :1013); kapsayici yolu ham
dosyayi tek hamlede kuruyordu.
Kural: dosyada dagitima bagli paket ya da dagitim ekli surum varsa komut, kalan satirlari sabitleriyle kurar; bu tek hamle dusrse
satirlar tek tek kurulur (once sabit, sonra surumsuz), kurulamayan satir uyariyla gecilir. Depodaki dosya degismez: satirlar komutun
icine yazilir ve yalniz duz `ad==surum` bicimi kabul edilir. Baska bicim (secenek, URL, `;` kosulu) varsa komut oldugu gibi kalir.
"""
import re
from pathlib import Path
from typing import Optional

MAX_LINES = 400
# `0.23ubuntu1`, `2.0.1+ubuntu0.20.4.1`, `1.2+dfsg`, `1.0-0ubuntu3`, `3.1+deb12u1`, `2.4~bpo11`
_DISTRO_VERSION = re.compile(r"ubuntu\d|[+.~-]dfsg|[+~-]deb\d+u?|~bpo\d+|[+.~-]debian\d*", re.IGNORECASE)
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_SPEC = r"(?:===|==|~=|!=|>=|<=|>|<)\s*[A-Za-z0-9.*+!_~-]+"
_LINE = re.compile(rf"({_NAME})(\[[A-Za-z0-9._, -]+\])?\s*({_SPEC}(?:\s*,\s*{_SPEC})*)?")
_COMMAND = re.compile(rf"(pip3?|python3? -m pip) install -r ([\w./-]+)((?: {_NAME})*)")


def has_distro_version(line: str) -> bool:
    """`distro-info===0.23ubuntu1` gibi, surumu bir dagitimin paket eki tasiyan satir."""
    m = _LINE.fullmatch(line.strip())
    return bool(m and m.group(3) and _DISTRO_VERSION.search(m.group(3)))


def _kept(text: str) -> Optional[tuple[list[str], list[str]]]:
    """(kurulacak satirlar, atlanan adlar); duz olmayan bir satir varsa None."""
    from backend.services.env_manager import is_os_bound_requirement
    kept, dropped = [], []
    for raw in text.splitlines():
        line = re.sub(r"(?:^|\s)#.*$", "", raw).strip()
        if not line:
            continue
        m = _LINE.fullmatch(line)
        if m is None:
            return None
        if is_os_bound_requirement(m.group(1)) or has_distro_version(line):
            dropped.append(m.group(1))
        else:
            kept.append(re.sub(r"\s+", "", line))
    return kept, dropped


def container_install(install: Optional[str], folder: Path) -> Optional[str]:
    """Kapsayici icin kurulum komutu; dagitim satiri yoksa ya da dosya duz degilse `install` aynen doner."""
    from backend.services.stack_info import read_text_any
    m = _COMMAND.fullmatch(install or "")
    if m is None:
        return install
    path = (folder / m.group(2)).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        return install
    parsed = _kept(read_text_any(path))
    if parsed is None or not parsed[1] or not parsed[0] or len(parsed[0]) > MAX_LINES:
        return install
    pip, wanted = f"{m.group(1)} install --prefer-binary", " ".join(f"'{w}'" for w in [*parsed[0], *m.group(3).split()])
    note = f"echo 'UYARI: dagitima bagli paketler atlandi (Fix #661): {' '.join(parsed[1])}'"
    each = (f"for r in {wanted}; do {pip} $r || {pip} ${{r%%[=<>!~]*}} || echo UYARI kurulamayan paket atlandi: $r; done")
    return f"{note} && ({pip} {wanted} || ({each}))"
