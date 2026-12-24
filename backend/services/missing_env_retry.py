"""Fix #441: uygulama "su ortam degiskeni yok" deyip cikti ama degeri reponun KENDI dosyalarinda var -> tek tek degil,
o dosyanin butun degerleri surece verilip yeniden denenir.

Gercek gunluk satirlari:
  iamngoni/veyra e6357c8:            Error: MissingEnvironmentVariable { name: "VEYRA_BIND_HOST" }
  katayama8000/axum-ddd-rust 982ce24: MYSQL_USER must be set: NotPresent
  Koimsurai/sora-to-ki 944d65a:      DATABASE_URL must be set: NotPresent
Neden: `.env` diske yaziliyordu ama uygulama `.env` okumuyor (veyra), adi farkli (`.env.mysql.dist`) ya da alt pakette
(`backend/.env.example`) duruyordu.

Kurallar:
  * Deger yalniz repodaki env dosyasi/sablonu ya da compose uygulama servisinden gelir; hicbir yerde yoksa (dis hesap,
    gercek gizli deger) yeniden deneme YOK. Bos deger ve test/prod dosyasi alinmaz.
  * Kip ve sistem anahtarlari (NODE_ENV, PATH...) tasinmaz; dinleme adresi/portu bizim verdigimiz porta baglanir.
  * En cok MAX_TRIES deneme ve her denemede YENI bir eksik ad gerekir.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import sidecars
from backend.services.compose_full_env import app_services_env, main_app_env
from backend.services.env_template_names import ENV_TEMPLATE_FILES

RETRY_KEY = "missing_env_retry"      # simdiye kadar eksik denen adlar
ENV_KEY = "missing_env_values"       # surece verilecek degerler
MAX_TRIES = 3
_NAME = r"([A-Z][A-Z0-9_]{2,})"
_Q = r"[`'\"]?"
_SIGNATURES = tuple(re.compile(p) for p in (
    rf'\bMissing\w* \{{ name: "{_NAME}"',
    rf"\b{_NAME}{_Q} (?:must be set|is not set|not set|is required|is not defined|is missing)\b",
    rf"\b{_NAME}{_Q} (?:env|environment)(?: variable| var)? (?:is |was )?(?:not set|not found|not defined|required|missing|must be set)",
    rf"[Ee]nvironment variable:? {_Q}{_NAME}{_Q} (?:is |was )?(?:not set|not found|not defined|required|missing|must be set)",
    rf"[Mm]issing (?:required )?(?:env|environment|config)(?:uration)?(?: variables?| vars?| secrets?)?:? {_Q}{_NAME}\b",
    rf'key not found: "{_NAME}" \(KeyError\)',
    rf"\b[Ss]et the {_Q}{_NAME}{_Q} (?:env|environment) variable",  # Fix #604: django-environ (exa-studio/ApiVault: DB_ENGINE)
    rf"KeyError: '{_NAME}'",
))
_LAUNCH = "Step 4: Launching"
_SRC_PATH = re.compile(r"\bat ([\w./\\-]+\.(?:rs|rb|py|go|ts|js)):\d+")
_SKIP_DIRS = frozenset({"node_modules", "target", "vendor", "dist", "build", "docs", "test", "tests", "examples"})
_SKIP_FILE = re.compile(r"(?:^|[._-])(?:test|tests|testing|prod|production|ci|e2e|staging)(?:[._-]|$)")
_VARIANT = re.compile(r"^\.env\.([\w-]+)\.(?:dist|example|sample|template)$")
_LOCAL_FILES = (".env.local", ".env.development", ".env.dev", ".env.docker")
_NEVER = frozenset({"PATH", "HOME", "PWD", "SHELL", "USER", "TEMP", "TMP", "LD_PRELOAD", "LD_LIBRARY_PATH", "NODE_OPTIONS",
                    "PYTHONPATH", "RUBYOPT", "RUSTFLAGS", "NODE_ENV", "RAILS_ENV", "RACK_ENV", "MIX_ENV", "APP_ENV", "CI", "PORT"})
_MODE_KEY = re.compile(r"(?:^|_)(?:ENV|ENVIRONMENT)$")
_BIND_NAMES = frozenset({"HOST", "ADDR", "ADDRESS", "SERVER_HOST", "APP_HOST", "API_HOST", "HTTP_HOST", "SERVER_ADDR",
                         "HTTP_ADDR", "SERVER_ADDRESS", "HTTP_ADDRESS"})
_PORT_NAMES = frozenset({"SERVER_PORT", "APP_PORT", "API_PORT", "HTTP_PORT", "WEB_PORT"})
_BIND_TOKEN = re.compile(r"(?:^|_)(?:BIND|LISTEN)(?:_|$)")
_ADDR = re.compile(r"(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1?\])?:(\d{2,5})")
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
_PUBLISH = re.compile(r"(?<!\S)-p\s+(\d{2,5}):(\d{2,5})(?=\s|$)")
_SQLITE_ABS = re.compile(r"^sqlite:/{3,4}((?:usr|var|data|srv|opt|home)/[\w./-]*)/[\w.-]+")
_SH_C = ' sh -c "'


def is_mode_key(key: str) -> bool:
    return bool(_MODE_KEY.search(key))


def missing_name(lines) -> Optional[str]:
    """Son baslatmadan sonraki gunlukte eksik oldugu bildirilen degisken adi (sonuncu)."""
    items = [str(x) for x in (lines or ())]
    start = max((i for i, x in enumerate(items) if _LAUNCH in x), default=-1) + 1
    for line in reversed(items[start:][-60:]):
        for sig in _SIGNATURES:
            if m := sig.search(line):
                return m.group(1)
    return None


def _dir_files(folder: Path, key: str) -> list[Path]:
    names = [".env", *ENV_TEMPLATE_FILES, *_LOCAL_FILES]
    try:
        present = {p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink()}
    except OSError:
        return []
    variants = sorted(n for n in present if _VARIANT.match(n) and n not in names and not _SKIP_FILE.search(n))
    if len(variants) > 1:  # `.env.mysql.dist` + `.env.tidb.dist`: eksik adla (MYSQL_USER) ortusen tek varyant, yoksa hicbiri
        variants = [n for n in variants if _VARIANT.match(n).group(1).lower() in key.lower()]
        variants = variants if len(variants) == 1 else []
    return [folder / n for n in (*(n for n in names if n in present), *variants)]


def _source_dirs(lines, repo_dir: Path) -> list[Path]:
    """Hata satirindaki kaynak dosyanin (`backend/src/main.rs:99`) klasoru ve repo kokune kadar ustleri."""
    for line in reversed([str(x) for x in (lines or ())][-60:]):
        m = _SRC_PATH.search(line)
        rel = Path(m.group(1).replace("\\", "/")) if m else None
        if rel and not rel.is_absolute() and ".." not in rel.parts and (repo_dir / rel).is_file():
            return [repo_dir / p for p in rel.parents if p != Path(".")]
    return []


def _search_dirs(lines, repo_dir: Path, svc_dir: Path) -> list[Path]:
    try:
        children = sorted(d for d in repo_dir.iterdir()
                          if d.is_dir() and not d.is_symlink() and not d.name.startswith(".") and d.name not in _SKIP_DIRS)
    except OSError:
        children = []
    return list(dict.fromkeys([*_source_dirs(lines, repo_dir), svc_dir, repo_dir, *children]))


def container_app_env(repo_dir: Path, cmd: list[str]) -> dict[str, str]:
    """Fix #443: `docker run` ile kosan uygulamaya compose servisinin verecegi ortam (kip/sistem anahtarlari haric)."""
    pub = _PUBLISH.search(" ".join(cmd))
    workdir = next((b for a, b in zip(cmd, cmd[1:]) if a == "-w"), "/app")
    values = _clean(main_app_env(repo_dir, workdir), "")
    return bind_to_port(values, int(pub.group(2)), container=True) if pub else values


