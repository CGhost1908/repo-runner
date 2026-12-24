"""Fix #624: compose'suz depoda veritabani yalniz CI is akisinin `services:` bolumunde tanimli -> ayni yan servis kurulur.

Kanit (ikp4success/shopasource 920b55a): `.github/workflows/ci.yml` `services: postgres` (POSTGRES_USER/PASSWORD/DB) ve ayni
isin `env:` blogu DB_USER, DB_PASS, DB_DOMAIN: localhost, DB_PORT, DB_NAME diyor. Uygulama once `ENV_CONFIGURATION is
required.` ile duser (#466 verir), sonra `os.environ['DB_USER']` okur; adlar tek tek verilse de baglanacak veritabani yoktur.

Kurallar (hepsi birden):
  * Yalniz uygulama acilamadiktan SONRA: gunluk o isin bir baglanti degiskenini eksik diye aniyor ya da servisin portuna baglanti
    reddedildi. Veritabansiz da acilan depo etkilenmez.
  * Compose yok, baska kural yan servis kurmuyor, `.env` baglanti adlarina CI'dakinden farkli deger vermiyor.
  * Uygulamanin kaynagi baglanti adlarindan en az birini okuyor (CI'daki veritabani baska bir sey icin olabilir).
Baglanti degerleri tek seferde, sunucu 127.0.0.1 ve kapsayici portu olacak bicimde verilir; ana makine portu tasinirsa
`sidecars.remap_env` onu izler. `${{ secrets.* }}` gibi cozulemeyen deger alinmaz, hicbir deger uydurulmaz.
"""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

import yaml

from backend.services import disposable_db, path_guard, sidecars
from backend.services.stack_info import iter_repo_files, read_text_any

ACTIVE_KEY = "ci_services"  # kosuda bu yan servisler kurulsun
MAX_SOURCE_FILES, MAX_BYTES = 600, 300_000
_SOURCE = (".py", ".js", ".mjs", ".cjs", ".ts", ".go", ".rb", ".php", ".java", ".kt", ".rs", ".ex", ".exs", ".cs",
           ".properties", ".yml", ".yaml")
_LOOPBACKS = ("localhost", "127.0.0.1")
_EXPR = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")
_SERVICE_PORT = re.compile(r"job\.services\.[\w-]+\.ports\[\s*['\"]?(\d+)['\"]?\s*\]")
_ENV_REF = re.compile(r"env\.(\w+)")
_REFUSED = re.compile(r"ECONNREFUSED|connection refused|could not connect|can't connect to", re.IGNORECASE)
# Baglanti adresini adiyla anmadan DATABASE_URL okuyan kitapliklar
_IMPLICIT_URL = re.compile(r"\bdj_database_url\b|\benv\.db(?:_url)?\(")


@dataclass(frozen=True)
class CiJob:
    services: tuple[dict, ...]
    connection: dict[str, str]  # uygulamaya verilecek, yan servise uyarlanmis baglanti degerleri
    locators: tuple[str, ...]   # icinde sunucu adresi olan adlar
    env: dict[str, str]         # isin cozulen butun `env:` degerleri
    raw: dict[str, str]         # baglanti adlarinin CI'da yazdigi hali


def _env(node) -> dict[str, str]:
    env = node.get("env") if isinstance(node, dict) else None
    return {str(k): str(v) for k, v in env.items() if isinstance(v, (str, int, float))} if isinstance(env, dict) else {}


def _resolve(value: str, env: dict[str, str]) -> Optional[str]:
    """`${{ env.X }}` ve `${{ job.services.S.ports[5432] }}` cozulur; baska ifade (secrets, matrix) -> None."""
    unknown = False

    def one(m: re.Match) -> str:
        nonlocal unknown
        if port := _SERVICE_PORT.fullmatch(m.group(1)):
            return port.group(1)
        ref = _ENV_REF.fullmatch(m.group(1))
        if ref and "${{" not in env.get(ref.group(1), "${{"):
            return env[ref.group(1)]
        unknown = True
        return ""

    out = _EXPR.sub(one, value)
    return None if unknown or "\n" in out else out


def _service(name: str, spec, env: dict[str, str]) -> Optional[dict]:
    image = _resolve(str(spec.get("image") or ""), env) if isinstance(spec, dict) else None
    base = sidecars._image_base(image) if image else ""
    pairs = [p for e in spec.get("ports") or [] if (p := sidecars._port_pair(e))] if image else []
    port = sidecars.default_port(base) or next((cont for _, cont in pairs), None)
    if not image or port is None or not sidecars._is_infra_image(base):
        return None
    own = {k: _resolve(v, env) for k, v in _env(spec).items()}
    if None in own.values():
        return None  # parola/kullanici bilinmeden kurulan veritabanina uygulama giremez
    lines = [f"{k}={v}" for k, v in own.items()]
    defaults = sidecars._default_auth_env(base, lines)
    return {"name": name, "image": image, "env": lines + defaults, "auth_defaults": defaults, "command": [],
            "ports": [port], "port_pairs": [(port, port)], "published": [h for h, cont in pairs if cont == port]}


