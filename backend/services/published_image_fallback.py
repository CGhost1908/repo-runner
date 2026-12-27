"""Fix #943: kaynak derlemesi deponun kendi koduyla dustu ve baska yedek kalmadi -> README'deki yayimlanmis imaj EN SON yedek, bir kez.

Kanit (duyet/glossary-rs, kanit-105.md L35, leftovers.md:1849-1850): HEAD kaynagi derlenmiyor (E0277), README "Using Docker image"
hazir imaji belgeliyor. Genel neden: depo kendi kaynagini derleyemiyor ama dagitimin gercek yolu olan imaj calisiyor.

Kural (ad, imaj ya da port koda gomulu degildir; hepsi depodan okunur):
- Yalniz zincirin SONUNDA (routes._retry_after_exit / _retry_after_install_failure son halkasi) ve bir kez calisir; hata deponun
  kendisindendir (derleme hatasi, `could not compile`, `exec: X: not found`); Docker/ag/disk/bellek hatasi tetiklemez.
- README komutu HAM CALISTIRILMAZ. Yalniz `docker run ... <imaj>` satirindan imaj adi, `-p`'nin sag yani (kapsayici portu) ve
  `-e` degisken ADLARI okunur; komut bu uc veriden yeniden kurulur. Imajdan sonraki arguman/komut atilir.
- Sahiplik: `ghcr.io/<sahip>/...` ya da Docker Hub `<sahip>/...`; <sahip> repo sahibiyle buyuk/kucuk harf duyarsiz ayni olmali.
- `-v/--volume/--mount`, `--privileged`, `--network host`, docker.sock, `--gpus`, `--cap-add` (ve ayni turden `--device`,
  `--pid`, `--ipc`, `--userns`, `--security-opt`, `--env-file`) iceren satir DENENMEZ; neden `notes`a yazilir.
- Veritabani mevcut sidecar yolundan gelir (sidecars.join_pod, `-e` verilmeyen adlara compose/sidecar degerini ekler). `-e`
  DEGERLERI yalniz yerel atilabilir uretici (local_secret.generate) ya da deponun kendi compose degerlerinden gelir; deger
  bulunamayan ad komuta yazilmaz (ana makine ortami sizdirilmaz, sir uydurulmaz).
- Yayim yalniz 127.0.0.1. Sure, bellek siniri ve basari olcutu bu modulde degismez.
- Gunluge ve kayda MARK yazilir; imajin olusturulma tarihi `docker inspect` ile (okunamazsa `bilinmiyor`).
"""
import re
import shlex
import subprocess
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

RETRY_KEY = "published_image_fallback"
MARK = "yayımlanmış imaj, HEAD kaynağı değil"
UNKNOWN_DATE = "bilinmiyor"
_README = ("README.md", "readme.md", "Readme.md", "README.rst", "README")
_FENCE = re.compile(r"^\s*(```|~~~)")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_IMAGE = re.compile(r"^(?:(?P<reg>ghcr\.io|docker\.io)/)?(?P<owner>[A-Za-z0-9][A-Za-z0-9._-]*)/(?P<rest>[A-Za-z0-9][A-Za-z0-9._/-]*)"
                    r"(?::[A-Za-z0-9][A-Za-z0-9._-]{0,127})?(?:@sha256:[0-9a-f]{64})?$")
# Deger alan secenekler (imaj adini bulmak icin atlanir); gerisi mantiksal bayrak sayilir.
_VALUE_OPTS = frozenset({
    "-p", "--publish", "-e", "--env", "--env-file", "-v", "--volume", "--mount", "--name", "--network", "--net", "-w", "--workdir",
    "-u", "--user", "--entrypoint", "--restart", "--gpus", "--cap-add", "--cap-drop", "-m", "--memory", "--label", "-l", "--add-host",
    "-h", "--hostname", "--device", "--platform", "--pull", "--log-driver", "--expose", "--link", "--dns", "--ulimit", "--pid", "--ipc",
    "--userns", "--security-opt", "--tmpfs", "--shm-size", "--cpus", "--stop-signal", "--health-cmd", "--runtime", "--sysctl"})
_FORBIDDEN_OPTS = {
    "-v": "-v", "--volume": "--volume", "--mount": "--mount", "--privileged": "--privileged", "--gpus": "--gpus",
    "--cap-add": "--cap-add", "--device": "--device", "--pid": "--pid", "--ipc": "--ipc", "--userns": "--userns",
    "--security-opt": "--security-opt", "--env-file": "--env-file"}