def _clean(values: dict[str, str], key: str) -> dict[str, str]:
    return {k: v for k, v in values.items() if v != "" and "${" not in v and (
        k == key or not (k in _NEVER or (_MODE_KEY.search(k) and v.lower() in ("production", "prod", "test"))))}


def values_for(key: str, lines, repo_dir: Path, svc_dir: Path) -> tuple[dict[str, str], str]:
    """(anahtari tasiyan ilk kaynagin butun degerleri, kaynagin adi); yoksa ({}, '')."""
    for folder in _search_dirs(lines, repo_dir, svc_dir):
        for path in _dir_files(folder, key):
            values = _clean(sidecars.read_dotenv(path), key)
            if key in values:
                return values, path.relative_to(repo_dir).as_posix()
    for name, env in app_services_env(repo_dir).items():
        values = _clean(env, key)
        if key in values:
            return values, f"compose servisi {name}"
    return {}, ""


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, svc_dir: Path, given=()) -> Optional[tuple[dict, str, str]]:
    """(yeni servis, eksik ad, kaynak) ya da None. Donerse `run[RETRY_KEY]` ve `run[ENV_KEY]` yazilir."""
    tried = list(run.get(RETRY_KEY) or [])
    name = missing_name(lines)
    if not name or name in tried or len(tried) >= MAX_TRIES or name in (run.get(ENV_KEY) or {}) or name in given:
        return None
    values, source = values_for(name, lines, repo_dir, svc_dir)
    if not values:
        return None
    run[RETRY_KEY] = [*tried, name]
    run[ENV_KEY] = {**values, **(run.get(ENV_KEY) or {})}
    return {**svc, "run_command": _with_sqlite_dir(svc.get("run_command") or "", values)}, name, source


