"""Infrastructure sidecars (databases, caches, brokers) declared in a repo's docker-compose file.

Kubernetes-style "pod": one placeholder container owns the network namespace and publishes every port;
sidecars (and a containerized app) join it with --network container:<pod>, so the app reaches them on
127.0.0.1 *and* by compose service name (--add-host <name>:127.0.0.1). Natively-run apps reach them
through the ports the pod publishes on the host.
"""
import json
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import yaml

from backend.services import compose_details, env_placeholders, image_mirror

# Fix #291: `pgvector/pgvector:pg16` (a postgres image with the vector extension) matched no INFRA_KEYWORD, so the compose `db`
# service was never started (Abolfazlrwm/docubot: only redis came up, Django: `failed to resolve host 'db'`). It is a postgres.
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
INFRA_KEYWORDS = ("mysql", "mariadb", "postgres", "postgis", "pgvector", "redis", "mongo", "rabbitmq", "elasticsearch",
                  "memcached", "minio", "kafka", "zookeeper", "nats", "mailhog", "mailpit", "valkey", "keydb",
                  "mssql", "azure-sql-edge", "openldap", "solr")  # Fix #520: solr
# Fix #90: admin UIs and metric exporters often embed DB/broker names (mongo-express, redisinsight, kafka-ui,
# postgres-exporter) and would otherwise spin up as sidecars, eating RAM and stalling readiness for 90s.
_TOOL_IMAGE_TOKENS = frozenset({
    "commander", "express", "exporter", "ui", "gui", "admin", "dashboard", "web", "browser", "insight", "tools",
})
_TOOL_IMAGE_SUBSTRINGS = ("insight", "exporter", "admin")
READY_TIMEOUT_S = 90
# Fix #350: every sidecar port gets at least this many seconds of readiness probing even when an earlier, unreachable
# service already used up the shared READY_TIMEOUT_S (a later redis was reported unreachable without a single probe).
READY_FLOOR_S = 10
POD_IMAGE = "alpine:3"
DOCKER_SHORT_S = 30    # rm / exec / logs
PULL_RETRY_WAIT_S = 3
DOCKER_RUN_S = 600     # `docker run -d` may pull the image first
DOCKER_BUILD_S = 900   # Fix #490: `docker build` of a repo-defined database image
LOOPBACK = "127.0.0.1"  # pod ports are never published on 0.0.0.0 (Fix #48)


# Fix #212: parallel trial workers share one backend (and one host). A fixed `-p 127.0.0.1:3306:3306` made the
# second pod fail ("port is already allocated"), and the pod run result was ignored, so every sidecar then failed
# with "cannot join network namespace of a non running container". Sidecar host ports are now (a) published only
# when the app really reaches them from the host, (b) moved to a free port when the wanted one is taken, and
# (c) remembered here so the native app's env can follow them.
_PORT_LOCK = threading.Lock()
_RESERVED_HOST_PORTS: set[int] = set()   # ports handed out to pods of this process that may not listen yet
_POD_PORT_MAPS: dict[str, dict[int, int]] = {}   # pod name -> {wanted host port: host port actually used}
_ENV_LOOPBACK_PODS: set[str] = set()             # Fix #363: pods that carry a `.env`-declared loopback Postgres/Redis sidecar
_POD_NATIVE_MONGO_ENV: dict[str, dict[str, str]] = {}  # Fix #367: pod name -> {MONGO*_URL key: pod-side URI} for a natively-run app
_PORT_CONFLICT_MARKERS = ("already allocated", "ports are not available", "address already in use")
POD_START_ATTEMPTS = 3


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())[:24]


def pod_name(repo_dir: Path) -> str:
    return f"rr_pod_{_slug(repo_dir.name)}"


# Fix #48: official DB images exit on first start when no password is configured. Only fixed strings are added
# (no repo input reaches the value); start_pod binds every published pod port to 127.0.0.1 so trust/empty-password
# auth never reaches the LAN.
_PG_AUTH_KEYS = ("POSTGRES_PASSWORD", "POSTGRES_HOST_AUTH_METHOD")
_MYSQL_AUTH_KEYS = ("MYSQL_ROOT_PASSWORD", "MYSQL_ALLOW_EMPTY_PASSWORD", "MYSQL_RANDOM_ROOT_PASSWORD")
_MARIADB_AUTH_KEYS = ("MARIADB_ROOT_PASSWORD", "MARIADB_ALLOW_EMPTY_ROOT_PASSWORD", "MARIADB_RANDOM_ROOT_PASSWORD")


# Fix #573 (openwaka/openwaka): `POSTGRES_PASSWORD_FILE: /run/waka-secrets/postgres-password` names a file that a one-shot
# compose service or a compose secret writes; that file is never in the sidecar, so the image exits before it initialises.
_FILE_SETTING = re.compile(r"^(?:POSTGRES|MYSQL|MARIADB|MONGO)_\w+_FILE=(.*)$")


def _without_missing_files(env: list[str], provided: set[str]) -> list[str]:
    """Database `*_FILE` settings whose file is not copied into the sidecar are dropped; #48 then opens the local pod."""
    return [e for e in env if not (m := _FILE_SETTING.match(str(e))) or m.group(1).strip() in provided]


def _default_auth_env(image_base: str, env: list[str]) -> list[str]:
    """`KEY=VAL` lines to add so a password-less compose DB service starts (local pod only)."""
    # Fix #611: the images read `POSTGRES_PASSWORD=` (a template line left for the user to fill in) as "not specified" and exit
    keys = {k.strip() for k, _, v in (str(e).partition("=") for e in env) if v.strip()}
    if "mariadb" in image_base:
        if not keys & set(_MARIADB_AUTH_KEYS + _MYSQL_AUTH_KEYS):
            return ["MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=yes"]
    elif "mysql" in image_base:
        if not keys & set(_MYSQL_AUTH_KEYS):
            return ["MYSQL_ALLOW_EMPTY_PASSWORD=yes"]
    elif "postgres" in image_base or "postgis" in image_base or "pgvector" in image_base:  # Fix #291
        if not keys & set(_PG_AUTH_KEYS):
            return ["POSTGRES_HOST_AUTH_METHOD=trust"]
    return []


# Fix #482: Microsoft names the image only by its path (`mcr.microsoft.com/mssql/server`); the last part, `server`, says nothing.
# rafaelfgx/Architecture therefore ran without its database. The licence flag (ACCEPT_EULA) is only ever the repo's own.
_MSSQL_IMAGE = re.compile(r"(?:^|/)mssql/(?:rhel/)?server(?:[:@]|$)")


def _image_base(image: str) -> str:
    if _MSSQL_IMAGE.search(image.lower()):
        return "mssql"
    return image.split("/")[-1].split(":")[0].lower()


# Fix #234: compose `build:` + `image: mariadb-pv:10` names a LOCAL image (RAWeb): it is not on any registry, so
# `docker run` failed with "pull access denied" and the whole pod was unusable. A locally built image whose name is an
# official infra name plus a suffix is run as the official image (same major tag when it is a plain version).
_OFFICIAL_INFRA = ("mariadb", "mysql", "postgres", "redis", "memcached")
_PLAIN_TAG = re.compile(r"\d+(?:\.\d+){0,2}")


def official_image(svc: dict, image_base: str) -> str:
    """The compose image, or its official counterpart when it is a repo-built local image (`build:`) like mariadb-pv."""
    image = svc["image"]
    if "build" not in svc:
        return image
    for name in _OFFICIAL_INFRA:
        if image_base != name and re.match(rf"{name}[-_.]", image_base):
            last = image.split("/")[-1]
            tag = last.split(":", 1)[1] if ":" in last else "latest"
            return f"{name}:{tag if _PLAIN_TAG.fullmatch(tag) else 'latest'}"
    return image


def local_build_only(svc: dict, image_base: str) -> bool:
    """Fix #936: `build:` + a registry-less, non-official image name (`<app>-minio:dev`) that Fix #234/#490/#904a could not map to an
    infra image (the Dockerfile stage that makes it is an app/tool stage such as distroless). It exists only after a local
    `docker build`, so `docker run` can only fail with `pull access denied` (opennavo/OpenNavo minio). Building an arbitrary repo
    stage inside the sidecar step is not safe (minutes of compiling, repo-defined RUN steps), so such a service is skipped, loudly.
    An exact official name (`image: redis` + `build:`) or a registry path is still pulled as before."""
    image = svc.get("image")
    return ("build" in svc and isinstance(image, str) and "/" not in image and image_base not in INFRA_KEYWORDS
            and bool(re.match(r"[a-z0-9][a-z0-9_.-]*(?::[\w.-]+)?$", image.lower())))


# Fix #235: compose environment values such as `${POSTGRES_USER}` or `${DB_PASSWORD:-secret}` used to be dropped, so the
# database started with the image's default (trust) auth and the app, which reads the same names from the repo's
# .env(.example), failed with `role "aredl" does not exist` / `Access denied`. They are now resolved the way compose
# does: from the repo's own .env, else its .env.example/.sample/.template, else the `:-default`. Only repo files are
# read (never the host environment), so no host secret can reach a container; unresolved values stay dropped.
_VAR_FILES = (".env.template", ".env.sample", ".env.example", ".env")  # later wins
# Fix #355: the required form `${VAR:?message}` / `${VAR?message}` resolves like `${VAR}` (healthysync: `POSTGRES_PASSWORD:?...`
# stayed literal, so the db sidecar and the app URL lost the password). Not set in the repo files -> still unresolved.
_VAR_REF = re.compile(r"\$\{([A-Za-z_]\w*)(?:(?::?-([^}$]*))|:?\?[^}]*)?\}")


# Fix #352: a compose app service's `env_file:` (activist: `.env.dev` holds DATABASE_USER/NAME/HOST/PORT) is where the stack
# keeps its values; `${DATABASE_USER}` stayed unresolved, the db sidecar got no user and the local Django ran as the OS user
# (`role "<os user>" does not exist`). Repo-internal env_file entries (inside the repo root, existing) are now the lowest
# variable source, and their connection keys also reach the natively run app. Password/secret/token-like keys are never
# taken (not logged, not passed): the sidecar then keeps its documented trust-auth path.
_SECRET_NAME = re.compile(r"PASS|SECRET|TOKEN|PRIVATE|CREDENTIAL|API_?KEY", re.I)


def compose_env_file_values(repo_dir: Path) -> dict[str, str]:
    """Non-secret KEY=VALUE pairs of the repo-internal `env_file` entries of the compose services (first key wins)."""
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None) or dev_compose(repo_dir)
    if not compose:
        return {}
    try:
        root = repo_dir.resolve()
    except OSError:
        return {}
    data = _load_compose(compose, repo_dir)
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict):
        return {}
    out: dict[str, str] = {}
    for svc in services.values():
        entries = svc.get("env_file") if isinstance(svc, dict) else None
        entries = [entries] if isinstance(entries, (str, dict)) else entries if isinstance(entries, list) else []
        for entry in entries:
            rel = entry.get("path") if isinstance(entry, dict) else entry
            if not isinstance(rel, str):
                continue
            try:
                path = (compose.parent / rel).resolve()
                path.relative_to(root)
            except (OSError, ValueError):
                continue
            if path.is_file():
                for k, v in read_dotenv(path).items():
                    if v != "" and not _SECRET_NAME.search(k):
                        out.setdefault(k, v)
    return out