_OWN_BUILD = re.compile(r"error: could not compile|error\[E\d+\]|BUILD FAILURE|failed to solve|did not complete successfully|"
                        r"returned a non-zero code|Failed to compile|compilation failed|error TS\d+|"
                        r"exec: [\"']?[\w./+-]+[\"']?: (?:executable file )?not found", re.IGNORECASE)


def owner_of(repo_url: str) -> str:
    """Repo URL'sinin sahibi (kucuk harf) ya da '' (yerel klasor / ayristirilamadi)."""
    m = re.search(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", (repo_url or "").strip())
    return m.group(1).lower() if m and (repo_url or "").strip().startswith(("http://", "https://", "git@")) else ""


def own_failure(lines) -> bool:
    """Kaynak derlemesi deponun kendi koduyla dustu (urun/altyapi kaynakli imza yoksa)."""
    from backend.services import readme_source_fallback as rsf
    items = rsf._tail(lines)
    text = "\n".join(items)
    return not rsf._PRODUCT.search(text) and bool(_OWN_BUILD.search(text))


def _logical_lines(readme: str) -> list[str]:
    """Kod bloklarindaki satirlar; `\\` ile devam eden satirlar birlestirilir."""
    out, inside, cur = [], False, ""
    for row in readme.splitlines():
        if _FENCE.match(row):
            if cur:
                out.append(cur)
            inside, cur = not inside, ""
            continue
        if not inside:
            continue
        piece = row.strip()
        if piece.endswith("\\"):
            cur += piece[:-1].strip() + " "
            continue
        out.append((cur + piece).strip())
        cur = ""
    return [x for x in out if x]


def parse_line(line: str, owner: str) -> tuple[Optional[dict], str]:
    """(aday, '') ya da (None, neden). Aday: {image, container_port, env_names}; komut satiri ham calistirilmaz."""
    text = re.sub(r"^\$\s*", "", line.strip())
    if "docker.sock" in text:
        return None, "docker.sock iceriyor"
    try:
        toks = shlex.split(text, posix=True)
    except ValueError:
        return None, "satir ayristirilamadi"
    if toks[:2] != ["docker", "run"]:
        return None, "docker run satiri degil"
    ports: list[str] = []
    names: list[str] = []
    image, i = "", 2
    while i < len(toks):
        tok = toks[i]
        if not tok.startswith("-") or tok == "-":
            image = tok
            break
        opt, eq, val = tok.partition("=") if tok.startswith("--") else (tok, "", "")
        if not tok.startswith("--"):
            if tok.startswith(("-p", "-e")) and len(tok) > 2:  # bitisik biçim: -p8080:80, -eNAME=v
                (ports if tok[1] == "p" else names).append(tok[2:])
                i += 1
                continue
            if re.fullmatch(r"-[A-Za-z]*v[A-Za-z]*", tok) or (tok.startswith("-v") and len(tok) > 2):
                return None, "-v iceriyor"
            opt = tok
        if opt in ("--network", "--net", "-network") and (val if eq else (toks[i + 1] if i + 1 < len(toks) else "")).startswith("host"):
            return None, "--network host iceriyor"
        if opt in _FORBIDDEN_OPTS:
            return None, f"{_FORBIDDEN_OPTS[opt]} iceriyor"
        if opt in _VALUE_OPTS and not eq:
            val = toks[i + 1] if i + 1 < len(toks) else ""
            i += 1
        if opt in ("-p", "--publish"):
            ports.append(val)
        elif opt in ("-e", "--env"):
            names.append(val)
        i += 1
    if not image:
        return None, "imaj bulunamadi"
    m = _IMAGE.match(image)
    if not m:
        return None, "imaj adi yayimlanmis bir ghcr.io/Docker Hub imaji degil"
    if not owner or m["owner"].lower() != owner.lower():
        return None, f"imaj sahibi ({m['owner']}) repo sahibiyle ayni degil"
    cport = next((p for p in (_container_port(x) for x in ports) if p), 0)
    if not cport:
        return None, "README -p ile kapsayici portunu vermiyor"
    env_names = list(dict.fromkeys(n for n in (x.split("=", 1)[0].strip() for x in names) if _NAME.match(n)))
    return {"image": image, "container_port": cport, "env_names": env_names}, ""


def _container_port(spec: str) -> int:
    """`-p` degerinin sag yani (tcp); sayi degilse ya da udp ise 0."""
    right = spec.strip().rsplit(":", 1)[-1]
    num, _, proto = right.partition("/")
    return int(num) if num.isdigit() and proto in ("", "tcp") and 0 < int(num) < 65536 else 0


def candidates(readme: str, owner: str, notes: Optional[list[str]] = None) -> list[dict]:
    """README'deki kabul edilen `docker run` adaylari (sirayla); reddedilenlerin nedeni `notes`a yazilir."""
    found: list[dict] = []
    for line in _logical_lines(readme):
        if not re.match(r"^(?:\$\s*)?docker run\b", line):
            continue
        cand, why = parse_line(line, owner)
        if cand:
            found.append(cand)
        elif notes is not None:
            notes.append(f"yayımlanmış imaj yedeği (#943) satırı denenmedi: {why}.")
    return found


def run_command(cand: dict, host_port: int, repo_dir: Path, env: dict[str, str]) -> str:
    """Yalniz 127.0.0.1'e yayimlayan, bagli klasorsuz komut. `-e` yalniz degeri olan adlar icin yazilir."""
    name = f"rr_{re.sub(r'[^a-z0-9]', '', repo_dir.name.lower())[:30]}_{host_port}"
    flags = "".join(f" -e {k}={shlex.quote(v)}" for k, v in env.items() if k in cand["env_names"] and _NAME.match(k))
    return f"docker run --rm --name {name} -p 127.0.0.1:{host_port}:{cand['container_port']}{flags} {cand['image']}"


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, owner: str, values: Optional[Callable[[list[str]], dict]] = None,
               notes: Optional[list[str]] = None) -> Optional[tuple[dict, dict]]:
    """(yeni servis, aday) ya da None. Donerse `run[RETRY_KEY]` = imaj; None'da hicbir sey degismez (komutlar birebir ayni)."""
    notes = notes if notes is not None else []
    if run.get(RETRY_KEY) or not owner or not int(svc.get("port") or 0) or not own_failure(lines):
        return None
    readme = next((p for p in (repo_dir / n for n in _README) if p.is_file()), None)
    try:
        text = readme.read_text(encoding="utf-8", errors="ignore") if readme else ""
    except OSError:
        return None
    found = candidates(text, owner, notes)
    if not found:
        return None
    cand = found[0]
    env = {k: v for k, v in ((values or (lambda names: {}))(cand["env_names"]) or {}).items() if k in cand["env_names"]}
    missing = [n for n in cand["env_names"] if n not in env]
    if missing:
        notes.append(f"yayımlanmış imaj yedeği (#943): -e {', '.join(missing)} için yerel değer yok; sidecar yolu verirse alır, sır uydurulmaz.")
    cmd = run_command(cand, int(svc["port"]), repo_dir, env)
    run[RETRY_KEY] = cand["image"]
    return {**svc, "framework": "image_docker", "install_command": None, "run_command": cmd}, cand


