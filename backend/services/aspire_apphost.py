"""Fix #428: .NET Aspire AppHost'un kurdugu veritabani/onbellek/kapsayicilar yan servis olur, adresleri uygulamaya verilir.

baotoq/micro-commerce: API tek basina baslatiliyor, ama Postgres, Temporal ve baglanti dizgeleri yalniz `AppHost.cs`'te
tanimli (compose yok). AppHost'un kendisi Docker soketi ve Dapr CLI ister, calistirilmaz; yalniz okunur.
Desteklenen: AddPostgres/AddDatabase, AddRedis, AddContainer (sabit ad/imaj/arguman), Azure Storage emulatoru (yalniz gelistirme
baglanti dizgesi). Baglama noktasi (bind mount), Keycloak ve Dapr kurulmaz. Yan servisler parolasiz ve yalniz pod icindedir.
Degerler ortam degiskeni degil arguman olarak gecer: `ConnectionStrings__micro-commerce-db` adindaki `-` dash'te kaybolur.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from backend.services.stack_info import iter_repo_files, read_text_any

PG_IMAGE, REDIS_IMAGE = "postgres:17-alpine", "redis:7-alpine"
NOTE = "Fix #428: AppHost'taki Postgres/Redis/kapsayıcılar yan servis olarak kurulur, adresleri uygulamaya argümanla verilir"
_COMMENT = re.compile(r"/\*.*?\*/|(?:^|(?<=\s))//[^\n]*", re.S)
_DECLARE = re.compile(r"\b(?:var|IResourceBuilder<[^=]*>)\s+(\w+)\s*=\s*(.*)\Z", re.S)
_CALL = re.compile(r"^\s*(\w+)\s*\.\s*(Add\w+)(?:<Projects\.(\w+)>)?\s*\((.*)\Z", re.S)
_STRINGS = re.compile(r'"([^"\\\n]*)"')
_ARGS = re.compile(r'\.WithArgs\(\s*((?:"[^"\\\n]*"\s*,?\s*)+)\)')
_ENDPOINT = re.compile(r"\.With(?:Http)?Endpoint\(([^)]*)\)")
_USES = re.compile(r"\.(?:WithReference|WaitFor)\(\s*(\w+)\s*\)")
_ENV_ENDPOINT = re.compile(r'\.WithEnvironment\(\s*"(\w+)"\s*,\s*(\w+)\.GetEndpoint\(\s*"([\w-]+)"\s*\)(\.Property\(\s*EndpointProperty\.HostAndPort\s*\))?\s*\)')
_ENV_LITERAL = re.compile(r'\.WithEnvironment\(\s*"(\w+)"\s*,\s*"([\w.:/-]+)"\s*\)')
_NAME = re.compile(r"[A-Za-z][\w-]{0,62}")
_IMAGE = re.compile(r"[a-z0-9][\w./-]*(?::[\w.-]+)?")
_SAFE_ARG = re.compile(r"[\w./:=,-]+")


@dataclass
class _Resource:
    kind: str
    name: str
    parent: str = ""
    image: str = ""
    args: list[str] = field(default_factory=list)
    ports: dict[str, int] = field(default_factory=dict)
    chain: str = ""


def _statements(text: str) -> list[str]:
    out, depth, start, quoted = [], 0, 0, False
    for i, ch in enumerate(text):
        if ch == '"' and text[i - 1:i] != "\\":
            quoted = not quoted
        elif quoted:
            continue
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch in ";{}" and depth <= 0:  # sinif/if gövdesi ayirici; parantez icindeki lambda degil
            out.append(text[start:i])
            start = i + 1
    return out


def _container(rest: str, literals: list[str]) -> Optional[_Resource]:
    if len(literals) < 2:
        return None
    head = _STRINGS.findall(rest.split(")", 1)[0])
    image = head[1] + (f":{head[2]}" if len(head) > 2 else "") if len(head) > 1 else ""
    args = [a for block in _ARGS.findall(rest) for a in _STRINGS.findall(block)]
    if not _IMAGE.fullmatch(image) or not all(_SAFE_ARG.fullmatch(a) for a in args):
        return None
    ports = {}
    for ep in _ENDPOINT.findall(rest):
        port, name = re.search(r"targetPort:\s*(\d+)", ep), re.search(r'name:\s*"([\w-]+)"', ep)
        if port:
            ports[name.group(1) if name else "http"] = int(port.group(1))
    return _Resource("container", head[0], image=image, args=args, ports=ports)


def _resources(repo_dir: Path) -> dict[str, _Resource]:
    """AppHost degisken adi -> kaynak; tek AppHost yoksa bos."""
    hosts = []
    for f in iter_repo_files(repo_dir, (".cs",), max_files=8000):
        if f.name in ("AppHost.cs", "Program.cs"):
            text = read_text_any(f)
            if "DistributedApplication.CreateBuilder" in text:
                hosts.append(text)
    if len(hosts) != 1:
        return {}
    out: dict[str, _Resource] = {}
    for n, statement in enumerate(_statements(_COMMENT.sub("", hosts[0]))):
        m = _DECLARE.search(statement)
        call = _CALL.match(m.group(2) if m else statement)
        if not call:
            continue
        owner, method, project, rest = call.groups()
        var, literals = (m.group(1) if m else f"#{n}"), _STRINGS.findall(rest)
        name = literals[0] if literals else ""
        if method == "AddProject" and project:
            out[var] = _Resource("project", project, chain=rest)
        elif not _NAME.fullmatch(name):
            continue
        elif method == "AddContainer":
            if found := _container(rest, literals):
                out[var] = found
        elif method in ("AddPostgres", "AddRedis"):
            out[var] = _Resource(method[3:].lower(), name)
        elif method == "AddDatabase" and out.get(owner, _Resource("", "")).kind == "postgres":
            out[var] = _Resource("database", name, parent=owner)
        elif method == "AddAzureStorage" and "RunAsEmulator" in rest:
            out[var] = _Resource("storage", name)
        elif method in ("AddBlobs", "AddQueues", "AddTables") and out.get(owner, _Resource("", "")).kind == "storage":
            out[var] = _Resource("blobs", name, parent=owner)
    return out


def _used(project: _Resource, resources: dict[str, _Resource]) -> list[_Resource]:
    names = _USES.findall(project.chain) + [v for _k, v, _e, _p in _ENV_ENDPOINT.findall(project.chain)]
    found = [resources[n] for n in dict.fromkeys(names) if n in resources]
    parents = [resources[r.parent] for r in found if r.parent]
    return list({id(r): r for r in found + parents}.values())


def app_args(repo_dir: Path, project_path: str) -> list[str]:
    """Projeye verilecek `--Bolum:Ad=deger` argumanlari; AppHost ya da proje bulunamazsa []."""
    resources = _resources(repo_dir)
    wanted = re.sub(r"\W", "_", Path(project_path).stem)
    project = next((r for r in resources.values() if r.kind == "project" and r.name == wanted), None)
    if not project:
        return []
    values = {}
    for r in _used(project, resources):
        if r.kind == "database":
            values[f"ConnectionStrings:{r.name}"] = f"Host=127.0.0.1;Port=5432;Username=postgres;Database={r.name}"
        elif r.kind == "redis":
            values[f"ConnectionStrings:{r.name}"] = "127.0.0.1:6379"
        elif r.kind == "blobs":
            values[f"ConnectionStrings:{r.name}"] = "UseDevelopmentStorage=true"
    for key, var, endpoint, host_port in _ENV_ENDPOINT.findall(project.chain):
        port = resources[var].ports.get(endpoint) if var in resources else None
        if port:
            values[key.replace("__", ":")] = f"127.0.0.1:{port}" if host_port else f"http://127.0.0.1:{port}"
    values.update({key.replace("__", ":"): value for key, value in _ENV_LITERAL.findall(project.chain)})
    return [f'"--{key}={value}"' for key, value in values.items()]


def services(repo_dir: Path) -> list[dict]:
    """`sidecars.infra_services` bicimindeki yan servisler: AppHost projelerinin kullandigi Postgres/Redis/kapsayicilar."""
    resources = _resources(repo_dir)
    used = {id(r): r for p in resources.values() if p.kind == "project" for r in _used(p, resources)}.values()
    out = []
    for r in used:
        if r.kind == "postgres":
            db = next((d.name for d in used if d.kind == "database" and resources[d.parent] is r), "postgres")
            spec = (PG_IMAGE, ["POSTGRES_HOST_AUTH_METHOD=trust", f"POSTGRES_DB={db}"], [], [5432])
        elif r.kind == "redis":
            spec = (REDIS_IMAGE, [], [], [6379])
        elif r.kind == "container":
            spec = (r.image, [], r.args, list(r.ports.values()))
        else:
            continue
        image, env, command, ports = spec
        out.append({"name": r.name, "image": image, "env": env, "auth_defaults": [], "command": command,
                    "ports": ports, "port_pairs": [(p, p) for p in ports]})
    return out
