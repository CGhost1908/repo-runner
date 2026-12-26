"""Fix #308: konteynerdeki uygulama kendi log satirinda kesin bir HTTP(S) dinleme portu bildiriyor ama yayimlanan konteyner portu o degil.

Imza (Shmakov/Honeypot, kayit 1117, 04311b7.log:951): komut `-p 8308:80 -e PORT=80`; uygulama `Web server starting on https://0.0.0.0:443`
dedi. Yayimlama ve saglik hedefi bos 80'e gitti (`listens_elsewhere`). #262 (betikteki sabit port) ve #231 (kaynakta tek
dinleme literali) kurallari yalniz KOMUT/KAYNAK sinyalini okur; bu kural uygulamanin KENDI calisma zamani satirini okur.

Kural yalniz kesin sinyalde calisir; belirsizlikte hicbir sey degismez:
  * komut `docker run` ve tam bir `-p H:C` yayimi (tek) + `-e PORT=C` var; ana makine bagi zaten 127.0.0.1'e cevrilir (#233);
  * gunlukte `http(s)://0.0.0.0:P` (ya da `[::]`) adresi geciyor, P != C ve tum bu adreslerde TEK ayri P var
    (`TCP listener started on port N` gibi semasiz satirlar sayilmaz); P ayrilmis/korumali portlardan degil;
  * en cok 1 yeniden deneme (`run[RETRY_KEY]`).
Yeni komut `-p H:P -e PORT=P`: saglik hedefi ana makinedeki H portu degismez. Saglik kontrolu HTTPS'i #172 ile karsilar:
uygulamanin log'da `https://...:P` bildirdigi konteyner portunun ana makine karsiligi (H) da https portu sayilir
(process_runner), `https://127.0.0.1:H` yalniz yerel adreste sertifika dogrulamasi atlanarak denenir; basari olcutu
(2xx-4xx yanit) gevsemez, kimlik dogrulamasi kapatilmaz.
"""
import re
from typing import Optional

RETRY_KEY = "container_web_port_retry"
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# Fix #532: vite `Network: https://172.17.0.3:5173/` satirini yalniz tum arayuzleri dinlerken yazar (0.0.0.0 ile ayni anlam).
_WEB_ADDR = re.compile(r"(?:(?<=Network: )|(?=\S+//(?:0\.0\.0\.0|\[::\])))(https?)://(?:\d{1,3}(?:\.\d{1,3}){3}|\[::\]):(\d{2,5})\b",
                       re.IGNORECASE)
# Fix #610 (MQEnergy/go-skeleton: port `--port` bayragindan, varsayilan 9527): Go Fiber acilis kutusu adresi 127.0.0.1 yazar,
# gercek bagi alt satirda bildirir: `(bound on host 0.0.0.0 and port 7000)`.
_FIBER_BOUND = re.compile(r"\(bound on host (?:0\.0\.0\.0|\[?::\]?) and port (\d{2,5})\)")
# Fix #846 (qarax/qarax b1f95c3): semasiz ama kesin cumle, `Starting server on 0.0.0.0:8000`; `gRPC server on` gibi turu
# yazilan sunucular eslesmez.
_SERVER_ON = re.compile(r"\b(?:starting|started|running|serving) (?:the )?(?:(?:http|web|api) )?server (?:on|at) (?:0\.0\.0\.0|\[::\]):(\d{2,5})\b",
                        re.IGNORECASE)
# Fix #833 (OregonDigital/OD2 aea9372): `Starting Yabeda Prometheus metrics exporter on http://0.0.0.0:9396/metrics` uygulama degil
# olcum ucudur; port oraya cevrilince olcum sunucusunun 404'u "basari" sayilmisti.
_METRICS = re.compile(r"/metrics\b|\b(?:metrics|prometheus|exporter)\b", re.IGNORECASE)
_LISTENING = re.compile(r"\blistening on (?:tcp|http|https)://(?:0\.0\.0\.0|\[::\]):(\d{2,5})\b", re.IGNORECASE)
_PUBLISH = re.compile(r"(?<!\S)-p\s+(\d{2,5}):(\d{2,5})(?=\s|$)")
_PORT_ENV = re.compile(r"(?<!\S)-e\s+PORT=(\d{2,5})(?=\s|$)")


def web_ports_from_log(lines) -> dict[int, str]:
    """Gunlukte `http(s)://0.0.0.0:P` olarak bildirilen port -> sema (https tercih edilir)."""
    out: dict[int, str] = {}
    for line in lines or ():
        if _METRICS.search(str(line)):
            continue
        for m in _WEB_ADDR.finditer(_ANSI.sub("", str(line))):
            port = int(m.group(2))
            if 1 <= port <= 65535:
                out[port] = "https" if out.get(port) == "https" or m.group(1).lower() == "https" else "http"
        if (m := _FIBER_BOUND.search(str(line)) or _SERVER_ON.search(_ANSI.sub("", str(line)))) and 1 <= int(m.group(1)) <= 65535:
            out.setdefault(int(m.group(1)), "http")
    return out


def plan_retry(run: dict, lines, svc: dict) -> Optional[tuple[dict, int]]:
    """Tek yeniden deneme karari -> (yeni servis, uygulamanin portu). Donerse `run[RETRY_KEY]` yazilir; donmezse hicbir sey degismez."""
    cmd = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not cmd.startswith("docker run "):
        return None
    pubs, envs = _PUBLISH.findall(cmd), _PORT_ENV.findall(cmd)
    if len(pubs) != 1 or len(envs) != 1 or pubs[0][1] != envs[0]:
        return None
    host, cont = pubs[0]
    if any(m.group(1) == cont for line in lines or () for m in _LISTENING.finditer(_ANSI.sub("", str(line)))):
        return None  # Fix #833: uygulama istenen portu zaten dinliyor (Puma); oteki adres yan uctur
    ports = {p for p in web_ports_from_log(lines) if p != int(cont)}
    if len(ports) != 1:
        return None
    app_port = next(iter(ports))
    if app_port == int(host):
        return None
    new = _PUBLISH.sub(f"-p {host}:{app_port}", cmd, count=1)
    new = _PORT_ENV.sub(f"-e PORT={app_port}", new, count=1)
    run[RETRY_KEY] = app_port
    return {**svc, "run_command": new}, app_port
