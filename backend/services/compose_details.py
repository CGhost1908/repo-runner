"""Compose servis ayrintilari: yan servis ve kapsayicidaki uygulama compose'un verdigi ortami birebir gorsun.

Fix #481: uygulama servisinin baglanti ayari herhangi bir adla verilebilir (hhandhuan/ku-bbs: KUBBS_MYSQL_DSN; OpenReservation:
`Reservation_ConnectionStrings__Reservation`; rafaelfgx/Architecture: `ConnectionStrings__Context`). Yalniz DB_*/REDIS_* adlari
tasindigi icin uygulama kendi ayar dosyasindaki adrese/parolaya dusuyordu. Ad yerine DEGERE bakilir: sunucusu bir yan servis
(ya da onun container_name/hostname/ag takma adi) olan deger ve ayni servisin veritabani/onbellek adli kardesleri tasinir.
Fix #483: `command`/`entrypoint` icinde `$$` -> `$` ve `${VAR}` cozulur (ku-bbs redis: `--requirepass "$$REDIS_PASSWORD"` kabukta
surec numarasina donusuyordu); `entrypoint:` artik yok sayilmaz (safe-client-gateway: sertifikayi entrypoint kopyalar).
Fix #484: yan servise baglanan repo ICI dosyalar (`./schema.sql:/docker-entrypoint-initdb.d/...`) kapsayiciya KOPYALANIR.
Ana makine klasoru baglanmaz: yalniz repo kokunun icindeki, sembolik bag olmayan, kucuk dosyalar tar ile gonderilir.
"""
import io
import re
import shlex
import tarfile
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from backend.services import mysql_init_accounts

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
_REF = re.compile(r"\$\$|\$\{([A-Za-z_]\w*)(?:(:?)-([^}$]*)|:?\?[^}]*)?\}|\$([A-Za-z_]\w*)")
_STORE_TOKENS = frozenset({"db", "database", "mysql", "mariadb", "postgres", "postgresql", "pg", "redis", "mongo", "mongodb",
                           "mssql", "amqp", "rabbitmq", "dbtype"})
MAX_FILES, MAX_BYTES = 200, 20 * 1024 * 1024
# Veri klasorleri: repoda duran bos/eski veri dizini sunucunun kendi verisinin ustune yazilmaz
_DATA_TARGETS = ("/var/lib", "/data", "/bitnami", "/var/opt", "/var/run", "/run", "/tmp", "/proc", "/sys", "/dev")


def interpolate(text: str, variables: dict[str, str]) -> str:
    """Compose kurali: `$$` -> `$`; `${VAR}`/`$VAR` repo degerinden, yoksa varsayilani, o da yoksa bos."""
    def sub(m: re.Match) -> str:
        if m.group(0) == "$$":
            return "$"
        value = variables.get(m.group(1) or m.group(4))
        if m.group(2) == ":" and not value:
            value = None
        return value if value is not None else (m.group(3) or "")
    return _REF.sub(sub, str(text))


def split_command(cmd: str) -> list[str]:
    """Fix #349: a compose `command:` string is split into words the way the shell/compose does, so quotes group and are
    removed (`--console-address ":8900"` -> `:8900`). Unbalanced quotes -> plain whitespace split."""
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def words(value, variables: dict[str, str]) -> list[str]:
    """Compose `command`/`entrypoint` (liste ya da metin) -> cozulmus kelimeler (Fix #483)."""
    if isinstance(value, str):
        value = split_command(value)
    return [interpolate(w, variables) for w in value] if isinstance(value, list) else []


def aliases(name: str, svc: dict) -> list[str]:
    """Servisin adi disinda ayni ag icinde cozulen adlari (container_name, hostname, ag takma adlari)."""
    found = [svc.get("container_name"), svc.get("hostname")]
    networks = svc.get("networks")
    for net in networks.values() if isinstance(networks, dict) else []:
        extra = net.get("aliases") if isinstance(net, dict) else None
        found += extra if isinstance(extra, list) else []
    return [a for a in dict.fromkeys(f for f in found if isinstance(f, str)) if a != name and _NAME.fullmatch(a)]


def points_at(value: str, names: Iterable[str]) -> bool:
    """Deger bu adlardan birini SUNUCU konumunda mi veriyor (`x`, `x:6379`, `//u:p@x/db`, `tcp(x:3306)`, `Server=x;`)."""
    return any(re.search(rf"(?:^|//|[@(=,;\s]){re.escape(n)}(?=$|[:;/,)?\s])", str(value)) for n in names)


