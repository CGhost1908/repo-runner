"""Fix #368: compose uygulama servisinin `environment` anahtarlari, yerel (konteynersiz) uygulama surecine aktarilir.

`sidecars.compose_app_host_env` (Fix #355) yalniz yan servis konagi gecen baglanti anahtarlarini verir. Uygulama ayarlarini
dotenv degil `os.environ`'dan okuyorsa (healthysync: `API_TOKEN is required.`) compose'un `environment:` blogundaki oteki
anahtarlar da gerekir. Kural: deger repo icindeki `.env`/sablon dosyalarindan ya da `${X:-varsayilan}`'dan cozuluyorsa verilir;
cozulemeyen deger (`${X:?...}` ve tanimsiz X) verilmez, hicbir deger uydurulmaz. Uygulamanin kendi `.env` dosyalarinda
tanimli anahtarlar, acik (kullanici/surec/komut onegi) ortam ve ucuncu taraf kimlik bilgisi adlari (API anahtari, istemci
sirri, erisim/ozel anahtar) atlanir. Yalniz yerel yol cagirir; konteynerli ve compose'suz yollar degismez.
"""
import re
from pathlib import Path
from typing import Iterable, Optional

from backend.services import compose_full_env, local_secret, sidecars

_THIRD_PARTY = re.compile(r"API_?KEY|CLIENT_?SECRET|ACCESS_?KEY|PRIVATE_?KEY|AWS_|STRIPE|OPENAI|ANTHROPIC", re.I)
_URL_HOST = re.compile(r"([A-Za-z][\w+.-]*://(?:[^@/]*@)?)([^:/?#@]+)(.*)")


def _to_loopback(value: str, names: set[str]) -> str:
    """Yan servis adi konak olan degerde konak 127.0.0.1 olur (pod portu orada yayimlanir); digerleri aynen."""
    text = value.strip().strip("\"'")
    if text in names:
        return sidecars.LOOPBACK
    m = _URL_HOST.fullmatch(text)
    return f"{m.group(1)}{sidecars.LOOPBACK}{m.group(3)}" if m and m.group(2) in names else value


def compose_path(repo_dir: Path) -> Optional[Path]:
    return next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).exists()), None) or sidecars.dev_compose(repo_dir)


def _command_secrets(svc: dict) -> dict[str, str]:
    """Fix #602: ortami alinan servis, bir anahtari `environment`da degil baslatma komutunda uretiyor olabilir; ortam onsuz
    eksiktir (TruePPM/trueppm: `TRUEPPM_REQUIRE_JWT_SIGNING_KEY=1 but JWT_SIGNING_KEY is unset`)."""
    parts = [svc.get("entrypoint"), svc.get("command")]
    return local_secret.from_shell("\n".join(" ".join(map(str, p)) if isinstance(p, list) else str(p) for p in parts if p))


def app_environment(repo_dir: Path, services: list[dict], own_envs: Iterable[Path],
                    explicit: Optional[Iterable[str]] = None) -> dict[str, str]:
    """{ANAHTAR: deger}: derlenen compose servislerinin `environment` anahtarlari (ilk tanim kazanir), cozulebilenler."""
    path = compose_path(repo_dir)
    if path is None:
        return {}
    taken = set(explicit or ())
    for p in own_envs:
        taken.update(sidecars.read_dotenv(p))
    names = set(sidecars._host_names(services))
    variables = sidecars.compose_variables(repo_dir)
    out: dict[str, str] = {}
    for svc in compose_full_env._load(path).values():
        if not compose_full_env._is_app(svc, path.parent):
            continue
        for key, raw in compose_full_env._pairs(svc.get("environment")).items():
            if key in out or key in taken or not key.isidentifier() or _THIRD_PARTY.search(key) or raw is None:
                continue
            resolved = sidecars.resolve_vars(raw, variables)
            if resolved:  # bos / cozulemeyen deger verilmez
                out[key] = _to_loopback(resolved, names)
        for key, value in _command_secrets(svc).items():  # Fix #602
            if key not in taken:
                out.setdefault(key, value)
    return out
