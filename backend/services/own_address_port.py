"""Fix #901: uygulama kendi mutlak adresini kodda SABIT bir yerel porta kuruyorsa ana makine portu o port olur.

Belirti: lylo/pagecord koku 302 ile `http://localhost:3000/` adresine gidiyor, kosu baska portta aciliyor
(`config/environments/development.rb`: `default_url_options = { host: "localhost", port: "3000" }`). #890/#900 env yolu
yalniz `.env` degerlerini cevirir; deger koddaysa islemez.

Sinyal (yalniz dosyadan okunur): `config/environments/development.rb` icinde uygulamanin KENDI baglantilarini kuran ayar
(`routes.default_url_options = {...}`, `config.action_controller.default_url_options = {...}` ya da bunlara baglanan yerel
`default_url_options = {...}` degiskeni); `host` literal localhost/127.0.0.1, `port` literal sayi (tirnakli olabilir).
`config.action_mailer.default_url_options` TEK BASINA sinyal degildir: Rails 7.1+ uretecinin varsayilan satiridir, her
Rails deposunda vardir. `ENV[...]`, `Integer(ENV...)` ya da baska ifade sinyal sayilmaz; birden cok ayar farkli/degisken port
veriyorsa sinyal yoktur.
Davranis: P bos (ve korunan degil, baska calisan kosunun portu degil) ise ana makine portu P; aksi halde mevcut port ve
tek log satiri. Port zaten yalniz 127.0.0.1'e yayimlanir (komut dedektorden `port` ile uretilir; bu modul komut yazmaz).
"""
import re
from pathlib import Path
from typing import Callable, Iterable, Optional

CONFIG = Path("config") / "environments" / "development.rb"
_ASSIGN = re.compile(r"([\w.]*default_url_options)\s*=\s*\{(.*?)\}", re.DOTALL)
_OWN_LHS = re.compile(r"(?:^|\.)(?:routes|action_controller)\.default_url_options$")
_LINKED_VAR = re.compile(r"\b(?:routes|action_controller)\.default_url_options\s*=\s*default_url_options\b")
_HOST = re.compile(r"""(?::host\s*=>|\bhost:)\s*["'](?:localhost|127\.0\.0\.1)["']""")
_PORT = re.compile(r"""(?::port\s*=>|\bport:)\s*(.+?)\s*(?:,|$)""", re.DOTALL)
_LITERAL = re.compile(r"""["']?(\d{2,5})["']?""")


def fixed_port(repo_dir: Path) -> Optional[int]:
    """Uygulamanin kendi adresine yazdigi tek sabit yerel port; sinyal yoksa ya da belirsizse None."""
    try:
        text = (repo_dir / CONFIG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    ports: set[int] = set()
    for lhs, body in _ASSIGN.findall(text):
        if not (_OWN_LHS.search(lhs) or (lhs == "default_url_options" and _LINKED_VAR.search(text))):
            continue  # action_mailer ya da baglanmamis yerel degisken
        if not _HOST.search(body):
            continue
        m = _PORT.search(body)
        lit = _LITERAL.fullmatch(m.group(1)) if m else None
        if not lit:
            return None  # port degisken ya da yok: belirsiz
        ports.add(int(lit.group(1)))
    return ports.pop() if len(ports) == 1 else None


def choose(repo_dir: Path, port: int, in_use: Callable[[int], bool], busy: Iterable[int] = (),
           log: Optional[Callable[[str], None]] = None) -> int:
    """Ana makine portu: sinyal varsa ve P bossa P, degilse `port` (degismeden)."""
    fixed = fixed_port(repo_dir)
    if not fixed or fixed == port:
        return port
    from backend.services import port_guard
    if not port_guard.is_freeable_port(fixed)[0] or fixed in set(busy) or in_use(fixed):
        if log:
            log(f"[PORT] uygulama kendi adresini :{fixed}'ye sabitliyor; {fixed} dolu, varsayılan port")
        return port
    if log:
        log(f"[PORT] uygulama kendi adresini :{fixed}'ye sabitliyor; ana makine portu :{fixed} (yalnız 127.0.0.1)")
    return fixed
