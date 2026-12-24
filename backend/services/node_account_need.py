"""Fix #410/#412: bir workspace uygulamasinin acilmak icin dis hesap istedigine dair isaretler (yalniz SIRALAMA icin).

#410 golevelup/nestjs (e6357c8.log): `@google-cloud/pubsub` ornegi `Unable to detect a Project Id` ile dustu; yanindaki
rabbitmq ornegine compose'daki `rabbit` yetiyor.
#412 Crossmint/crossmint-sdk: `apps/auth/nextjs-ssr/.env.example` `SERVER_CROSSMINT_API_KEY=` satirini BOS birakiyor;
ayni duzeydeki `apps/payments/nextjs` hicbir anahtar sablonu tasimiyor. Secim alfabetikti.
Aday elenmez, esitlikte sona kalir. Uretilebilen yerel gizli degerler (`..._SECRET=`) hesap sayilmaz.
"""
import re
from pathlib import Path

from backend.services.stack_info import read_text_any

_TEMPLATES = (".env.example", ".env.template", ".env.sample")
_EMPTY_API_KEY = re.compile(r"^[ \t]*(?:export[ \t]+)?\w*API_KEY[ \t]*=[ \t]*(?:\"\"|'')?[ \t]*\r?$", re.MULTILINE)


def needs_external_account(pkg_dir: Path, deps: dict) -> bool:
    if any(d.startswith("@google-cloud/") for d in deps):
        return True
    for name in _TEMPLATES:
        path = pkg_dir / name
        if path.is_file() and _EMPTY_API_KEY.search(read_text_any(path)):
            return True
    return False