def compose_variables(repo_dir: Path) -> dict[str, str]:
    """KEY=VALUE pairs from the repo's env templates and .env next to the compose file (.env wins)."""
    out: dict[str, str] = compose_env_file_values(repo_dir)  # Fix #352: lowest priority
    declared = dict(out)
    for name in _VAR_FILES:
        values = read_dotenv(repo_dir / name)
        out.update({k: v for k, v in values.items() if v != ""})
        declared.update({k: v for k, v in values.items() if v != "" or k not in declared})
    # Fix #686: `.env`de bosaltilan OAUTH_ISSUER sablondan geri gelmesin; `.env`in kendi degeri kalir
    kept = {k for k, v in read_dotenv(repo_dir / ".env").items() if v != ""}
    unusable = env_placeholders.unusable_login_addresses(declared) - kept
    out = {k: v for k, v in out.items() if k not in unusable}
    nested = _nested_compose(repo_dir)
    if nested:  # Fix #358: templates next to the compose file in deploy/; an empty *PASSWORD stays empty (sidecar is trust-auth)
        for name in _VAR_FILES:
            for k, v in read_dotenv(nested.parent / name).items():
                if v != "" or (_SECRET_NAME.search(k) and "PASS" in k.upper()):
                    out.setdefault(k, v)
    return _expand_nested(out)


def _expand_nested(variables: dict[str, str]) -> dict[str, str]:
    """Fix #317: compose/.env values may reference other keys (`DB_PASSWORD="${DB_USERNAME}"`, RetroAchievements/RAWeb);
    the literal `${DB_USERNAME}` made the sidecar drop MYSQL_PASSWORD (-> `Access denied` for the app, whose .env copy
    resolves it). References are expanded from the same repo files (<= 5 passes, so cycles end); unresolvable ones stay
    literal and the entry is dropped by `resolve_vars` exactly as before. Values without `${` are untouched."""
    out = dict(variables)
    for _ in range(5):
        changed = False
        for key, val in out.items():
            if "${" not in val:
                continue
            new = _VAR_REF.sub(lambda m: (out[m.group(1)] if m.group(1) in out and "${" not in out[m.group(1)]
                                          else (m.group(2) if m.group(2) is not None and m.group(1) not in out else m.group(0))), val)
            if new != val:
                out[key], changed = new, True
        if not changed:
            break
    return out


def resolve_vars(value: str, variables: dict[str, str]) -> Optional[str]:
    """Substitute `${VAR}`/`${VAR:-default}`; None when a reference cannot be resolved (caller drops the entry)."""
    failed = False

    def sub(m: re.Match) -> str:
        nonlocal failed
        if m.group(1) in variables:
            return variables[m.group(1)]
        if m.group(2) is not None:
            return m.group(2)
        failed = True
        return ""

    out = _VAR_REF.sub(sub, str(value))
    return None if failed or "${" in out else out


# Fix #236: a compose database without a `ports:` entry (kuroshiro: only the app container talks to it) used to get no
# readiness wait and, for a natively run app, no published port, so the app got ECONNREFUSED 127.0.0.1:5432. The
# service's well-known container port is used instead (the image decides the port, no repo-specific value).
_DEFAULT_PORTS = (("postgis", 5432), ("postgres", 5432), ("pgvector", 5432), ("mariadb", 3306), ("mysql", 3306), ("valkey", 6379),
                  ("keydb", 6379), ("redis", 6379), ("memcached", 11211), ("mssql", 1433), ("azure-sql-edge", 1433),
                  ("openldap", 389), ("solr", 8983))


def default_port(image_base: str) -> Optional[int]:
    return next((port for key, port in _DEFAULT_PORTS if key in image_base), None)


def _is_infra_image(image_base: str) -> bool:
    """Return True if image_base names an infra service and not a management UI or exporter."""
    if not any(k in image_base for k in INFRA_KEYWORDS):
        return False
    tokens = re.split(r"[-_.]", image_base)
    if any(t in _TOOL_IMAGE_TOKENS for t in tokens):
        return False
    if any(sub in image_base for sub in _TOOL_IMAGE_SUBSTRINGS):
        return False
    return True


# Fix #271: a compose service gated behind a test-only profile (`profiles: [test]`) is not part of the normal stack:
# `docker compose up` skips it. It was still started as a sidecar (ElixirTeSS/TeSS: `test-db`, a second postgres on the
# same in-pod port 5432 with the role `tess-test`) and its credentials leaked into the app env (DB_USER=tess-test), so
# the app logged in to the real db as a role that does not exist there -> HTTP 500.
_TEST_PROFILES = frozenset({"test", "tests", "testing", "ci", "e2e", "spec"})


def is_test_only_profile(svc: dict) -> bool:
    """True when every compose profile of the service is a test profile (services without profiles never match)."""
    profiles = svc.get("profiles")
    return isinstance(profiles, list) and bool(profiles) and all(str(p).lower() in _TEST_PROFILES for p in profiles)


# Fix #282: a project may keep its only compose file outside the root (deploy/compose.dev.yml, docker/dev.yml ...). Reason:
# the root scan found nothing, so the database the app's .env.example points at was never started. Rule (only when the
# root has NO compose file): exactly ONE file whose name contains "dev" in a conventional deploy directory, and it defines
# a postgres/mysql/redis service -> it is read like a root compose file. Several candidates -> behaviour stays unchanged.
# Fix #904a: `ops/` is just as conventional (opennavo/OpenNavo `ops/docker-compose.dev.yml`: postgres, redis, minio, all `build:`
# from a repo folder); without it the dev infrastructure was never seen and the app got no database. `deploy/dev` is NOT added:
# shipkeep's `deploy/dev/compose.yml` is opened by its own script (#660, tests/test_script_compose_fix660.py fails with it).
DEV_COMPOSE_DIRS = ("deploy", "docker", "deployment", "ops")
_DEV_DB_KEYWORDS = ("postgres", "mysql", "mariadb", "redis")


# Fix #486: the only compose file is often named after its job (marinasundstrom/YourBrand `docker-compose.deps.yml`, booklore
# `dev.docker-compose.yml`) or kept in a folder of its own (gratis-gis `infra/`, go-ldap-admin `docs/docker-compose/`). Only when
# the root has no standard file and #282/#358 found nothing; exactly ONE such file with an infrastructure service is used.
# prod / test / override files and example folders are not candidates.
_ROLE = r"(?:deps|dependencies|infra|infrastructure|services|db|database|dev|development|local)"
_ROLE_COMPOSE = re.compile(rf"(?:docker-)?compose[.-]{_ROLE}\.ya?ml|{_ROLE}[.-](?:docker-)?compose\.ya?ml", re.I)
_INFRA_DIRS = ("infra", "infrastructure", ".docker", "compose", "docker-compose", "docs/docker-compose", "docs/docker", "docker/dev",
               "docker/local", "local", "dev", "devops", "ops")


def _role_compose(repo_dir: Path) -> Optional[Path]:
    root = [f for f in repo_dir.iterdir() if f.is_file() and _ROLE_COMPOSE.fullmatch(f.name)] if repo_dir.is_dir() else []
    nested = [f for d in _INFRA_DIRS for name in COMPOSE_FILES if (f := repo_dir / d / name).is_file()]
    for tier in (root, nested):
        found = [f for f in tier if _defines_db(f, INFRA_KEYWORDS)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


# Fix #442: (a) root compose files named per variant (`compose.mysql.yml` + `compose.tidb.yml`) and (b) a database service that
# is only `build:` (its Dockerfile is `FROM mariadb:latest` plus tweaks) were both invisible, so the app had no database
# (katayama8000/axum-ddd-rust). (a) counts only when the root has no standard compose file and exactly ONE variant defines a
# database; (b) the Dockerfile's final FROM image is used when it is an infra image (repo tweaks on top are not applied).
_VARIANT_COMPOSE = re.compile(r"^(?:docker-)?compose[.-]([\w-]+)\.ya?ml$")
# Fix #646: `integration` de bir test yigini adidir (durable-workflow/waterline `docker-compose.integration.yml`: "Docker Compose for
# the Waterline service integration test", MYSQL_DATABASE durable_workflow); uygulamanin kendi ayari (testbench.yaml DB_CONNECTION
# sqlite) baska bir sey soyluyor, o dosyadaki mysql'e yonlendirmek `could not find driver (Connection: mysql, Host: mysql)` verdi.
_VARIANT_SKIP = re.compile(r"(?:^|[-_.])(?:test|tests|ci|e2e|integration|prod|production|staging|override)(?:[-_.]|$)")
_FROM_LINE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)", re.IGNORECASE | re.MULTILINE)
_FROM_STAGE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.IGNORECASE | re.MULTILINE)


def _compose_root(base: Path) -> Path:
    """Fix #904a: the repo folder a nested compose file belongs to (`<root>/ops`, `<root>/deploy/dev` ...); `base` itself otherwise."""
    posix = base.as_posix()
    for d in sorted((*DEV_COMPOSE_DIRS, *_INFRA_DIRS), key=len, reverse=True):
        if posix.endswith("/" + d):
            return Path(posix[: -len(d) - 1])
    return base


def _stage_image(text: str, target: Optional[str]) -> Optional[str]:
    """Final FROM image; with a multi-stage `target:` the image of THAT stage (`FROM postgres:18 AS postgres`)."""
    stages = _FROM_STAGE.findall(text)
    if not target:
        return stages[-1][0] if stages else None
    return next((img for img, alias in stages if alias.lower() == target.lower()), None)


def service_image(svc: dict, base: Path) -> Optional[str]:
    """The service's `image:`; for a `build:`-only service the final FROM of its Dockerfile when that is an infra image.

    Fix #904a: with a multi-stage `build.target` the image of THAT stage decides (opennavo/OpenNavo `image: opennavo-postgres:dev`,
    `target: postgres`, Dockerfile `FROM postgres:18 AS postgres`; the file's last stage is the app). The tag in `image:` is only the
    name of what `build:` makes, the stage's base is what runs as the sidecar. Without `target:` nothing changes."""
    named = svc.get("image") if isinstance(svc.get("image"), str) else None
    build = svc.get("build")
    target = build.get("target") if isinstance(build, dict) else None
    if named and not (isinstance(target, str) and target):
        return named
    context = build.get("context", ".") if isinstance(build, dict) else build
    dockerfile = build.get("dockerfile", "Dockerfile") if isinstance(build, dict) else "Dockerfile"
    if not isinstance(context, str) or not isinstance(dockerfile, str) or not (target is None or isinstance(target, str)):
        return named
    try:
        path = (base / context / dockerfile).resolve()
        path.relative_to(_compose_root(base).resolve())  # `../apps/server` from `ops/` is still inside the repo
        found = _stage_image(path.read_text(encoding="utf-8", errors="ignore"), target or None)
    except (OSError, ValueError):
        return named
    return found if found and "$" not in found and _is_infra_image(_image_base(found)) else named


