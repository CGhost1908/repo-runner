"""Fix #538: a natively run app whose `X_HOST` was turned into 127.0.0.1 also needs its sibling `X_PORT`.

`sidecars.native_host_env` & co. only hand over keys whose HOST is a sidecar service name. The port next to it
(`DATABASE_PORT=5432` in `.env.example` / compose `environment:`) was never passed, so an app that reads its settings from
`os.environ` fell back to its own code default (redirectioneaza: Django `environ` default `3306` -> psycopg2 dialed
127.0.0.1:3306) and the repo `.env` sat in a folder (or under a file name, `.env.local`) the process never read.
Rule: for each host key in `native` whose value is 127.0.0.1, the sibling key (`..._HOST` -> `..._PORT`) is added when a repo
source states a port that is exactly a CONTAINER port of a started sidecar and the key is not set explicitly. The value is the
HOST side of that port pair (Fix #673): equal to the container port unless the compose maps it (`"${DB_HOST_PORT:-5434}:5432"`),
and `remap_env` still moves it when that host port was busy. No signal -> {}; values come from the repo, nothing is invented.

Fix #673 evidence (Monamoxie/metton-app 95366e3.log:620): compose published postgres on host :5434, `.env` stated DB_PORT=5432,
the native Django app dialed 127.0.0.1:5432 -> `Connection refused`.

Fix #685 evidence (katayama8000/axum-ddd-rust 751ecea): compose publishes mariadb as `3309:3306` and gives the app
MYSQL_PORT=3306, true only inside the compose network. Fix #368 copied that value, so the key counted as set and the rule
above skipped it: the app dialed 127.0.0.1:3306 -> sqlx `PoolTimedOut`. The same holds for `mysql://u:p@db:3306/x` in URLs.
"""
import re
from typing import Iterable, Mapping

from backend.services import sidecars

_LOOPBACK_URL = re.compile(r"^([A-Za-z][\w+.-]*://(?:[^@/]*@)?127\.0\.0\.1:)(\d+)(?=[/?#]|$)")
_HOST_SUFFIX = re.compile(r"^(.+)_HOST(NAME)?$", re.IGNORECASE)


def container_ports(services: Iterable[dict]) -> set[int]:
    """Ports the started sidecars listen on inside the pod (container side of `port_pairs`)."""
    return {int(c) for s in services for _, c in (s.get("port_pairs") or [])}


def published_ports(services: Iterable[dict]) -> dict[int, int]:
    """{container port: host port it is published on} of the started sidecars (first pair wins)."""
    out: dict[int, int] = {}
    for s in services:
        for host, cont in s.get("port_pairs") or []:
            out.setdefault(int(cont), int(host))
    return out


def published_urls(native: Mapping[str, str], services: list[dict]) -> dict[str, str]:
    """Fix #685: `scheme://...@127.0.0.1:<container port>` values with the published host port instead.

    A container port shared by several sidecars is left alone: the URL no longer says which service it meant."""
    seen = [int(c) for s in services for _, c in (s.get("port_pairs") or [])]
    ports = {c: h for c, h in published_ports(services).items() if seen.count(c) == 1 and c != h}
    return {k: _LOOPBACK_URL.sub(lambda m: m.group(1) + str(ports.get(int(m.group(2)), m.group(2))), str(v))
            for k, v in native.items()}


def sibling_port_env(native: Mapping[str, str], sources: Mapping[str, str], services: list[dict],
                     taken: Iterable[str] = (), declared: Mapping[str, str] = {}) -> dict[str, str]:
    """{X_PORT: published host port} for each `X_HOST`/`X_HOSTNAME` in `native` that points at 127.0.0.1.

    `declared` (Fix #685): compose `environment:` values; a port copied from there is still a container port."""
    ports = published_ports(services)
    if not ports:
        return {}
    copied = {k for k, v in declared.items() if native.get(k) == v}
    blocked = {k.upper() for k in (*(k for k in native if k not in copied), *taken)}
    upper = {str(k).upper(): str(v) for k, v in sources.items()}
    out: dict[str, str] = {}
    for key, val in native.items():
        m = _HOST_SUFFIX.match(key)
        if not m or str(val).strip() != sidecars.LOOPBACK:
            continue
        port_key = f"{m.group(1)}_PORT"
        text = upper.get(port_key.upper(), "").strip().strip("\"'")
        if port_key.upper() not in blocked and text.isdigit() and int(text) in ports:
            out[port_key] = str(ports[int(text)])
    return out
