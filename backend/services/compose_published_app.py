"""Fix #651: kaynagi depoda olmayan URETILMIS bir dosyayi gomen Rust uygulamasi, compose'un kendi yayimli imajiyla calisir.

Kanit (mCaptcha/mCaptcha e7d2f80): 23 dk derleme sonunda `couldn't read `src/../docs/openapi/dist/openapi.yaml`` ve
`src/static_assets/../libcachebust_data.json` (`include_str!`). Ikisini de on yuz derlemesi (`make frontend`, yarn) ile ayri bir
Rust araci uretir; ikisi de .gitignore'da. Deponun kurulum yolu `docker-compose up -d`: `mcaptcha/mcaptcha:latest`.
Derlemenin basarisiz olacagi kaynaktan bellidir, bu yuzden karar algilamada verilir ve bosa derleme yapilmaz.

Yalniz su kosullarda: dosya kosulsuz (`cfg` yok) gomuluyor, yok ve build.rs onu uretmiyor; kokteki compose'ta imaj adi bu
projenin adi olan TAM BIR port yayimlayan servis var. Ana makineye erisen servis (docker.sock, privileged, ana makine agi,
klasor baglama) secilmez. Kullaniciya kaynagin degil yayimli imajin calistigi not olarak yazilir.
"""
import re
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services import sidecars
from backend.services.compose_app import _HOST_KEYS, _SAFE_VALUE, _SAFE_WORD, _command, _container_port
from backend.services.compose_full_env import _env_file_paths, _load, _pairs

_INCLUDE = re.compile(r"\binclude_(?:str|bytes)!\s*\(\s*\"([^\"\n]+)\"\s*,?\s*\)")
_COMMENT = re.compile(r"\s+#.*$")
_URL_PORT = re.compile(r"^(\w+)://(?:[^@/\s]*@)?([\w.-]+)(?::(\d+))?")
_SCHEME_PORT = {"redis": 6379, "rediss": 6379, "postgres": 5432, "postgresql": 5432, "mysql": 3306, "mongodb": 27017,
                "amqp": 5672, "nats": 4222}
MAX_FILES, MAX_BYTES = 400, 300_000


class PublishedApp(NamedTuple):
    service: str
    image: str
    missing: str
    run: str


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:MAX_BYTES] if path.is_file() else ""
    except OSError:
        return ""


def missing_generated_file(repo_dir: Path) -> Optional[str]:
    """Kok paketin `src/` kodunun kosulsuz gomdugu ama ne depoda ne build.rs'de olan ilk dosya."""
    build_rs, root = _read(repo_dir / "build.rs"), repo_dir.resolve()
    for source in sorted((repo_dir / "src").rglob("*.rs"))[:MAX_FILES]:
        text = _read(source)
        for m in _INCLUDE.finditer(text):
            before = text[:m.start()].splitlines()
            if any("cfg(" in line for line in before[-4:]) or before and before[-1].lstrip().startswith("//"):
                continue
            target = (source.parent / m.group(1)).resolve()
            if target.is_relative_to(root) and not target.exists() and target.name not in build_rs:
                return target.relative_to(root).as_posix()
    return None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _image_name(image: str) -> str:
    return _slug(re.split(r"[:@]", image.rsplit("/", 1)[-1])[0])


def _reaches_host(svc: dict) -> bool:
    volumes = [v.get("source") if isinstance(v, dict) else str(v).split(":")[0] for v in svc.get("volumes") or []
               if isinstance(v, dict) or ":" in str(v)]
    return (any(svc.get(k) for k in _HOST_KEYS) or svc.get("network_mode") is not None
            or any(re.match(r"[./~$\\]|[A-Za-z]:", str(v or "")) for v in volumes))


def _env(svc: dict, base: Path, root: Path, variables: dict[str, str]) -> dict[str, str]:
    env: dict[str, str] = {}
    for path in _env_file_paths(svc, base, root):
        env.update({k: _COMMENT.sub("", v) for k, v in sidecars.read_dotenv(path).items()})
    for key, value in _pairs(svc.get("environment")).items():
        if value is not None and (resolved := sidecars.resolve_vars(value, variables)) is not None:
            env[key] = resolved
    return {k: v for k, v in env.items() if re.fullmatch(r"\w+", k) and _SAFE_VALUE.fullmatch(v)}