def _variant_compose(repo_dir: Path) -> Optional[Path]:
    try:
        names = sorted(p.name for p in repo_dir.iterdir() if p.is_file())
    except OSError:
        return None
    hits = [repo_dir / n for n in names if (m := _VARIANT_COMPOSE.match(n)) and not _VARIANT_SKIP.search(m.group(1).lower())]
    hits = [p for p in hits if _defines_db(p)]
    return hits[0] if len(hits) == 1 else None


def _defines_db(path: Path, keywords: tuple = _DEV_DB_KEYWORDS) -> bool:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except (yaml.YAMLError, OSError):
        return False
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict):
        return False
    for svc in services.values():
        image = service_image(svc, path.parent) if isinstance(svc, dict) else None
        if image:
            base = _image_base(image)
            if any(k in base for k in keywords) and _is_infra_image(base):
                return True
    return False


def dev_compose(repo_dir: Path) -> Optional[Path]:
    """The single, unambiguous non-root dev compose file defining a postgres/mysql/redis service, else None.

    Fix #358: when that finds nothing (rim-platform/rim-server: `deploy/compose.dev.yml` is only a build overlay with no
    database; the postgres service is in the base `deploy/compose.yml`), exactly ONE base compose file (a COMPOSE_FILES
    name) in the same conventional directories that defines a database is used instead. Zero or several -> None."""
    if any((repo_dir / f).exists() for f in COMPOSE_FILES):
        return None
    if variant := _variant_compose(repo_dir):  # Fix #442
        return variant
    found, base = [], []
    for d in DEV_COMPOSE_DIRS:
        folder = repo_dir / d
        if folder.is_dir():
            yamls = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in (".yml", ".yaml")]
            found += [f for f in yamls if "dev" in f.name.lower()]
            base += [f for f in yamls if f.name in COMPOSE_FILES]
    if len(found) == 1 and _defines_db(found[0]):
        return found[0]
    db_base = [f for f in base if _defines_db(f)]
    if db_base:
        return db_base[0] if len(db_base) == 1 else None
    from backend.services.module_env import module_compose  # Fix #425: `<maven modulu>.env` dosyalarinin yanindaki compose
    return _role_compose(repo_dir) or module_compose(repo_dir)


def _nested_compose(repo_dir: Path) -> Optional[Path]:
    """Fix #358: the non-root BASE compose file (a COMPOSE_FILES name) dev_compose() picked when the root has none, else
    None. A Fix #282 `*dev*` file is not returned, so those repos behave exactly as before."""
    found = dev_compose(repo_dir)
    if found is None:
        return None
    return found if found.name in COMPOSE_FILES or found.parent == repo_dir else None  # Fix #486: root role file


MAX_EXTENDS_DEPTH = 5


def _load_compose(path: Path, repo_dir: Path) -> dict:
    """The compose file with every service's `extends:` merged in; {} when unreadable.

    Fix #464: letsrevel/revel-backend (`postgres: {extends: {service: postgres, file: docker-compose-base.yml}}`) and
    code4romania/redirectioneaza keep `image:`/`environment:`/`ports:` in a base file. The services had no `image` here, so
    postgres and redis were never started. Only files inside the repo are followed, cycles end at MAX_EXTENDS_DEPTH."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) or {}
    except (yaml.YAMLError, OSError):
        return {}
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict):
        return data if isinstance(data, dict) else {}
    merged = {n: _extended(n, services, path, repo_dir, 0) if isinstance(s, dict) else s for n, s in services.items()}
    from backend.services import compose_companion  # Fix #626: README opens a second compose file together with this one
    return {**data, "services": {**compose_companion.infra_services(repo_dir, path, merged), **merged}}


def _env_map(env) -> dict:
    if isinstance(env, list):
        return dict(str(e).split("=", 1) if "=" in str(e) else (str(e), None) for e in env)
    return env if isinstance(env, dict) else {}


def _as_list(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _extended(name: str, services: dict, path: Path, repo_dir: Path, depth: int) -> dict:
    svc = services.get(name)
    if not isinstance(svc, dict):
        return {}
    ext = svc.get("extends")
    if not ext or depth >= MAX_EXTENDS_DEPTH:
        return svc
    ext = {"service": ext} if isinstance(ext, str) else ext if isinstance(ext, dict) else {}
    base_path, base_services = path, services
    if isinstance(ext.get("file"), str):
        try:
            base_path = (path.parent / ext["file"]).resolve()
            base_path.relative_to(repo_dir.resolve())
            data = yaml.safe_load(base_path.read_text(encoding="utf-8", errors="ignore")) or {}
        except (yaml.YAMLError, OSError, ValueError):
            return svc
        base_services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(base_services, dict):
        return svc
    base = _extended(str(ext.get("service")), base_services, base_path, repo_dir, depth + 1)
    own = {k: v for k, v in svc.items() if k != "extends"}
    out = {**{k: v for k, v in base.items() if k not in ("extends", "profiles", "depends_on")}, **own}
    if "environment" in base and "environment" in own:
        out["environment"] = {**_env_map(base["environment"]), **_env_map(own["environment"])}
    for key in ("ports", "env_file"):
        if key in base and key in own:
            out[key] = _as_list(base[key]) + _as_list(own[key])
    return out


def _compose_services(repo_dir: Path) -> list[tuple[str, dict, str]]:
    """Return (service_name, service_dict, image_base) from the first compose file, or [] on missing/invalid YAML."""
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None) or dev_compose(repo_dir)
    if not compose:
        return []
    services = _load_compose(compose, repo_dir).get("services")  # Fix #464
    if not isinstance(services, dict):
        return []
    return [
        (str(name), {**svc, "image": image}, _image_base(image))
        for name, svc in services.items()
        if isinstance(svc, dict) and not is_test_only_profile(svc)  # Fix #271
        and (image := service_image(svc, compose.parent))  # Fix #442
    ]


def skipped_tool_services(repo_dir: Path) -> list[str]:
    """Compose service names matching INFRA_KEYWORDS that Fix #90 skips as management UIs/exporters."""
    return [
        name
        for name, _svc, image_base in _compose_services(repo_dir)
        if any(k in image_base for k in INFRA_KEYWORDS) and not _is_infra_image(image_base)
    ]


def _without_test_twins(services: list[dict], app_env: dict[str, str]) -> list[dict]:
    """Fix #482: all sidecars share one network namespace, so `db` and `db-test` cannot both listen on 5432. The one named as a
    test service is left out when another service needs the same container port; a lone one, or one the app itself points at, stays."""
    def is_test(svc: dict) -> bool:
        used = any(compose_details.points_at(v, [svc["name"], *svc.get("aliases", [])]) for v in app_env.values())
        return not used and bool(_TEST_PROFILES & set(re.split(r"[-_.]", svc["name"].lower())))

    taken = {cont for s in services if not is_test(s) for _, cont in _pairs(s)}
    return [s for s in services if not (is_test(s) and taken & {cont for _, cont in _pairs(s)})]


def _compose_dir(repo_dir: Path) -> Path:
    found = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None) or dev_compose(repo_dir)
    return found.parent if found else repo_dir


def _resolved_port(entry, variables: dict[str, str]):
    """Fix #485: `${REDIS_PORT-6379}:${REDIS_PORT-6379}` / `${DB_PORT:-5433}:5432` are resolved before they are read (the first
    form gave no port at all, the second lost the host side); an unresolvable entry is read as before."""
    if not isinstance(entry, str) or "$" not in entry:
        return entry
    return resolve_vars(entry, variables) or entry


def infra_services(repo_dir: Path) -> list[dict]:
    """Infra services from the first compose file found: name, image, env, command, container ports."""
    out = []
    listed = _compose_services(repo_dir)
    for name, svc, image_base in listed:
        if not _is_infra_image(image_base):
            continue
        env = svc.get("environment") or {}
        if isinstance(env, dict):
            env = [f"{k}={'' if v is None else v}" for k, v in env.items()]
        variables = compose_variables(repo_dir)
        port_pairs = [pair for p in svc.get("ports") or [] if (pair := _port_pair(_resolved_port(p, variables)))]
        if not port_pairs and (dp := default_port(image_base)):  # Fix #236
            port_pairs = [(dp, dp)]
        entrypoint = compose_details.words(svc.get("entrypoint"), variables)  # Fix #483
        env = [r.replace("$$", "$") for e in env if (r := resolve_vars(str(e), variables)) is not None]  # Fix #235; unresolved ${VAR} dropped
        files = compose_details.repo_files(repo_dir, _compose_dir(repo_dir), svc, variables)  # Fix #484
        env = _without_missing_files(env, {target for _, target in files})  # Fix #573
        app_env = compose_app_env(repo_dir)
        names = [name, *compose_details.aliases(name, svc)]
        # Fix #481: the app container is given a full login for THIS service, so its own config file does not decide it
        declared = any(compose_details.points_at(v, names) and compose_details.carries_login(v)
                       for k, v in app_env.items() if not _CONN_KEY.search(k))
        env_272 = env if declared else _follow_config_root_password(repo_dir, image_base, env, app_env)  # Fix #272
        if env_272 == env and not declared:  # Fix #333: only when #272 found no config-file root login
            env = _follow_repo_dev_login(repo_dir, image_base, name, env, app_env)
        else:
            env = env_272
        if not declared:
            from backend.services import undeclared_db_login  # Fix #777
            env = undeclared_db_login.follow(repo_dir, name, svc, _dev_kind(image_base), env, [_dev_kind(b) for _, _, b in listed])
        auth_defaults = _default_auth_env(image_base, env)  # after the ${ filter: a dropped ${PASS} counts as unset
        entry = {
            "name": name,
            "image": official_image(svc, image_base),  # Fix #234
            "env": env + auth_defaults,
            "auth_defaults": auth_defaults,
            "command": entrypoint[1:] + compose_details.words(svc.get("command"), variables),  # Fix #349, #483
            "ports": [h for h, _ in port_pairs],  # host side (kept for callers that only need host ports)
            "port_pairs": port_pairs,              # (host, container): container side is where the service listens
        }
        if entrypoint:
            entry["entrypoint"] = entrypoint[0]
        if entry["image"] == svc["image"] and (build := compose_details.build_plan(  # Fix #490; #234 already swapped the rest
                repo_dir, _compose_dir(repo_dir), svc, lambda img: _is_infra_image(_image_base(img)))):
            entry["build"] = build
        elif entry["image"] == svc["image"] and local_build_only(svc, image_base):  # Fix #936
            entry["local_build_only"] = True
        if len(names) > 1:
            entry["aliases"] = names[1:]
        if files:
            entry["files"] = files
        if dev_compose(repo_dir) and (url := _dev_database_url(repo_dir, image_base, env, port_pairs)):  # Fix #282
            entry["app_env"] = {"DATABASE_URL": url}
        out.append(entry)
    out = _without_test_twins(out, compose_app_env(repo_dir))
    if not any(k in s["image"] for s in out for k in ("postgres", "postgis", "pgvector")):  # Fix #252
        from backend.services import rails_pg_sidecar
        if pg := rails_pg_sidecar.service(repo_dir):
            out.append(pg)
        from backend.services import django_pg_sidecar  # Fix #302: Django ayarlari sabit yerel PostgreSQL varsayilanlari veriyor
        if not any(k in s["image"] for s in out for k in ("postgres", "postgis", "pgvector")) and (pg := django_pg_sidecar.service(repo_dir)):
            out.append(pg)
    from backend.services import rack_kv_sidecar  # Fix #288: Rack uygulamasi kaynakta Redis/Memcached istemcisi kuruyor
    out.extend(rack_kv_sidecar.filter_new(rack_kv_sidecar.services(repo_dir), out))
    from backend.services import rack_db_sidecar  # Fix #447: Rack uygulamasinin config/db.yml ornegi yerel MySQL/PostgreSQL bildiriyor
    if not any(k in s["image"] for s in out for k in ("mysql", "mariadb", "postgres")) and (db := rack_db_sidecar.service(repo_dir)):
        out.append(db)
    from backend.services import mongo_sidecar  # Fix #312: Node uygulamasi yerel MongoDB bekliyor, compose mongo kurmuyor
    if mongo := mongo_sidecar.service(repo_dir, out):
        out.append(mongo)
    from backend.services import laravel_db_sidecar  # Fix #493: DB_CONNECTION yazmayan Laravel .env.example
    out.extend(laravel_db_sidecar.services(repo_dir, out))
    from backend.services import env_loopback_sidecar  # Fix #363: compose'suz depoda .env yerel loopback Postgres/Redis bildiriyor
    out.extend(env_loopback_sidecar.services(repo_dir, out))
    from backend.services import config_loopback_sidecar  # Fix #487: ayni durum, ama adres ayar dosyasinda (configs/config.dev.yaml)
    out.extend(config_loopback_sidecar.services(repo_dir, out))
    from backend.services import spring_loopback_sidecar  # Fix #812: adres Spring Boot ayar dosyasinda (jdbc:postgresql://localhost/..)
    out.extend(spring_loopback_sidecar.services(repo_dir, out))
    from backend.services import undefined_host_sidecar  # Fix #491: veritabani adi compose'ta yok, yazarin harici aginda
    out.extend(undefined_host_sidecar.services(repo_dir, out))
    from backend.services import go_getenv_sidecar  # Fix #492: giris yalniz os.Getenv("DB_HOST") ... ile okunuyor, deger yok
    out.extend(go_getenv_sidecar.services(repo_dir, out))
    from backend.services import django_mysql_sidecar  # Fix #647: Django MySQL ayarlari ortamdan okunuyor, sablon yer tutucu veriyor
    out.extend(django_mysql_sidecar.services(repo_dir, out))
    if not out and not env_loopback_sidecar.has_compose(repo_dir):  # Fix #428: compose'suz .NET Aspire deposu
        from backend.services import aspire_apphost
        out.extend(aspire_apphost.services(repo_dir))
    return out