def _adapted(key: str, value: str, services: list[dict]) -> tuple[Optional[str], bool]:
    """(yan servise uyarlanmis deger, sunucu adresi iceriyor mu); baska bir yerel sunucuyu gosteren deger -> (None, False).

    Servis adi ve localhost 127.0.0.1 olur, CI'nin ana makine portu kapsayici portuna cevrilir."""
    ports = {str(h): str(s["ports"][0]) for s in services for h in (*s["published"], s["ports"][0])}
    if value in ports:
        return ports[value], False
    names = "|".join(re.escape(n) for n in ["localhost", "127.0.0.1", *(s["name"] for s in services)])
    m = re.search(rf"(?:^|@|//|\()({names})(?=$|[:/?)])(?::(\d+))?", value)
    if not m:
        return value, False
    known = m.group(2) in ports if m.group(2) else m.group(1) not in _LOOPBACKS or bool(sidecars._CONN_KEY.search(key))
    if not known:
        return None, False
    return value[:m.start(1)] + sidecars.LOOPBACK + (f":{ports[m.group(2)]}" if m.group(2) else "") + value[m.end():], True


def _job(workflow: dict, job: dict) -> Optional[CiJob]:
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    raw: dict[str, str] = {}
    for node in (job, workflow, *steps):  # isin kendi blogu once; adimlar yalniz eksik adlari tamamlar
        raw = {**_env(node), **raw}
    env = {k: r for k, v in raw.items() if (r := _resolve(v, raw)) is not None}
    specs = job.get("services")
    found = [s for n, spec in (specs.items() if isinstance(specs, dict) else ()) if (s := _service(str(n), spec, raw))]
    services = [s for i, s in enumerate(found) if s["ports"] not in [o["ports"] for o in found[:i]]]  # pod'da port tek
    connection, locators = {}, []
    for key, value in env.items():
        new, is_locator = _adapted(key, value, services)
        if new is not None and (is_locator or sidecars._CONN_KEY.search(key)):
            connection[key] = new
            locators += [key] if is_locator else []
    if not services or not locators:
        return None
    return CiJob(tuple(services), connection, tuple(locators), env, {k: env[k] for k in connection})


def _jobs(repo_dir: Path) -> Iterator[CiJob]:
    folder = repo_dir / ".github" / "workflows"
    for path in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if folder.is_dir() else []:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) if path_guard.is_inside(repo_dir, path) else None
        except (yaml.YAMLError, OSError):
            continue
        jobs = data.get("jobs") if isinstance(data, dict) else None
        for job in jobs.values() if isinstance(jobs, dict) else ():
            if isinstance(job, dict) and (found := _job(data, job)):
                yield found


def _source_reads(repo_dir: Path, job: CiJob) -> bool:
    word = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(map(re.escape, job.locators)) + r")(?![A-Za-z0-9_])")
    for path in iter_repo_files(repo_dir, _SOURCE, max_files=MAX_SOURCE_FILES):
        if ".github" in path.parts or re.search(r"(?:^test_|_test\.|\.test\.|\.spec\.|^conftest\.py$)", path.name):
            continue
        try:
            text = read_text_any(path)[:MAX_BYTES]
        except OSError:
            continue
        if word.search(text) or ("DATABASE_URL" in job.locators and _IMPLICIT_URL.search(text)):
            return True
    return False


def find(repo_dir: Path) -> Optional[CiJob]:
    """Uygulamanin baglanti adlarini okudugu ilk CI isi; compose varsa ya da `.env` baska bir adres veriyorsa None."""
    from backend.services.env_loopback_sidecar import env_values, has_compose
    if not (repo_dir / ".github" / "workflows").is_dir() or has_compose(repo_dir) or disposable_db.under_other_compose(repo_dir):
        return None
    own = env_values(repo_dir)
    return next((job for job in _jobs(repo_dir)
                 if not any(own.get(k) and own[k] not in (job.raw[k], job.connection[k]) for k in job.connection)
                 and _source_reads(repo_dir, job)), None)


def plan(run: dict, lines, names: list[str], repo_dir: Path) -> Optional[tuple[dict[str, str], list[str]]]:
    """(baglanti disinda kalan, gunlukte istenen degerler; verilen butun adlar) ya da None. Kosu basina bir kez."""
    refused = [str(x) for x in lines if _REFUSED.search(str(x))]
    if run.get(ACTIVE_KEY) or not (names or refused):
        return None
    if sidecars.infra_services(repo_dir):
        return None
    job = find(repo_dir)
    if job is None:
        return None
    ports = {str(p) for s in job.services for p in s["ports"]}
    if not set(names) & set(job.connection) and not any(ports & set(re.findall(r"\d+", line)) for line in refused):
        return None
    run[ACTIVE_KEY] = True
    extra = {n: job.env[n] for n in names if job.env.get(n) and n not in job.connection}
    return extra, [*extra, *job.connection]


def for_run(run: Optional[dict], repo_dir: Path, existing: list[dict]) -> list[dict]:
    """Kosuda etkinse `sidecars.infra_services` bicimindeki yan servisler; baglanti degerleri ilk girdide tasinir."""
    if not run or not run.get(ACTIVE_KEY) or existing or (job := find(repo_dir)) is None:
        return []
    first, *rest = [{k: v for k, v in s.items() if k != "published"} for s in job.services]
    return [{**first, "app_env": dict(job.connection), "native_env": True}, *rest]