def database_url(services: list[dict]) -> dict[str, str]:
    """{DATABASE_URL: ...} deponun tek postgres yan servisinden (compose'taki yerel kullanici/parola/ad), yoksa {}.

    Imajda deponun `.env` dosyasi yoktur; glossary-rs `role "root" does not exist` ile dusuyordu. Ad, sunucuda zaten var olandir."""
    found = [s for s in services if "postgres" in str(s.get("image") or "")]
    if len(found) != 1:
        return {}
    env = dict(str(e).split("=", 1) for e in found[0].get("env") or [] if "=" in str(e))
    user, password = env.get("POSTGRES_USER") or "postgres", env.get("POSTGRES_PASSWORD") or ""
    login = quote(user, safe="") + (f":{quote(password, safe='')}" if password else "")
    return {"DATABASE_URL": f"postgres://{login}@127.0.0.1:5432/{quote(env.get('POSTGRES_DB') or user, safe='')}"}


def created(image: str, runner: Optional[Callable[[list[str]], subprocess.CompletedProcess]] = None) -> str:
    """Imajin `docker inspect` Created degeri; okunamazsa 'bilinmiyor'."""
    args = ["docker", "image", "inspect", "--format", "{{.Created}}", image]
    try:
        res = runner(args) if runner else subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                                                         errors="replace", check=False, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN_DATE
    out = (res.stdout or "").strip()
    return out if res.returncode == 0 and re.match(r"^\d{4}-\d{2}-\d{2}", out) else UNKNOWN_DATE


def mark_line(image: str, date: Optional[str] = None) -> str:
    """Gunluk satiri; tools/trials/loop.py ayni bicimi okur (`published_image_evidence`)."""
    tail = f" (oluşturulma: {date})" if date else ""
    return f"[FALLBACK] {MARK}: {image}{tail}"