def infra_for(svc_dir: Path, repo_dir: Path) -> list[dict]:
    """`_infra_for`; Fix #851: a repo that installs the `vector` extension gets the postgres image that has it."""
    from backend.services import pgvector_image
    return pgvector_image.follow(repo_dir, _infra_for(svc_dir, repo_dir))


def _infra_for(svc_dir: Path, repo_dir: Path) -> list[dict]:
    """Services for the app in `svc_dir`: its own folder's, else the repo root's.

    Fix #617 (vulnwatch/sentinel): `backend/.env` alone yielded a guessed redis (#363), so the root compose with the real
    postgres was never read. A guess from an .env gives way to the root's declared services; what the root lacks is kept."""
    own = infra_services(svc_dir)
    if svc_dir.resolve() == repo_dir.resolve():
        from backend.services import ws_redis_sidecar  # Fix #871: Redis istemcisi arka uc uyesinde, env ornegi uyede
        return own + ws_redis_sidecar.services(repo_dir, own)
    if not all(s.get("env_loopback") for s in own):
        return own
    root = infra_services(repo_dir)
    taken = {cont for s in root for _, cont in _pairs(s)}
    return root + [s for s in own if not {cont for _, cont in _pairs(s)} & taken]


_DB_SCHEMES = {"postgres": ("postgres", "postgresql"), "mysql": ("mysql", "mysql2"), "mariadb": ("mysql", "mysql2")}
_DB_USER_KEYS = {"postgres": ("POSTGRES_USER", "POSTGRES_PASSWORD"), "mysql": ("MYSQL_USER", "MYSQL_PASSWORD"),
                 "mariadb": ("MARIADB_USER", "MARIADB_PASSWORD")}


def _dev_database_url(repo_dir: Path, image_base: str, env: list[str], port_pairs: list[tuple[int, int]]) -> Optional[str]:
    """Fix #282: .env.example DATABASE_URL with host/port moved to the pod's service (127.0.0.1:<container port>).

    User and password come only from the compose service's own (local, disposable) env; without them the URL's own
    credentials stay. Nothing is invented; None when there is no matching URL or port."""
    kind = next((k for k in _DB_SCHEMES if k in image_base), None)
    url = read_dotenv(repo_dir / ".env.example").get("DATABASE_URL")
    if not kind or not url or not port_pairs:
        return None
    m = re.fullmatch(r"([A-Za-z][\w+.-]*)://(?:([^:@/]*)(?::([^@/]*))?@)?(?:\[[^\]]*\]|[^:/?#]*)(?::\d+)?(.*)", url)
    if not m or m.group(1).lower() not in _DB_SCHEMES[kind]:
        return None
    given = dict(e.split("=", 1) for e in env if "=" in e)
    ukey, pkey = _DB_USER_KEYS[kind]
    user, password = given.get(ukey) or m.group(2), given.get(pkey) or m.group(3)
    if kind == "postgres" and not given.get(ukey) and not m.group(2):
        user = "postgres"
    creds = ""
    if user:
        creds = user + (f":{password}" if password else "") + "@"
    return f"{m.group(1)}://{creds}{LOOPBACK}:{port_pairs[0][1]}{m.group(4)}"


# Fix #272: some apps read their database login from a config FILE that wins over environment variables (liaotxcn/Weave:
# config/config.yaml, created from the example by Fix #129, says root / "123456" @ localhost; config.go applies the file
# AFTER os.Getenv, so the compose DB_USERNAME/DB_PASSWORD forwarded by Fix #237 were ignored) while the compose mysql
# sidecar has another root password -> "Access denied for user 'root'@'::1'". When that file names the MySQL/MariaDB root
# account on the local host, the sidecar's root password follows the file (local, loopback-only pod; nothing is invented:
# the value is the one the repo's own config states). Skipped when the compose app service itself logs in as root.
_CONFIG_FILES = ("config/config.yaml", "config/config.yml", "configs/config.yaml", "configs/config.yml",  # Fix #295: configs/
                 "config.yaml", "config.yml")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", ""})
# Fix #295: same idea for a go-sql-driver DSN (`root:PASS@tcp(127.0.0.1:3306)/db?...`) in the config file (hhandhuan/ku-bbs:
# configs/config.yaml mysql.dsn = "root:@tcp(127.0.0.1:3306)/kubbsv2": root with an EMPTY password, while the compose sidecar
# demanded MYSQL_ROOT_PASSWORD -> "Access denied for user 'root'@'127.0.0.1' (using password: NO)").
_ROOT_DSN = re.compile(r"^root(?::([^@]*))?@tcp\(\[?(localhost|127\.0\.0\.1|::1)\]?(?::3306)?\)/(\w*)")


def _config_root_dsn(data) -> Optional[tuple[str, Optional[str]]]:
    """Fix #295: (password, database) of a `dsn:` string under a mysql/database section that logs in as local root, else None.
    The password may be empty (root without password)."""
    if not isinstance(data, dict):
        return None
    for key in ("mysql", "database", "db"):
        sect = data.get(key)
        dsn = sect.get("dsn") if isinstance(sect, dict) else None
        m = _ROOT_DSN.match(dsn.strip()) if isinstance(dsn, str) else None
        if m:
            return m.group(1) or "", (m.group(3) or None)
    return None


def config_root_login(repo_dir: Path) -> Optional[tuple[str, Optional[str]]]:
    """(password, database name) when the app config file `database:` section logs in to local MySQL as root, else None."""
    for rel in _CONFIG_FILES:
        f = repo_dir / rel
        if not f.is_file():
            continue
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8", errors="ignore"))
        except (yaml.YAMLError, OSError):
            continue
        dsn = _config_root_dsn(data)  # Fix #295
        if dsn is not None:
            return dsn
        db = data.get("database") if isinstance(data, dict) else None
        if not isinstance(db, dict):
            continue
        host = str(db.get("host") or "").strip().lower()
        pw = db.get("password")
        port = db.get("port")
        if (str(db.get("username") or db.get("user") or "") != "root" or host not in _LOCAL_HOSTS
                or str(db.get("driver") or "mysql").lower() not in ("mysql", "mariadb")
                or str(port or 3306) != "3306" or not isinstance(pw, (str, int)) or not str(pw).strip()):
            continue
        name = db.get("dbname") or db.get("database") or db.get("name")
        return str(pw), (str(name) if isinstance(name, str) and re.fullmatch(r"\w+", name) else None)
    return None


def _follow_config_root_password(repo_dir: Path, image_base: str, env: list[str], app_env: dict[str, str]) -> list[str]:
    """MySQL/MariaDB sidecar env with the root password of the app's config file (see Fix #272); else `env` unchanged."""
    if "mariadb" in image_base:
        root_key, drop = "MARIADB_ROOT_PASSWORD", _MARIADB_AUTH_KEYS + _MYSQL_AUTH_KEYS
    elif "mysql" in image_base:
        root_key, drop = "MYSQL_ROOT_PASSWORD", _MYSQL_AUTH_KEYS
    else:
        return env
    login = config_root_login(repo_dir)
    if login is None or any(app_env.get(k) == "root" for k in ("DB_USER", "DB_USERNAME", "DATABASE_USERNAME", "MYSQL_USER")):
        return env
    password, dbname = login
    out = [e for e in env if str(e).split("=", 1)[0].strip() not in drop]
    if password:  # Fix #295: an empty config password leaves the root auth keys out; _default_auth_env adds ALLOW_EMPTY
        out.append(f"{root_key}={password}")
    prefix = root_key.split("_")[0]
    if dbname and not any(str(e).startswith(f"{prefix}_DATABASE=") for e in out):
        out.append(f"{prefix}_DATABASE={dbname}")
    return out


# Fix #333: the repo's own local-development settings may name the DB login the app uses (go-eagle/eagle: compose db has
# MYSQL_ROOT_PASSWORD=root, config/local/database.yaml says root / 123456 / eagle -> "Access denied for user 'root'").
# Sources, first complete one wins: compose app-service env (what the app container is given), the config files
# `config/<env>/database.yaml`, then .env.example/.env.sample. Only literal values written in the repo are used, only for a
# local host (loopback or the DB service's own compose name), only short disposable-looking values; remote hosts,
# `${VAR}` leftovers, empty passwords and long token-like secrets are ignored. Without a declaration the env is unchanged.
_DEV_ENV_FILES = (".env.example", ".env.sample", ".env.template")
_DEV_PREFIX = {"mysql": ("DB", "DATABASE", "MYSQL"), "mariadb": ("DB", "DATABASE", "MARIADB"),
               "postgres": ("DB", "DATABASE", "POSTGRES", "PG"), "mongo": ("DB", "DATABASE", "MONGO")}
