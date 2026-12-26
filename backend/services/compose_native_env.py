"""Fix #368: compose uygulama servisinin `environment` anahtarlari, yerel (konteynersiz) uygulama surecine aktarilir.

`sidecars.compose_app_host_env` (Fix #355) yalniz yan servis konagi gecen baglanti anahtarlarini verir. Uygulama ayarlarini
dotenv degil `os.environ`'dan okuyorsa (healthysync: `API_TOKEN is required.`) compose'un `environment:` blogundaki oteki
anahtarlar da gerekir. Kural: deger repo icindeki `.env`/sablon dosyalarindan ya da `${X:-varsayilan}`'dan cozuluyorsa verilir;
cozulemeyen deger (`${X:?...}` ve tanimsiz X) verilmez, hicbir deger uydurulmaz. Uygulamanin kendi `.env` dosyalarinda
tanimli anahtarlar, acik (kullanici/surec/komut onegi) ortam ve ucuncu taraf kimlik bilgisi adlari (API anahtari, istemci
sirri, erisim/ozel anahtar) atlanir.
Fix #853 (openwaka/openwaka b3a5fce): `DOCKER_HOST: unix:///run/waka-sandbox/docker.sock` compose'un baslatmadigimiz ayri Docker
servisinin soketidir; yerel uygulama kurulu Docker'i bulamadi (`Cannot connect to the Docker daemon`). Docker adresi ve servisin
adli birimlerindeki yollar (`secrets:/run/waka-secrets`) yalniz kapsayicida vardir, yerel surece verilmez. Yalniz yerel yol cagirir; konteynerli ve compose'suz yollar degismez.
"""
import re
from pathlib import Path
from typing import Iterable, Optional

from backend.services import compose_full_env, local_secret, sidecars

_THIRD_PARTY = re.compile(r"API_?KEY|CLIENT_?SECRET|ACCESS_?KEY|PRIVATE_?KEY|AWS_|STRIPE|OPENAI|ANTHROPIC", re.I)


_DOCKER_ADDRESS = {"DOCKER_HOST", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY", "DOCKER_CONTEXT"}
_NAMED_VOLUME = re.compile(r"[A-Za-z0-9][\w.-]+:(/[^:]+)(?::[\w,]+)?")


def _volume_folders(svc: dict) -> tuple[str, ...]:
    """Servisin adli birimlerinin kapsayici ici klasorleri (`secrets:/run/x`); ana makinede karsiligi yoktur."""
    found = []
    for item in svc.get("volumes") or []:
        if isinstance(item, dict):
            found.append(str(item.get("target") or "") if item.get("type") == "volume" else "")
        elif match := _NAMED_VOLUME.fullmatch(str(item)):
            found.append(match.group(1))
    return tuple(f.rstrip("/") for f in found if f.rstrip("/"))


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
        inside = _volume_folders(svc)
        for key, raw in compose_full_env._pairs(svc.get("environment")).items():
            if key in out or key in taken or key in _DOCKER_ADDRESS or not key.isidentifier() or _THIRD_PARTY.search(key) or raw is None:
                continue
            resolved = sidecars.resolve_vars(raw, variables)
            if resolved and any(resolved == f or resolved.startswith(f"{f}/") for f in inside):  # Fix #853
                continue
            if resolved:  # bos / cozulemeyen deger verilmez
                out[key] = sidecars.loopback_value(key, resolved, names) or resolved
        for key, value in _command_secrets(svc).items():  # Fix #602
            if key not in taken:
                out.setdefault(key, value)
    return out
