"""Fix #590: Docker disinda calisan uygulama yalniz bu bilgisayardan erisilir; `0.0.0.0` -> `127.0.0.1`.

Kanit: sting11k/erasedub ("listening on 0.0.0.0: other computers can reach the web UI and it has no login") ve
jolovicdev/shandu ("GUI on 0.0.0.0 without --auth is open to the network"). Algilayicilar komuta `--host 0.0.0.0` yaziyor;
konteynerde bu sart (yayimlanan port zaten 127.0.0.1'de, Fix #233), yerelde ise giris ekrani olmayan uygulamayi aga acar.
Saglik denetimi 127.0.0.1'i kullandigi icin sonuc degismez. Ag erisimi bilerek isteniyorsa REPO_RUNNER_ALLOW_LAN=1.
"""
import os
import re
from pathlib import Path

ALLOW_ENV = "REPO_RUNNER_ALLOW_LAN"
LOOPBACK = "127.0.0.1"
_ANY = re.compile(r"(?<![\d.])0\.0\.0\.0(?![\d.])")
_CONTAINER_TOOLS = {"docker", "docker-compose", "podman"}


def _allowed() -> bool:
    return os.environ.get(ALLOW_ENV, "").strip().lower() in ("1", "true", "yes")


def _runs_container(cmd: list[str]) -> bool:
    """Dogrudan ya da zincir adimi olarak konteyner baslatan komut: adres konteynerin icine aittir."""
    return any(Path(str(a)).stem.lower() in _CONTAINER_TOOLS for a in cmd[:1]) or any(
        re.search(r"\b(?:docker|podman)\b[\s\",]+(?:run|compose)\b", str(a)) for a in cmd)


def bind_locally(cmd: list[str], env: dict[str, str], assigned: set[str]) -> tuple[list[str], dict[str, str], bool]:
    """(komut, ortam, degisti mi). `assigned`: komutun basindaki KEY=VALUE atamalariyla gelen adlar; kullanicinin
    ya da deponun `.env` degerlerine dokunulmaz."""
    if _allowed() or not cmd or _runs_container(cmd):
        return cmd, env, False
    new_cmd = [_ANY.sub(LOOPBACK, a) for a in cmd]
    new_env = {k: _ANY.sub(LOOPBACK, v) if k in assigned else v for k, v in env.items()}
    changed = new_cmd != cmd or new_env != env
    # Streamlit adres verilmezse butun aglari dinler (gunlukte "External URL"); komuttaki --server.address onceliklidir
    return new_cmd, {"STREAMLIT_SERVER_ADDRESS": LOOPBACK, **new_env}, changed