_DEV_PORT = {"mysql": 3306, "mariadb": 3306, "postgres": 5432, "mongo": 27017}
_DEV_PREFERRED_DIRS = ("local", "dev", "development")
_DEV_USER_RE, _DEV_NAME_RE = re.compile(r"[A-Za-z_][\w.-]{0,31}"), re.compile(r"\w{1,64}")
_DEV_PASS_RE = re.compile(r"[^\s'\"`$\\{}]{1,24}")


def _dev_kind(image_base: str) -> Optional[str]:
    return next((k for k, keys in (("mariadb", ("mariadb",)), ("mysql", ("mysql",)), ("mongo", ("mongo",)),
                                   ("postgres", ("postgres", "postgis", "pgvector"))) if any(x in image_base for x in keys)), None)


def _dev_local_host(host: str, service: str) -> bool:
    host = host.strip().lower()
    if host.startswith("["):
        host = host.strip("[]")
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host in _LOCAL_HOSTS or host == "0.0.0.0" or host == service.lower()


def _dev_login(user, password, name, host, service: str) -> Optional[tuple[str, str, Optional[str]]]:
    """(user, password, database) when the declared values are literal, local and disposable-looking, else None."""
    user, password = str(user or "").strip(), str(password if password is not None else "").strip()
    name = str(name).strip() if name not in (None, "") else None
    if not _DEV_USER_RE.fullmatch(user) or not _DEV_PASS_RE.fullmatch(password):
        return None
    if name is not None and not _DEV_NAME_RE.fullmatch(name):
        name = None
    if host not in (None, "") and not _dev_local_host(str(host), service):
        return None
    return user, password, name


def _dev_env_login(values: dict[str, str], kind: str, service: str) -> Optional[tuple[str, str, Optional[str]]]:
    def pick(suffixes):
        for suf in suffixes:
            for pre in _DEV_PREFIX[kind]:
                key = f"{pre}_{suf}" if pre != "PG" else f"PG{suf}"
                if values.get(key):
                    return values[key]
        return None
    port = pick(("PORT",))
    if port and port != str(_DEV_PORT[kind]):
        return None
    return _dev_login(pick(("USER", "USERNAME")), pick(("PASSWORD", "PASS")), pick(("NAME", "DATABASE", "DB")),
                      pick(("HOST", "ADDR")), service)


def _dev_file_login(data, kind: str, service: str, depth: int = 0) -> Optional[tuple[str, str, Optional[str]]]:
    """A config mapping (or a nested section of one) with username/password[/name/addr] keys, matched case-insensitively."""
    if not isinstance(data, dict) or depth > 3:
        return None
    low = {str(k).lower(): v for k, v in data.items() if not isinstance(v, (dict, list))}
    if ("username" in low or "user" in low) and "password" in low:
        driver = str(low.get("driver") or kind).lower()
        addr = str(low.get("addr") or low.get("host") or "")
        port = low.get("port") or (addr.rsplit(":", 1)[1] if addr.count(":") == 1 else None)
        wanted = {"mysql": ("mysql", "mariadb"), "mariadb": ("mysql", "mariadb"), "postgres": ("postgres", "postgresql", "pg"),
                  "mongo": ("mongo", "mongodb")}[kind]
        if driver in wanted and (not port or str(port) == str(_DEV_PORT[kind])):
            return _dev_login(low.get("username") or low.get("user"), low.get("password"),
                              low.get("name") or low.get("dbname") or low.get("database"), addr, service)
    for val in data.values():
        if (found := _dev_file_login(val, kind, service, depth + 1)):
            return found
    return None


def repo_dev_login(repo_dir: Path, image_base: str, service: str, app_env: dict[str, str]) -> Optional[tuple[str, str, Optional[str]]]:
    """(user, password, database) the repo's local dev configuration declares for this DB image, else None (Fix #333)."""
    kind = _dev_kind(image_base)
    if kind is None:
        return None
    if found := _dev_env_login(app_env, kind, service):
        return None if found[0] == "root" else found  # compose app logging in as root: the compose DB env stays (see #272)
    files: list[Path] = []
    for root in ("config", "configs"):
        base = repo_dir / root
        if base.is_dir():
            dirs = sorted((d for d in base.iterdir() if d.is_dir()),
                          key=lambda d: (d.name not in _DEV_PREFERRED_DIRS, d.name))
            files += [f for d in [base, *dirs] for ext in ("yaml", "yml") if (f := d / f"database.{ext}").is_file()]
    for f in files:
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8", errors="ignore"))
        except (yaml.YAMLError, OSError):
            continue
        if found := _dev_file_login(data, kind, service):
            return found
    if found := _dotnet_settings_login(repo_dir, kind, service):
        return found
    for name in _DEV_ENV_FILES:
        if found := _dev_env_login(read_dotenv(repo_dir / name), kind, service):
            return found
    return None


_CONN_KEYS = {"host": "host", "server": "host", "data source": "host", "address": "host", "addr": "host",
              "port": "port", "username": "user", "user id": "user", "userid": "user", "uid": "user", "user": "user",
              "password": "password", "pwd": "password", "database": "name", "initial catalog": "name"}


