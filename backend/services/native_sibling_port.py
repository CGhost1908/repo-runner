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
"""
import re
from typing import Iterable, Mapping

from backend.services import sidecars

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


def sibling_port_env(native: Mapping[str, str], sources: Mapping[str, str], services: list[dict],
                     taken: Iterable[str] = ()) -> dict[str, str]:
    """{X_PORT: published host port} for each `X_HOST`/`X_HOSTNAME` in `native` that points at 127.0.0.1."""
    ports = published_ports(services)
    if not ports:
        return {}
    blocked = {k.upper() for k in (*native, *taken)}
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
