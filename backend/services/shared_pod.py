"""Fix #607: cok servisli kosuda yan servis pod'u bir kez kurulur ve adresleri ihtiyaci olan HER arka uca verilir.

Once pod yalniz ilk servis icin kuruluyor, ortam degerleri yalniz ona veriliyordu: ikinci arka uc `.env`deki `DB_HOST=postgres`
ile (ad ana makinede cozulmez) ya da tasinmis portun eski haliyle basliyordu; ilk servis yan servis istemiyorsa hicbiri kurulmuyordu.

Pod'un sahibi, yan servis isteyen ilk servistir (kapsayicilar onun anahtarinda izlenir). Otekiler ortaktir: yeni pod kurmaz,
sahibinkini kaldirmaz. Sahibi yeniden baslarsa pod da yeniden kurulur; ortaklar bu yuzden ardindan yeniden baslatilir.
Kapsayicida kosan ortak ancak portu pod kurulurken biliniyorsa pod agina katilir (yayim sonradan eklenemez).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from backend.services import sidecars


@dataclass(frozen=True)
class Member:
    """Yan servis isteyebilecek servis (on yuz degil). `app_ports`: `docker run` komutunun yayimladigi portlar."""
    key: str
    folder: Path
    in_docker: bool = False
    app_ports: tuple[tuple[int, int], ...] = ()


def member(key: str, folder: Path, run_command: str) -> Member:
    words = str(run_command or "").split()
    docker = words[:1] == ["docker"]
    return Member(key, folder, docker, tuple(sidecars.published_ports(words)) if docker else ())


def _container_ports(services: list[dict]) -> set[int]:
    return {cont for s in services for _, cont in sidecars._pairs(s)}


@dataclass
class SharedPod:
    owner: str = ""
    names: list[str] = field(default_factory=list)
    infra: list[dict] = field(default_factory=list)
    app_hosts: set[int] = field(default_factory=set)  # pod'un yayimladigi uygulama portlari (ana makine tarafi)
    partners: set[str] = field(default_factory=set)

    def reset(self) -> None:
        self.owner, self.names, self.infra, self.app_hosts, self.partners = "", [], [], set(), set()

    def plan(self, repo_dir: Path, folder: Path, others: list[Member]) -> list[dict]:
        """Sahibin yan servisleri + oteki servislerin KENDI klasorunde bildirilip pod'da karsiligi (ad, port) olmayanlar."""
        own = self._tagged(folder, repo_dir)
        out = [next((o for o in own if o["name"] == s["name"] and o["image"] == s["image"]), s)  # Fix #617
               for s in sidecars.infra_for(folder, repo_dir)]
        if not out:  # bu servis yan servis istemiyor; isteyen sonraki servis pod'un sahibi olur
            return []
        for other in others:
            taken, names = _container_ports(out), {s["name"] for s in out}
            extra = [] if other.folder.resolve() in (folder.resolve(), repo_dir.resolve()) else self._tagged(other.folder, repo_dir)
            out = out + [s for s in extra if s["name"] not in names and not _container_ports([s]) & taken]
        return out

    @staticmethod
    def _tagged(folder: Path, repo_dir: Path) -> list[dict]:
        found = sidecars.infra_services(folder)
        return found if folder.resolve() == repo_dir.resolve() else [{**s, "declared_in": str(folder.resolve())} for s in found]

    def joinable(self, app_ports: list[tuple[int, int]], others: list[Member]) -> list[tuple[int, int]]:
        """Kapsayicida kosan ortaklarin pod'da yayimlanacak portlari; ayni ag alaninda cakisan port alinmaz."""
        taken = {c for _, c in app_ports} | _container_ports(self.infra)
        out: list[tuple[int, int]] = []
        for other in others:
            if other.app_ports and not {c for _, c in other.app_ports} & taken:
                out += other.app_ports
                taken |= {c for _, c in other.app_ports}
        return out

    def started(self, owner: str, names: list[str], app_ports: list[tuple[int, int]]) -> None:
        self.owner, self.names, self.app_hosts, self.partners = owner, list(names), {h for h, _ in app_ports}, set()

    def join(self, key: str) -> None:
        self.partners.add(key)

    def can_join(self, app_ports: list[tuple[int, int]]) -> bool:
        return bool(app_ports) and {h for h, _ in app_ports} <= self.app_hosts


def visible_to(infra: list[dict], folder: Path) -> list[dict]:
    """Bir servisin klasorunde bildirilen uygulama ortami (`app_env`) baska servise verilmez; adres bilgisi kalir."""
    return [s if s.get("declared_in") in (None, str(folder.resolve())) else {k: v for k, v in s.items() if k not in ("app_env", "native_env")}
            for s in infra]