def _with_sqlite_dir(cmd: str, values: dict[str, str]) -> str:
    """Kapsayicida `sqlite:///usr/src/app/db/db.sqlite` gibi mutlak yolun klasoru yoktur; once olusturulur."""
    if not cmd.startswith("docker run ") or _SH_C not in cmd:
        return cmd
    dirs = sorted({"/" + m.group(1) for v in values.values() if (m := _SQLITE_ABS.match(v)) and ".." not in m.group(1)})
    dirs = [d for d in dirs if f"mkdir -p {d};" not in cmd]
    return cmd.replace(_SH_C, _SH_C + "".join(f"mkdir -p {d}; " for d in dirs), 1) if dirs else cmd


def _is_bind(key: str) -> bool:
    return key in _BIND_NAMES or bool(_BIND_TOKEN.search(key))


def bind_to_port(values: dict[str, str], port: int, container: bool) -> dict[str, str]:
    """Dinleme adresi/portu bizim bekledigimiz porta cevrilir; kapsayicida loopback yerine 0.0.0.0 dinlenir."""
    out = dict(values)
    carriers = []
    for key, val in values.items():
        m = _ADDR.fullmatch(val) if _is_bind(key) else None
        if m:
            carriers.append(key)
            if container and m.group(1) in _LOOPBACK_HOSTS:
                out[key] = f"0.0.0.0:{m.group(2)}"
        elif val.isdigit() and (key in _PORT_NAMES or (key.endswith("_PORT") and _BIND_TOKEN.search(key))):
            carriers.append(key)
        elif container and _is_bind(key) and val in _LOOPBACK_HOSTS:
            out[key] = "0.0.0.0"
    if carriers:  # birden cok dinleyicide (HTTP + gRPC) yalniz HTTP olan, yoksa adi en kisa olan tasinir
        main = min(carriers, key=lambda k: ("HTTP" not in k, len(k), k))
        out[main] = str(port) if out[main].isdigit() else f"{out[main].rsplit(':', 1)[0]}:{port}"
    return out


def _to_host(values: dict[str, str], infra: list[dict]) -> dict[str, str]:
    """Yerel surec: yan servisin adi 127.0.0.1'e, kapsayici portu yayimlanan ana makine portuna cevrilir."""
    out = dict(values)
    for svc in infra:
        name, ports = str(svc["name"]), {c: h for h, c in svc.get("port_pairs") or []}
        for key, val in values.items():
            if val == name:
                out[key] = sidecars.LOOPBACK
                port_key = re.sub(r"(?:HOST(?:NAME)?|SERVER|ADDR(?:ESS)?)$", "PORT", key)
                if port_key != key and values.get(port_key, "").isdigit():
                    out[port_key] = str(ports.get(int(values[port_key]), values[port_key]))
                continue
            m = re.fullmatch(rf"([A-Za-z][\w+.-]*://(?:[^@/]*@)?|){re.escape(name)}(?::(\d+))?([/?].*)?", val)
            if m and (m.group(1) or m.group(2)):
                port = ports.get(int(m.group(2)), m.group(2)) if m.group(2) else None
                out[key] = m.group(1) + sidecars.LOOPBACK + (f":{port}" if port else "") + (m.group(3) or "")
    return out


def apply(run: dict, cmd: list[str], extra_env: dict[str, str], infra: list[dict], port: int) -> tuple[list[str], dict[str, str]]:
    """Baslatma komutuna/ortamina degerleri ekler; deger yoksa girdiler aynen doner. Acik verilen deger ezilmez."""
    values = run.get(ENV_KEY)
    if not values:
        return cmd, extra_env
    if cmd[:2] == ["docker", "run"]:
        pub = _PUBLISH.search(" ".join(cmd))
        values = bind_to_port(values, int(pub.group(2)) if pub else port, container=True)
        given = {t.split("=", 1)[0] for prev, t in zip(cmd, cmd[1:]) if prev == "-e"}
        args = [a for k, v in values.items() if k not in given for a in ("-e", f"{k}={v}")]
        return cmd[:2] + args + cmd[2:], extra_env
    prefix = {t.split("=", 1)[0] for t in cmd if re.match(r"[A-Za-z_]\w*=", t)}
    values = _to_host(bind_to_port(values, port, container=False), infra)
    return cmd, {**{k: v for k, v in values.items() if k not in prefix}, **extra_env}
