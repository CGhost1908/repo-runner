"""Fix #600: cok servisli kosuda dusen servis, tek servisli kosunun yeniden deneme kurallarindan yararlanir.

Kanit: TruePPM/trueppm, Monamoxie/metton-app, exa-studio/ApiVault (hepsinde on yuz canli, arka uc acilista dustu). Kurallar
(#441, #466, #523, #534, #571, #577 ...) yalniz tek servisli kosuya bagliydi; #461 yalniz konteyner denemesini ekliyordu.

Kurallar kopyalanmaz. `routes._try_*` islevleri aynen cagrilir, yalniz onlara servisin KENDI kapsami verilir:
  * `active_runs[<kosu>#<servis>]`: servisin son baslatmasindan sonraki, oneki soyulmus satirlari ve servise ait deneme
    kayitlari (`state`). Boylece her kuralin siniri servis basinadir ve baska servisin hatasi bu servise sayilmaz.
  * Kural yeni plani calistirmak icin hatta donunce (`_execute_pipeline`) istek burada yakalanir; yalniz o servis yeniden
    baslatilir, otekiler calismaya devam eder.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Iterator, Optional

from backend.models import RunRequest, ServiceConfig, StatusEnum

MAX_ROUNDS = 4  # servis basina toplam yeniden baslatma
_captured: dict[str, list[RunRequest]] = {}


def capture(run_id: str, request: RunRequest) -> bool:
    """Servis kapsamindan gelen yeniden calistirma istegi ise saklar -> True (hat calistirilmaz)."""
    if run_id not in _captured:
        return False
    _captured[run_id].append(request)
    return True


@contextmanager
def scope(runs: dict, run_id: str, svc: ServiceConfig, state: dict, lines: list[str]) -> Iterator[tuple[str, list[RunRequest]]]:
    """(gecici kosu anahtari, yakalanan istekler). Anahtar hicbir surec anahtariyla ayni degildir: `stop` etkisizdir."""
    key = f"{run_id}#{svc.id}"
    state.update(logs=list(lines), status=StatusEnum.INSTALLING)
    runs[key], _captured[key] = state, []
    try:
        yield key, _captured[key]
    finally:
        runs.pop(key, None)
        _captured.pop(key, None)


def own_lines(logs: list, prefix: str, with_sidecars: bool) -> list[str]:
    """Servisin satirlari, `[BACKEND :8308] ` oneki soyulmus; yan servisler onunsa `[SIDECAR]` satirlari da."""
    return [ln[len(prefix):] if ln.startswith(prefix) else ln for ln in map(str, logs)
            if ln.startswith(prefix) or (with_sidecars and ln.startswith("[SIDECAR]"))]


def service_request(request: RunRequest, svc: ServiceConfig) -> RunRequest:
    """Yalniz bu servisi tasiyan istek."""
    out = request.model_copy(deep=True)
    out.services, out.port = [svc.model_copy()], svc.port
    out.custom_run_command = out.custom_install_command = None
    return out


def stack_view(stack_info, svc: ServiceConfig) -> SimpleNamespace:
    """Kurallarin okudugu yigin bilgisi, bu servisin komutlariyla."""
    return SimpleNamespace(framework=str(svc.framework or ""), install_command=svc.install_command, run_command=svc.run_command,
                           entrypoint=stack_info.entrypoint, is_standard=stack_info.is_standard, services=[])


def planned(svc: ServiceConfig, captured: list[RunRequest]) -> Optional[tuple[ServiceConfig, Optional[str]]]:
    """(servisin yeni hali, once calismasi gereken kurulum komutu ya da None); kural yeni plan vermediyse None."""
    if not captured or not captured[-1].services:
        return None
    new = captured[-1].services[0]
    in_container = str(new.run_command or "").startswith("docker ")
    install = new.install_command or (None if in_container else svc.install_command)
    moved = svc.model_copy(update={"framework": new.framework, "run_command": new.run_command, "install_command": install})
    return moved, install if install != svc.install_command else None