def _find(repo_dir: Path, names: set[str]) -> Optional[tuple[str, dict, dict[str, str]]]:
    path = next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).is_file()), None)
    if path is None:
        return None
    apps = {str(n): s for n, s in _load(path).items()
            if isinstance(s, dict) and isinstance(s.get("image"), str) and not s.get("build") and not s.get("profiles")
            and _SAFE_WORD.fullmatch(s["image"]) and _image_name(s["image"]) in names and _container_port(s)}
    if len(apps) != 1:
        return None
    name, svc = next(iter(apps.items()))
    if _reaches_host(svc):
        return None
    return name, svc, _env(svc, path.parent, repo_dir.resolve(), sidecars.compose_variables(repo_dir))


def _project_names(repo_dir: Path) -> set[str]:
    from backend.services.polyglot import _toml
    package = str((_toml(repo_dir / "Cargo.toml").get("package") or {}).get("name") or "")
    return {_slug(n) for n in (package, repo_dir.name) if _slug(n)}


def plan(repo_dir: Path, port: int) -> Optional[PublishedApp]:
    missing = missing_generated_file(repo_dir)
    found = _find(repo_dir, _project_names(repo_dir)) if missing else None
    if not found:
        return None
    name, svc, env = found
    command = _command(svc)
    if command is None:
        return None
    tag = "rr_" + _slug(repo_dir.name)[:30]
    values = "".join(f"-e {k}={v} " for k, v in env.items())
    run = f"docker run --rm --name {tag}_{port} -p {port}:{_container_port(svc)} {values}{svc['image']} {command}".rstrip()
    return PublishedApp(name, svc["image"], missing, run)


def _wanted_port(host: str, env: dict[str, str]) -> Optional[int]:
    for value in env.values():
        if (m := _URL_PORT.match(value)) and m.group(2) == host:
            return int(m.group(3)) if m.group(3) else _SCHEME_PORT.get(m.group(1).lower())
    return None


def companions(cmd: list[str], repo_dir: Path, existing: list[dict]) -> list[dict]:
    """Yayimli imajla calisan uygulamanin `depends_on` ile istedigi, altyapi imaji adi tasimayan servisler (mcaptcha/cache = Redis)."""
    if cmd[:2] != ["docker", "run"] or (found := _find(repo_dir, _project_names(repo_dir))) is None or found[1]["image"] not in cmd:
        return []
    _, app, env = found
    path = next(repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).is_file())
    services, known, out = _load(path), {s["name"] for s in existing}, []
    for name in map(str, app.get("depends_on") or []):
        svc = services.get(name)
        if name in known or not isinstance(svc, dict) or svc.get("build") or not _SAFE_WORD.fullmatch(str(svc.get("image") or "")):
            continue
        port = _wanted_port(name, env)
        if port is None or _reaches_host(svc) or _command(svc) is None:
            continue
        own = _env(svc, path.parent, repo_dir.resolve(), sidecars.compose_variables(repo_dir))
        out.append({"name": name, "image": svc["image"], "env": [f"{k}={v}" for k, v in own.items()], "auth_defaults": [],
                    "command": (_command(svc) or "").split(), "ports": [port], "port_pairs": [(port, port)]})
    return out


def prefer_image(repo_dir: Path, port: int, info):
    """Algilama sonu: derlenemeyecegi kaynaktan belli Rust uygulamasi yerine yayimli imaj; aksi halde `info` aynen."""
    import shutil
    from backend.services.no_command_rules import with_python_command
    if info.framework not in ("rust", "rust_docker") or len(info.services or []) > 1 or not shutil.which("docker"):
        return info
    found = plan(repo_dir, port)
    if found is None:
        return info
    from dataclasses import replace
    note = (f"Fix #651: kaynak, depoda olmayan üretilmiş `{found.missing}` dosyasını istiyor; compose'un `{found.service}` "
            f"servisindeki yayımlı {found.image} imajı çalıştırılıyor (bu klasördeki kod değil)")
    return with_python_command(replace(info, install_command=None, services=[]), port, found.run, None, note, "dockerfile")