def _dotnet_settings_login(repo_dir: Path, kind: str, service: str) -> Optional[tuple[str, str, Optional[str]]]:
    """Fix #336: the `ConnectionStrings` of appsettings*.json (`Host=localhost;Port=5432;Database=x;Username=u;Password=p`)
    declare the local DB login a native .NET app uses; the sidecar follows it (extends #333). Postgres/MySQL/MariaDB only."""
    if kind == "mongo":
        return None
    stack = [(Path(repo_dir), 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            entries = sorted(cur.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if depth < 3 and e.name.lower() not in _DOTNET_SKIP_DIRS and not e.name.startswith("."):
                    stack.append((e, depth + 1))
            elif e.name in _DOTNET_SETTINGS:
                try:
                    data = json.loads(re.sub(r"(?m)^\s*//.*$", "", e.read_text(encoding="utf-8-sig", errors="replace")))
                except (OSError, ValueError):
                    continue
                conns = data.get("ConnectionStrings") if isinstance(data, dict) else None
                for val in (conns.values() if isinstance(conns, dict) else []):
                    if not isinstance(val, str):
                        continue
                    parts = {}
                    for item in val.split(";"):
                        k, _, v = item.partition("=")
                        if (key := _CONN_KEYS.get(k.strip().lower())) and key not in parts:
                            parts[key] = v.strip()
                    host = parts.get("host", "")
                    port = parts.get("port") or (host.rsplit(",", 1)[1] if host.count(",") == 1 else "")
                    host = host.split(",", 1)[0].removeprefix("tcp:")
                    if "host" not in parts or (port and port != str(_DEV_PORT[kind])):
                        continue
                    if (found := _dev_login(parts.get("user"), parts.get("password"), parts.get("name"), host, service)):
                        return found
    return None


def _follow_repo_dev_login(repo_dir: Path, image_base: str, service: str, env: list[str], app_env: dict[str, str]) -> list[str]:
    """Sidecar env with the DB user/password/name the repo's dev configuration declares (Fix #333); `env` unchanged if none."""
    login = repo_dev_login(repo_dir, image_base, service, app_env)
    kind = _dev_kind(image_base)
    if login is None or kind is None:
        return env
    user, password, dbname = login
    if kind in ("mysql", "mariadb"):
        pre = "MARIADB" if kind == "mariadb" else "MYSQL"
        if user == "root":
            want = {f"{pre}_ROOT_PASSWORD": password}
            drop = set(_MARIADB_AUTH_KEYS + _MYSQL_AUTH_KEYS)
        else:
            want, drop = {f"{pre}_USER": user, f"{pre}_PASSWORD": password}, set()
        if dbname:
            want[f"{pre}_DATABASE"] = dbname
    elif kind == "postgres":
        want = {"POSTGRES_USER": user, "POSTGRES_PASSWORD": password, **({"POSTGRES_DB": dbname} if dbname else {})}
        drop = set()
    else:
        want = {"MONGO_INITDB_ROOT_USERNAME": user, "MONGO_INITDB_ROOT_PASSWORD": password,
                **({"MONGO_INITDB_DATABASE": dbname} if dbname else {})}
        drop = set()
    have = {str(e).split("=", 1)[0].strip(): str(e).split("=", 1)[1] for e in env if "=" in str(e)}
    if all(have.get(k) == v for k, v in want.items()) and not (drop & set(have)):
        return env
    return [e for e in env if str(e).split("=", 1)[0].strip() not in set(want) | drop] + [f"{k}={v}" for k, v in want.items()]


def _port_pair(entry) -> Optional[tuple[int, int]]:
    """Compose `ports` entry -> (host, container): "5434:5432", "5432", "127.0.0.1:5434:5432/tcp", {published, target}."""
    if isinstance(entry, dict):
        target, published = str(entry.get("target", "")), str(entry.get("published", ""))
        cont = target if target.isdigit() else published
        host = published if published.isdigit() else cont
        return (int(host), int(cont)) if cont.isdigit() else None
    m = re.search(r"(?:(\d+):)?(\d+)(?:/\w+)?$", str(entry))
    if not m:
        return None
    cont = int(m.group(2))
    return (int(m.group(1) or cont), cont)


def _pairs(svc: dict) -> list[tuple[int, int]]:
    return svc.get("port_pairs") or [(p, p) for p in svc.get("ports", [])]


def _docker(args: list[str], timeout: float = DOCKER_SHORT_S) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["docker", *args], 124, "", f"timed out after {timeout:.0f}s")
    except OSError as exc:  # Fix #63: docker CLI yok (FileNotFoundError) -> çökmeden başarısız sonuç
        return subprocess.CompletedProcess(["docker", *args], 127, "", f"Docker bulunamadı (docker komutu PATH'te yok): {exc}")


def _built_image(name: str, build: dict, log: Optional[Callable[[str], None]]) -> Optional[str]:
    """Fix #490: the locally built database image (gratis-gis: postgis + pg_partman) as compose builds it; on failure its base."""
    tag = f"{name}:local"
    stage = ["--target", build["target"]] if build.get("target") else []
    if log:
        log(f"[SIDECAR] {name}: imaj depodaki Dockerfile'dan derleniyor")
    res = _docker(["build", "-t", tag, *stage, "-f", build["dockerfile"], build["context"]], timeout=DOCKER_BUILD_S)
    if res.returncode == 0:
        return tag
    base = build.get("base")
    if log:
        log(f"[SIDECAR] {name}: imaj derlenemedi, " + (f"taban imajı {base} kullanılıyor" if base else "servis atlandı")
            + f": {(res.stderr or '').strip()[-200:]}")
    return base


def _run_with_files(name: str, spec: list[str], files: list, log: Optional[Callable[[str], None]]) -> subprocess.CompletedProcess:
    """Fix #484: create -> copy the repo's own init/config files in -> start. A copy, never a bind mount of a host folder."""
    res = _docker(["create", *spec], timeout=DOCKER_RUN_S)
    if res.returncode != 0:
        return res
    env = dict(spec[i + 1].split("=", 1) for i, arg in enumerate(spec[:-1]) if arg == "-e" and "=" in spec[i + 1])
    try:
        done = subprocess.run(["docker", "cp", "-", f"{name}:/"], input=compose_details.tar_bytes(files, env), capture_output=True,
                              check=False, timeout=DOCKER_SHORT_S)
        error = done.stderr.decode("utf-8", "replace").strip() if done.returncode else ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    if log:
        log(f"[SIDECAR] {name}: repo'daki {len(files)} başlangıç/ayar dosyası kapsayıcıya "
            + (f"kopyalanamadı: {error[:200]}" if error else "kopyalandı"))
    return _docker(["start", name], timeout=DOCKER_RUN_S)


def _wait_port(port: int, deadline: float) -> bool:
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(1)
    return False


def _wait_in_pod(pod: str, port: int, deadline: float) -> bool:
    """Probe the container port from inside the pod network namespace. A host-side connect is not proof: the
    Docker Desktop port proxy accepts connections on a published port even when nothing listens behind it, and
    DB servers (postgres, redis, mysql<8 banner aside) send nothing until the client speaks, so a byte read fails."""
    deadline = max(deadline, time.time() + READY_FLOOR_S)
    while time.time() < deadline:
        if _docker(["exec", pod, "nc", "-z", "-w", "1", "127.0.0.1", str(port)], timeout=10).returncode == 0:
            return True
        time.sleep(1)
    return False


def _wait_log(name: str, marker: str, deadline: float) -> bool:
    deadline = max(deadline, time.time() + READY_FLOOR_S)
    while time.time() < deadline:
        res = _docker(["logs", name], timeout=10)
        if marker in res.stdout + res.stderr:
            return True
        time.sleep(1)
    return False


def _assign_host_ports(wanted: list[tuple[int, int]], force_new: bool, log: Optional[Callable[[str], None]]) -> dict[int, int]:
    """wanted host port -> port to publish. Caller holds _PORT_LOCK. The wanted port is kept when free (single job:
    unchanged); a taken one (or one reserved by a concurrent pod) is replaced by a free loopback port."""
    out: dict[int, int] = {}
    for host in dict.fromkeys(h for h, _ in wanted):
        if not force_new and host not in _RESERVED_HOST_PORTS and not _wait_port(host, time.time() + 1):
            out[host] = host
        else:
            out[host] = _free_host_port(exclude=set(out.values()))
            if log:
                log(f"[SIDECAR] host port :{host} busy; publishing on :{out[host]} instead")
        _RESERVED_HOST_PORTS.add(out[host])
    return out


def _release_ports(ports) -> None:
    for p in list(ports):
        _RESERVED_HOST_PORTS.discard(p)


def _free_host_port(exclude: set[int]) -> int:
    """A currently unused loopback port picked by the OS (never one reserved by another pod)."""
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((LOOPBACK, 0))
            port = sock.getsockname()[1]
        if port not in _RESERVED_HOST_PORTS and port not in exclude:
            return port
    raise RuntimeError("no free loopback port")


def empty_mongo_url_env(declared: dict[str, str], containers: list[str]) -> dict[str, str]:
    """Fix #367: a natively-run Node app whose `.env` leaves `MONGO*_URL=` EMPTY falls back to an in-memory mongod (it
    downloads a binary and never opens its port in time) while the pod's mongo sidecar sits unused: `app_env` only reaches
    containerized apps (`join_pod`). Returns the sidecar URI for exactly those empty keys; no pod / no empty key -> {}."""
    out: dict[str, str] = {}
    for c in containers:
        out.update({k: v for k, v in _POD_NATIVE_MONGO_ENV.get(c, {}).items() if declared.get(k) == ""})
    return {**out, **remap_env(out, port_overrides(containers))} if out else {}


def has_native_mongo_pod(containers: list[str]) -> bool:
    return any(c in _POD_NATIVE_MONGO_ENV for c in containers)


def has_env_loopback_pod(containers: list[str]) -> bool:    return any(c in _ENV_LOOPBACK_PODS for c in containers)


_PORTLESS = {"postgres": 5432, "postgresql": 5432, "redis": 6379}


def implicit_port_env(env: dict[str, str], moved: dict[int, int]) -> dict[str, str]:
    """Fix #363: `postgresql://u:p@localhost/db` / `redis://localhost` carry the scheme's DEFAULT port implicitly; when that
    sidecar port moved, the explicit new port is added (loopback hosts only; `remap_env` only handles explicit ports)."""
    out: dict[str, str] = {}
    for key, val in env.items():
        m = re.fullmatch(r"([A-Za-z]+)://((?:[^@/]*@)?(?:localhost|127\.0\.0\.1|\[::1\]))(/.*|\?.*)?", str(val).strip().strip("\"'"))
        if m and (dp := _PORTLESS.get(m.group(1).lower())) in moved:
            out[key] = f"{m.group(1)}://{m.group(2)}:{moved[dp]}{m.group(3) or ''}"
    return out


def forget_pod(container: str) -> None:
    """Release the host ports of a pod once it is removed (called when its containers are removed)."""
    _ENV_LOOPBACK_PODS.discard(container)
    _POD_NATIVE_MONGO_ENV.pop(container, None)
    with _PORT_LOCK:
        for port in _POD_PORT_MAPS.pop(container, {}).values():
            _RESERVED_HOST_PORTS.discard(port)


def port_overrides(containers: list[str]) -> dict[int, int]:
    """{wanted host port: used host port} for the pods among `containers` (only ports that were moved)."""
    merged: dict[int, int] = {}
    for name in containers:
        merged.update(_POD_PORT_MAPS.get(name, {}))
    return merged


def remap_env(env: dict[str, str], moved: dict[int, int]) -> dict[str, str]:
    """Env entries that point at a moved sidecar port, rewritten: `3306` or a loopback `host:3306` form."""
    out: dict[str, str] = {}
    if not moved:
        return out
    loop = re.compile(r"((?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):)(\d+)")
    for key, val in env.items():
        text = str(val).strip()
        if text.isdigit() and int(text) in moved:
            out[key] = str(moved[int(text)])
            continue
        new = loop.sub(lambda m: m.group(1) + str(moved.get(int(m.group(2)), m.group(2))), str(val))
        new = _dotnet_remap_connection(new, moved) or new  # Fix #860
        if new != val:
            out[key] = new
    return out


_DOTNET_SETTINGS = ("appsettings.json", "appsettings.Development.json")
_DOTNET_SKIP_DIRS = {"node_modules", ".git", "bin", "obj", "test", "tests", "docs"}
_LOCAL_HOST = r"(?:localhost|127\.0\.0\.1|\[::1\])"


def _dotnet_remap_connection(text: str, moved: dict[int, int]) -> Optional[str]:
    """`Host=localhost;Port=5432` / `Server=localhost,1433` / `Server=tcp:localhost,1433` with a moved port, rewritten; else None."""
    new = re.sub(rf"(?i)((?:host|server|data source|address|addr)\s*=\s*(?:tcp:)?{_LOCAL_HOST}\s*,\s*)(\d+)",
                 lambda m: m.group(1) + str(moved.get(int(m.group(2)), m.group(2))), text)
    if re.search(rf"(?i)(?:^|;)\s*(?:host|server)\s*=\s*{_LOCAL_HOST}\s*(?:;|$)", new):
        if re.search(r"(?i)(?:^|;)\s*port\s*=\s*\d+", new):
            new = re.sub(r"(?i)((?:^|;)\s*port\s*=\s*)(\d+)", lambda m: m.group(1) + str(moved.get(int(m.group(2)), m.group(2))), new)
        elif 5432 in moved and re.search(r"(?i)(?:^|;)\s*host\s*=", new):  # Npgsql: no Port= means 5432
            new = new.rstrip("; ") + f";Port={moved[5432]}"
    return new if new != text else None


def dotnet_connection_env(root: Path, moved: dict[int, int]) -> dict[str, str]:
    """Fix #325: a native .NET app reads `ConnectionStrings:<Name>` from appsettings*.json, which no env/.env remap touches. When
    a sidecar's host port moved (its default was busy) every loopback connection string pointing at the old port becomes the
    env override `ConnectionStrings__<Name>` (double underscore is .NET's config separator; the file stays unchanged and the
    value, which may hold a password, is never logged). Searched: appsettings.json/.Development.json at <=3 levels below root."""
    out: dict[str, str] = {}
    if not moved:
        return out
    stack = [(Path(root), 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            entries = sorted(cur.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if depth < 3 and e.name.lower() not in _DOTNET_SKIP_DIRS and not e.name.startswith("."):
                    stack.append((e, depth + 1))
            elif e.name in _DOTNET_SETTINGS:
                try:
                    raw = e.read_text(encoding="utf-8-sig", errors="replace")
                    data = json.loads(re.sub(r"(?m)^\s*//.*$", "", raw))
                except (OSError, ValueError):
                    continue
                conns = data.get("ConnectionStrings") if isinstance(data, dict) else None
                for name, val in (conns.items() if isinstance(conns, dict) else []):
                    if isinstance(val, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", str(name)):
                        new = _dotnet_remap_connection(val, moved)
                        if new:
                            out[f"ConnectionStrings__{name}"] = new
    return out


_ENV_PORT_RES = (
    # Python: os.getenv("X", "5432") / os.environ.get("X", 5432) / env("X", default=5432) / config("X", "5432")
    re.compile(r"""\b(?:getenv|environ\.get|env|config)\(\s*['"]([A-Z][A-Z0-9_]*)['"]\s*,\s*(?:default\s*=\s*)?['"]?(\d{2,5})['"]?\s*[,)]"""),
    # Node: process.env.X || 5432 / process.env.X ?? "5432"
    re.compile(r"""\bprocess\.env\.([A-Z][A-Z0-9_]*)\s*(?:\|\||\?\?)\s*['"]?(\d{2,5})['"]?"""),
    # Ruby: ENV.fetch("X", 5432)
    re.compile(r"""\bENV\.fetch\(\s*['"]([A-Z][A-Z0-9_]*)['"]\s*,\s*['"]?(\d{2,5})['"]?\s*\)"""),
)
_ENV_PORT_EXTS = {".py", ".js", ".mjs", ".cjs", ".ts", ".rb"}
_ENV_PORT_SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "vendor", "dist", "build", "site-packages",
                       "test", "tests", "spec", "docs", "migrations", "__pycache__"}


def getenv_port_env(root: Path, moved: dict[int, int], exclude: Optional[set[str]] = None) -> dict[str, str]:
    """Fix #345: a native app whose settings read the sidecar port from the environment with the OLD port as default
    (`os.getenv("DATABASE_PORT", "5432")`, `process.env.DB_PORT || 5432`, `ENV.fetch("DB_PORT", 5432)`) kept dialing
    the old port once the sidecar's host port moved (openstax-cms: pod published :52060, Django dialed :5432). Every
    such variable whose default is a moved port is returned as env with the new port; repo files stay unchanged.
    Variables in `exclude` (already set by the repo's .env / the runner) are left alone. Source files (.py/.js/.ts/.rb)
    are scanned at <=4 levels below root, skipping vendored/test/build dirs; unreadable or huge files are ignored."""
    out: dict[str, str] = {}
    if not moved:
        return out
    skip = exclude or set()
    stack = [(Path(root), 0)]
    seen = 0
    while stack and seen < 600:
        cur, depth = stack.pop()
        try:
            entries = sorted(cur.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if depth < 4 and e.name.lower() not in _ENV_PORT_SKIP_DIRS and not e.name.startswith("."):
                    stack.append((e, depth + 1))
            elif e.suffix.lower() in _ENV_PORT_EXTS:
                seen += 1
                try:
                    if e.stat().st_size > 200_000:
                        continue
                    text = e.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for rx in _ENV_PORT_RES:
                    for m in rx.finditer(text):
                        name, default = m.group(1), int(m.group(2))
                        if default in moved and name not in skip:
                            out.setdefault(name, str(moved[default]))
    return out


def read_dotenv(path: Path) -> dict[str, str]:
    """Plain KEY=VALUE lines of a .env file (no interpolation); unreadable file -> {}."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def start_pod(
    repo_dir: Path, services: list[dict], app_ports: list[tuple[int, int]],
    log: Optional[Callable[[str], None]] = None, host_access: Optional[bool] = None,
) -> list[str]:
    """Start pod + sidecars; returns container names to remove on stop (sidecars first, pod last).

    `host_access` (Fix #607): publish the sidecar ports on the loopback although a containerized app joins the pod, because
    another service of the same run is native. None: decided by `app_ports` (Fix #212)."""
    pod = pod_name(repo_dir)
    names = [f"{pod}_{_slug(s['name'])}" for s in services]
    for n in names + [pod]:
        _docker(["rm", "-f", n])

    if log:
        for s in services:
            for kv in s.get("auth_defaults") or []:
                log(f"[SIDECAR] {s['name']} parola tanımsız; yalnız yerel pod için {kv} eklendi")
        # (detected_files notes are built at detection time; start_pod runs later and only has the run log.)

    # Fix #48 security: every pod port is published on 127.0.0.1 only, so trust/empty-password sidecars (and the
    # app) are not reachable from the LAN. App ports too: check_health probes http://127.0.0.1 first, /open-browser
    # normalizes 0.0.0.0 to 127.0.0.1, and browsers that resolve `localhost` to ::1 first fall back to 127.0.0.1.
    # Fix #212: a containerized app joins the pod namespace and reaches sidecars on 127.0.0.1:<container port>
    # (or by service name), so its sidecar ports stay inside the pod. Only a natively-run app (no app ports are
    # published by us) reaches them from the host through published ports.
    host_access = not app_ports if host_access is None else host_access
    app_publish = []
    for host, cont in app_ports:
        app_publish += ["-p", f"{LOOPBACK}:{host}:{cont}"]
    wanted = list(dict.fromkeys(pr for s in services for pr in _pairs(s))) if host_access else []
    if log and services and not host_access:
        log("[SIDECAR] uygulama pod ağından erişiyor; yan servis portları ana makineye yayımlanmıyor")
    assigned: dict[int, int] = {}            # wanted host port -> host port used
    host_names = dict.fromkeys(n for s in services for n in (s["name"], *s.get("aliases", [])))
    # Fix #496: a companion backend may LISTEN on its own service name (HOSTNAME=backend); 0.0.0.0 keeps it reachable through the
    # published port (loopback only on the host) and still connects to the pod itself
    companions = {s["name"] for s in services if s.get("companion")}
    hosts = [a for n in host_names for a in ("--add-host", f"{n}:{'0.0.0.0' if n in companions else LOOPBACK}")]
    # Members of a container network share the pod's /etc/hosts: docker rejects --add-host on them
    res = None
    for attempt in range(POD_START_ATTEMPTS):
        with _PORT_LOCK:
            _release_ports(assigned.values())
            assigned = _assign_host_ports(wanted, force_new=attempt > 0, log=log)
        publish = list(app_publish)
        for host, cont in wanted:
            publish += ["-p", f"{LOOPBACK}:{assigned[host]}:{cont}"]
        if log and publish and attempt == 0:
            log(f"[SIDECAR] pod portları yalnız {LOOPBACK} üzerinde yayımlanıyor (LAN'a kapalı; uygulama portları dahil: "
                f"sağlık kontrolü {LOOPBACK} kullanıyor, tarayıcı localhost'ta ::1'den {LOOPBACK}'e düşer)")
        res = _docker(["run", "-d", "--name", pod, *publish, *hosts, POD_IMAGE, "sleep", "infinity"],
                      timeout=DOCKER_RUN_S)
        if res.returncode == 0:
            break
        err = (res.stderr or "").strip()
        if log:
            log(f"[SIDECAR] pod başlatılamadı (deneme {attempt + 1}/{POD_START_ATTEMPTS}): {err[:200]}")
        _docker(["rm", "-f", pod])
        if not any(m in err.lower() for m in _PORT_CONFLICT_MARKERS):
            break  # not a port clash: another port would not help
    moved = {w: u for w, u in assigned.items() if w != u}
    native_mongo = {k: v for s in services if s.get("name") == "mongo" for k, v in (s.get("app_env") or {}).items()} if host_access else {}
    if native_mongo:  # Fix #367
        _POD_NATIVE_MONGO_ENV[pod] = native_mongo
    else:
        _POD_NATIVE_MONGO_ENV.pop(pod, None)
    if any(s.get("env_loopback") for s in services):
        _ENV_LOOPBACK_PODS.add(pod)
    else:
        _ENV_LOOPBACK_PODS.discard(pod)
    if moved:
        _POD_PORT_MAPS[pod] = moved
        if log:
            log("[SIDECAR] ana makine portu değişti: " + ", ".join(f":{w} -> :{u}" for w, u in moved.items()))
    else:
        _POD_PORT_MAPS.pop(pod, None)

    pairs = list(zip(services, names))
    _start_services(pod, [p for p in pairs if not p[0].get("companion")], log)
    _start_services(pod, [p for p in pairs if p[0].get("companion")], log)  # Fix #496: only once its database accepts connections
    return names + [pod]


_INIT_SCRIPT = re.compile(r"running /docker-entrypoint-initdb\.d/(\S+)")


def _restart_after_init_script(svc: dict, name: str, log: Optional[Callable[[str], None]]) -> bool:
    """Fix #881 (go-eagle/eagle 957d778): the repo's init.sql creates a user the image already made (`ERROR 1396`), so the
    first start of MySQL exits. The data folder exists by then: a second start skips init scripts, as a second `compose up` does."""
    if not svc.get("files") or _docker(["inspect", "-f", "{{.State.Running}}", name]).stdout.strip() != "false":
        return False
    logs = _docker(["logs", "--tail", "40", name])
    scripts = _INIT_SCRIPT.findall(logs.stdout + logs.stderr)
    if not scripts or _docker(["start", name]).returncode != 0:
        return False
    if log:
        log(f"[SIDECAR] {svc['name']}: deponun başlangıç betiği ({scripts[-1]}) hata verip veritabanını kapattı; veritabanı bir kez "
            "yeniden başlatıldı (Fix #881). Betiğin hatadan sonraki satırları çalışmadı, bazı tablolar eksik olabilir.")
    return True


def _start_services(pod: str, started: list[tuple[dict, str]], log: Optional[Callable[[str], None]]) -> None:
    """Start the given (service, container name) pairs inside the pod and wait until their ports answer."""
    running = []
    for svc, name in started:
        if svc.get("local_build_only"):  # Fix #936: no registry image exists; never `docker run` (pull) it
            if log:
                log(f"[SIDECAR] {svc['name']} ({svc['image']}): imaj yalnız depodaki `build:` ile yerelde üretiliyor ve kayıtta yok; "
                    "güvenli olmayan/uzun derleme yapılmadı, servis atlandı (Fix #936).")
            continue
        env_args = [a for e in svc["env"] for a in ("-e", e)]
        entry = ["--entrypoint", svc["entrypoint"]] if svc.get("entrypoint") else []
        image = _built_image(name, svc["build"], log) if svc.get("build") else svc["image"]
        if image is None:  # Fix #496: a companion has no base image to fall back to
            continue

        def launch(img: str) -> subprocess.CompletedProcess:
            spec = ["--name", name, "--network", f"container:{pod}", *env_args, *entry, img, *svc["command"]]
            return _run_with_files(name, spec, svc["files"], log) if svc.get("files") else _docker(["run", "-d", *spec], timeout=DOCKER_RUN_S)

        res = launch(image)
        if res.returncode != 0 and (hub := image_mirror.official_image(image, res.stderr)):  # Fix #645
            if log:
                log(f"[SIDECAR] {svc['name']}: {image} aynadan indirilemedi; resmi Docker Hub imajı ({hub}) deneniyor (Fix #645).")
            _docker(["rm", "-f", name])
            res = launch(hub)
        elif res.returncode != 0 and image_mirror.interrupted_pull(res.stderr):  # Fix #791
            if log:
                log(f"[SIDECAR] {svc['name']}: imaj indirmesi yarıda kaldı, bir kez daha deneniyor (Fix #791): {image_mirror.reason(res.stderr)}")
            _docker(["rm", "-f", name])
            time.sleep(PULL_RETRY_WAIT_S)
            res = launch(image)
        if log:
            log(f"[SIDECAR] {svc['name']} ({svc['image']}) " + ("started" if res.returncode == 0 else f"FAILED: {image_mirror.reason(res.stderr)}"))
        if res.returncode == 0:  # Fix #791: baslamayan kapsayicinin portu beklenmez
            running.append((svc, name))

    deadline = time.time() + READY_TIMEOUT_S
    for svc, name in running:
        for _host, cont in _pairs(svc):
            ok = _wait_in_pod(pod, cont, deadline)
            if not ok and _restart_after_init_script(svc, name, log):
                deadline = max(deadline, time.time() + READY_TIMEOUT_S)
                ok = _wait_in_pod(pod, cont, deadline)
            if log:
                log(f"[SIDECAR] {svc['name']} :{cont} (in pod) {'ready' if ok else 'not reachable (continuing)'}")
            if not ok and log:  # surface why (e.g. postgres refusing to init without POSTGRES_PASSWORD)
                tail = _docker(["logs", "--tail", "5", name])
                log(f"[SIDECAR] {svc['name']} last log: {(tail.stdout + tail.stderr).strip()[-400:]}")
        if _image_base(svc["image"]) in ("mssql", "azure-sql-edge"):  # Fix #482: the port opens before logins are accepted
            _wait_log(name, "Recovery is complete", deadline)


# Fix #237: the compose file names the connection settings its own app service uses (pagecord: DATABASE_USERNAME=postgres,
# DATABASE_PASSWORD=password, REDIS_URL=redis://redis:6379/0). Run outside compose, the app fell back to its defaults
# (pagecord: role "root") and could not log in to the sidecar. Only connection-looking keys of services that are built
# from the repo (`build:`) are forwarded, with literal or resolvable values; hosts are compose service names, which the
# pod resolves (--add-host) to 127.0.0.1.
_CONN_KEY = re.compile(
    r"^(?:DATABASE|DB|POSTGRES|PG|MYSQL|MARIADB|REDIS|MEMCACHE|MEMCACHED)[A-Z0-9_]*$|(?:DATABASE|REDIS|CACHE)_URL$")


def compose_app_env(repo_dir: Path) -> dict[str, str]:
    """Connection env of the compose app services (first definition of a key wins); {} when there is none."""
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).exists()), None)
    nested = None if compose else _nested_compose(repo_dir)  # Fix #358
    compose = compose or nested
    if not compose:
        return {}
    data = _load_compose(compose, repo_dir)
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict):
        return {}
    variables = compose_variables(repo_dir)
    infra_names = [n for name, svc in services.items()  # Fix #481
                   if isinstance(svc, dict) and isinstance(svc.get("image"), str) and _is_infra_image(_image_base(svc["image"]))
                   for n in (str(name), *compose_details.aliases(str(name), svc))]
    out: dict[str, str] = {}
    for svc in services.values():
        if not isinstance(svc, dict) or is_test_only_profile(svc):  # Fix #271
            continue
        if nested:  # Fix #358: a base file keeps `build:` in an overlay; any non-infra image service is the app
            image = svc.get("image")
            if not isinstance(image, str) and "build" not in svc or isinstance(image, str) and _is_infra_image(_image_base(image)):
                continue
        elif "build" not in svc:
            continue
        env = svc.get("environment") or {}
        if isinstance(env, list):
            env = dict(str(e).split("=", 1) if "=" in str(e) else (str(e), None) for e in env)
        if not isinstance(env, dict):
            continue
        values = {str(k): r for k, v in env.items() if v is not None and (r := resolve_vars(str(v), variables))}
        linked = compose_details.linked_env(values, infra_names)
        for key, resolved in values.items():
            if key not in out and (_CONN_KEY.search(key) or key in linked):
                out[key] = resolved
    return out


# Fix #292: a natively-run app (no docker) reads its .env: `POSTGRES_HOST=db`, `REDIS_URL=redis://redis:6379/0`. Those are
# compose service names; only containers in the pod resolve them (--add-host), a host process gets `getaddrinfo failed`
# (Abolfazlrwm/docubot). For connection-looking keys whose host is exactly a started sidecar's service name, the host
# becomes 127.0.0.1 (the pod publishes the port there). Ports, users and passwords stay as the repo states them; keys
# whose host is anything else (localhost, a remote name) are not touched.
def _host_names(services: list[dict]) -> list[str]:
    """Names an app container may use for the started sidecars: service names, then container names (Fix #465)."""
    return list(dict.fromkeys(str(n) for s in services for n in (s["name"], *(s.get("aliases") or []))))


def _dead_compose_host(value: str, names: set[str]) -> bool:
    """A bare one-word host (no dot, not localhost) that is not a started sidecar: unreachable from the host machine."""
    text = str(value).strip().strip("\"'")
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", text)) and text != "localhost" and text not in names


_NOT_A_HOST = re.compile(r"(?:^|_|PG|DB)(?:USER(?:NAME)?|PASS(?:WORD|WD)?|NAME|DB|DATABASE|SCHEMA|CONNECTION|DRIVER|ENGINE|DIALECT|TYPE)$",
                         re.IGNORECASE)


# Fix #860 (EdiWang/Moonglade 92fbbb4): `Host=database;Port=5432;...` reached the host process unchanged -> `No such host is known`
_ADO_HOST = re.compile(r"((?:^|;)\s*(?:Host|Server|Data Source|Address|Addr)\s*=\s*(?:tcp:)?)([^;,:=\s]+)(?=\s*(?:[;,:]|$))", re.IGNORECASE)


def loopback_value(key: str, value: str, names: set[str]) -> Optional[str]:
    """`value` with the sidecar service name as host turned into 127.0.0.1; None when it names no sidecar host.

    Fix #746 (ardinbig/storm-api 4866749): POSTGRES_USER=postgres was taken for the host `postgres` -> `password authentication
    failed for user "127.0.0.1"`. A bare name in a user, password, database-name or driver key is never a host."""
    text = str(value).strip().strip("\"'")
    if text in names:
        return None if _NOT_A_HOST.search(key) else LOOPBACK
    if (ado := _ADO_HOST.search(text)) and ado.group(2) in names:
        return f"{text[:ado.start(2)]}{LOOPBACK}{text[ado.end(2):]}"
    m = re.fullmatch(r"([A-Za-z][\w+.-]*://(?:[^@/]*@)?)([^:/?#@]+)(.*)", text)
    return f"{m.group(1)}{LOOPBACK}{m.group(3)}" if m and m.group(2) in names else None


def native_host_env(app_dir: Path, services: list[dict]) -> dict[str, str]:
    """{KEY: value with the sidecar service name replaced by 127.0.0.1} from the app's .env (template when absent)."""
    names = set(_host_names(services))
    if not names:
        return {}
    env = read_dotenv(app_dir / ".env") or next(
        (e for t in (".env.example", ".env.sample", ".env.template") if (e := read_dotenv(app_dir / t))), {})
    out: dict[str, str] = {}
    for key, val in env.items():
        if not _CONN_KEY.search(key):
            continue
        local = loopback_value(key, val, names)
        if local is not None:
            out[key] = local
    return out


def compose_env_file_env(repo_dir: Path, services: list[dict], own_envs: list[Path]) -> dict[str, str]:
    """Fix #352: connection keys (non-secret) from the compose `env_file` entries for a natively run app, with a sidecar
    service name as host turned into 127.0.0.1. Keys the app's own .env files define are left to the app."""
    names = set(_host_names(services))
    if not names:
        return {}
    own = {k for p in own_envs for k in read_dotenv(p)}
    out: dict[str, str] = {}
    for key, val in compose_env_file_values(repo_dir).items():
        if key in own or not _CONN_KEY.search(key):
            continue
        out[key] = loopback_value(key, val, names) or str(val).strip().strip("\"'")
    return out


def compose_app_host_env(repo_dir: Path, services: list[dict], own_envs: list[Path]) -> dict[str, str]:
    """Fix #355: connection keys of the compose app service's `environment:` whose host is a started sidecar's service name
    (healthysync: `DATABASE_URL=postgresql+psycopg://...@db:5432/...`, read from os.environ only) for a natively run app,
    host turned into 127.0.0.1. Keys the app's own .env files define, and keys with no sidecar host, are not taken."""
    names = set(_host_names(services))
    if not names:
        return {}
    own: dict[str, str] = {}
    for p in own_envs:
        own = {**read_dotenv(p), **own}
    out: dict[str, str] = {}
    for key, val in compose_app_env(repo_dir).items():
        # Fix #465: redirectioneaza's .env.example says DATABASE_HOST=db, but its compose `environment:` (which wins over
        # env_file) says redirect_db_dev, the container name; `db` exists nowhere.
        if key in own and not (key.upper().endswith("HOST") and _dead_compose_host(own[key], names)):
            continue
        local = loopback_value(key, val, names)
        if local is not None:
            out[key] = local
    return out


_APP_PORTS: dict[str, list[int]] = {}  # Fix #932: pod -> the APP's own container ports (its -p before joining; never sidecar ports)


def joined_app_ports(cmd: list[str]) -> tuple[str, list[int]]:
    """Fix #932: (pod, app's own tcp container ports) of a `--network container:<pod>` docker run; ("", []) otherwise."""
    if cmd[:2] != ["docker", "run"]:
        return "", []
    pod = next((cmd[i + 1].removeprefix("container:") for i, tok in enumerate(cmd[:-1])
                if tok == "--network" and cmd[i + 1].startswith("container:")), "")
    return (pod, list(_APP_PORTS.get(pod, []))) if pod else ("", [])


def join_pod(cmd: list[str], repo_dir: Path, services: list[dict]) -> list[str]:
    """Rewrite a `docker run` app command to share the pod network (its -p mappings move to the pod)."""
    from backend.services import loopback_forward
    _APP_PORTS[pod_name(repo_dir)] = loopback_forward.container_ports(cmd)  # Fix #932: remembered before the -p are dropped
    out, skip = [], False
    for tok in cmd:
        if skip:
            skip = False
            continue
        if tok == "-p":
            skip = True
            continue
        out.append(tok)
    given = {t.split("=", 1)[0] for i, t in enumerate(out) if i and out[i - 1] == "-e"}  # never override an explicit -e
    env_args = [a for k, v in compose_app_env(repo_dir).items() if k not in given for a in ("-e", f"{k}={v}")]  # Fix #237
    given |= {a.split("=", 1)[0] for i, a in enumerate(env_args) if i and env_args[i - 1] == "-e"}
    env_args += [a for s in services for k, v in (s.get("app_env") or {}).items() if k not in given  # Fix #252
                 for a in ("-e", f"{k}={v}")]
    given |= {a.split("=", 1)[0] for i, a in enumerate(env_args) if i and env_args[i - 1] == "-e"}
    from backend.services import missing_env_retry  # Fix #443: the compose app service's whole environment, lowest priority
    env_args += [a for k, v in missing_env_retry.container_app_env(repo_dir, cmd).items() if k not in given
                 for a in ("-e", f"{k}={v}")]
    from backend.services import compose_config_mount  # Fix #627: the config folder that environment points into (read-only)
    env_args += compose_config_mount.args(cmd, repo_dir)
    from backend.services import seaorm_migrate  # Fix #612: the schema crate runs before the server, on this pod's database only
    names = {n for s in services for n in (s["name"], *s.get("aliases", []))}
    joined = out[:2] + ["--network", f"container:{pod_name(repo_dir)}"] + env_args + out[2:]
    return seaorm_migrate.with_migration(joined, repo_dir, names)


def pod_host_ports(pod: str) -> dict[int, int]:
    """Fix #488: {container port: loopback host port} as docker itself reports them for the RUNNING pod; {} when it is not up."""
    res = _docker(["port", pod])
    found = re.findall(r"^(\d+)/tcp -> 127\.0\.0\.1:(\d+)\s*$", res.stdout or "", re.M) if res.returncode == 0 else []
    return {int(cont): int(host) for cont, host in found}


def joined_pod_ports(cmd: list[str]) -> dict[int, int]:
    """Fix #640 (srtab/daiv): `docker run --network container:<pod>` komutunun {konteyner portu: ana makine portu} esleri."""
    if cmd[:2] != ["docker", "run"]:
        return {}
    pod = next((cmd[i + 1].removeprefix("container:") for i, tok in enumerate(cmd[:-1])
                if tok == "--network" and cmd[i + 1].startswith("container:")), None)
    return pod_host_ports(pod) if pod else {}


def published_ports(cmd: list[str]) -> list[tuple[int, int]]:
    pairs = []
    for i, tok in enumerate(cmd[:-1]):
        if tok == "-p":
            # "host:cont", "ip:host:cont", "[::1]:host:cont", optional "/tcp" (the ip part was dropped before Fix #48)
            m = re.fullmatch(r"(?:.*:)?(\d+):(\d+)(?:/\w+)?", cmd[i + 1])
            if m:
                pairs.append((int(m.group(1)), int(m.group(2))))
    return pairs