def carries_login(value: str) -> bool:
    return re.search(r"[^/@\s]@|(?:password|pwd)\s*=", str(value), re.I) is not None


def _tokens(key: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", key)}


def linked_env(env: dict[str, str], names: Iterable[str]) -> dict[str, str]:
    """Fix #481: `env` icinden yan servise baglanan girdiler + (en az biri varsa) veritabani/onbellek adli kardesleri."""
    names = list(names)
    direct = {k for k, v in env.items() if v and points_at(v, names)}
    if not direct:
        return {}
    return {k: v for k, v in env.items()
            if v and (k in direct or (_tokens(k) & _STORE_TOKENS and not v.startswith("/")))}


def _bind(volume, variables: dict[str, str]) -> Optional[tuple[str, str]]:
    if isinstance(volume, dict):
        if volume.get("type") != "bind":
            return None
        source, target = volume.get("source"), volume.get("target")
    else:
        parts = interpolate(volume, variables).split(":")
        if len(parts) < 2:
            return None
        source, target = parts[0], parts[1]
    if not isinstance(source, str) or not isinstance(target, str):
        return None
    source = interpolate(source, variables)
    # `ad:/hedef` adlandirilmis birimdir; yalniz `./` / `../` ile baslayan yol repo dosyasidir
    return (source, target) if source.startswith(("./", "../")) and target.startswith("/") else None


def repo_files(repo_dir: Path, compose_dir: Path, svc: dict, variables: dict[str, str]) -> list[tuple[Path, str]]:
    """Fix #484: (repo ici dosya, kapsayicidaki yol) ciftleri; sinir asilirsa ya da repo disina cikilirsa o baglama atlanir."""
    root, out, total = repo_dir.resolve(), [], 0
    volumes = svc.get("volumes")
    for volume in volumes if isinstance(volumes, list) else []:
        bind = _bind(volume, variables)
        if bind is None:
            continue
        target = PurePosixPath(bind[1])
        if ".." in target.parts or any(target == PurePosixPath(d) or PurePosixPath(d) in target.parents for d in _DATA_TARGETS):
            continue
        source = compose_dir / bind[0]
        try:
            resolved = source.resolve()
            resolved.relative_to(root)
            if source.is_symlink() or resolved == root or not resolved.exists():
                continue
            pairs = [(resolved, str(target))] if resolved.is_file() else [
                (f, str(target / f.relative_to(resolved).as_posix())) for f in sorted(resolved.rglob("*"))
                if f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(root)]
            size = sum(f.stat().st_size for f, _ in pairs)
        except (OSError, ValueError):
            continue
        if len(out) + len(pairs) > MAX_FILES or total + size > MAX_BYTES:
            continue
        out += pairs
        total += size
    return out


def tar_bytes(files: list[tuple[Path, str]], env: Optional[dict[str, str]] = None) -> bytes:
    """`docker cp - <ad>:/` icin arsiv: root sahibi, okunur; betiklerde Windows satir sonu temizlenir."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path, target in files:
            data = mysql_init_accounts.align(target, path.read_bytes(), env or {})  # Fix #883
            script = target.endswith(".sh")
            if script:
                data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(target.lstrip("/"))
            info.size, info.mode = len(data), 0o755 if script else 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def build_plan(repo_dir: Path, compose_dir: Path, svc: dict, is_infra) -> Optional[dict]:
    """Fix #490: `build:` + kayit defterinde olmayan yerel imaj adi -> {context, dockerfile, base}; Dockerfile'in son `FROM`u
    altyapi imaji degilse, baglam repo disindaysa ya da imaj adi bir kayit defteri adresiyse None."""
    build = svc.get("build")
    if build is None or "/" in str(svc.get("image", "")):
        return None
    spec = build if isinstance(build, dict) else {"context": build}
    try:
        root = repo_dir.resolve()
        context = (compose_dir / str(spec.get("context") or ".")).resolve()
        dockerfile = (context / str(spec.get("dockerfile") or "Dockerfile")).resolve()
        context.relative_to(root)
        dockerfile.relative_to(root)
        text = dockerfile.read_text(encoding="utf-8", errors="ignore")
    except (OSError, ValueError):
        return None
    bases = re.findall(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)", text, re.M | re.I)
    if not bases or "$" in bases[-1] or not is_infra(bases[-1]):
        return None
    return {"context": str(context), "dockerfile": str(dockerfile), "base": bases[-1]}
