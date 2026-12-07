"""Faz 3: merkezi (topluluk) tarifleri.

Tarif arama sirasi: yerel onbellek -> merkezi tarif (ayni commit, yoksa en yeni) -> kural tabanli algilama -> AI.
Paylasilan tarif baskasinin yazdigi komutun bu makinede calismasi demektir: komutlar kullaniciya gosterilir,
onay parmak izi gelmeden calistirilmaz. Env degerleri asla paylasilmaz, yalniz anahtar adlari.
"""
import hashlib
import json
import os
import platform
import re
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Optional

import httpx

RECIPE_FIELDS = ("framework", "install_command", "run_command", "port", "entrypoint", "is_standard")
SERVICE_FIELDS = ("id", "role", "name", "framework", "working_dir", "install_command", "run_command", "port", "enabled")


class RecipeStoreError(Exception):
    """Merkezi tarif deposu cagrisi basarisiz."""


def shareable_recipe(recipe: dict, repo: str, commit: Optional[str]) -> dict:
    """Yerel kayitli tariften paylasilabilir satir: env degerleri atilir, yalniz anahtar adlari kalir."""
    row = {k: recipe.get(k) for k in RECIPE_FIELDS}
    row["services"] = [{k: s.get(k) for k in SERVICE_FIELDS} for s in recipe.get("services") or []]
    row["env_keys"] = sorted((recipe.get("env_vars") or {}).keys())
    row["repo"] = repo.lower()
    row["commit"] = commit
    row["os"] = platform.system().lower()
    return row


def recipe_commands(recipe: dict) -> list[str]:
    """Tarifin calistiracagi tum komutlar (ust duzey + servisler), gosterim ve parmak izi icin."""
    cmds = [recipe.get("install_command"), recipe.get("run_command")]
    for s in recipe.get("services") or []:
        if s.get("enabled", True):
            cmds += [s.get("install_command"), s.get("run_command")]
    return [c for c in cmds if c]


def commands_fingerprint(commands: list[str]) -> str:
    return hashlib.sha256(json.dumps(commands, ensure_ascii=False).encode()).hexdigest()[:16]


def _norm_working_dir(wd) -> str:
    """Parmak izi icin: bos/None -> '.', ters bolu -> '/', './x/' -> 'x'."""
    s = str(wd or ".").strip().replace("\\", "/") or "."
    return PurePosixPath(s).as_posix()


def services_fingerprint(services: list[dict]) -> str:
    """/detect ve /run ayni olcuyu kullanir: etkin servislerin kurulum + calistirma komutlari ve calisma dizinleri.
    Fix #55: working_dir de onayin parcasi; ayni komutlu ama baska dizine yonelen tarif ayni izi almaz."""
    dirs = [f"working_dir:{_norm_working_dir(s.get('working_dir'))}"
            for s in services or [] if s.get("enabled", True)]
    return commands_fingerprint(recipe_commands({"services": services}) + dirs)


_SAFE_DIR_PART = re.compile(r"^[\w.@+-]+$")


def safe_service_dir(base: Path, working_dir) -> Optional[Path]:
    """Fix #55: servis calisma dizini repo kokunun altinda mi? Degilse None (cagiran servisi atlar).
    Mutlak yol, surucu harfi, '..' ve kabuk metakarakterli ad reddedilir; symlink kacisi resolve ile yakalanir."""
    raw = str(working_dir or ".").strip() or "."
    parts = [p for p in re.split(r"[\\/]", raw) if p not in ("", ".")]
    bad = (PureWindowsPath(raw).anchor or PurePosixPath(raw).is_absolute() or ".." in parts
           or any(not _SAFE_DIR_PART.match(p) for p in parts))
    if not bad:
        root = base.resolve()
        cand = root.joinpath(*parts).resolve()
        if cand.is_relative_to(root):
            return cand
    print(f"[recipes] Güvenlik: tarif yolu reddedildi ({raw})", flush=True)
    return None


def community_services(row: dict, default_port: int) -> list[dict]:
    """Merkezi tarifin servisleri; servis listesi yoksa ust duzey komutlardan tek backend servisi."""
    if row.get("services"):
        return [dict(s) for s in row["services"]]
    fw = row.get("framework") or "generic"
    return [{"id": "backend", "role": "backend", "name": f"Backend Service ({fw.upper()})", "framework": fw,
             "working_dir": ".", "install_command": row.get("install_command"),
             "run_command": row.get("run_command"), "port": row.get("port") or default_port, "enabled": True}]


def repo_commit(path: Path, runner: Callable = subprocess.run) -> Optional[str]:
    try:
        res = runner(
            ["git", "rev-parse", "HEAD"],
            cwd=str(path),
            capture_output=True,
            text=True,
            shell=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.strip() or None


class RecipeStore:
    """Supabase PostgREST istemcisi. URL/anahtar yoksa kapali: hicbir ag cagrisi yapmaz."""

    def __init__(self, url: Optional[str] = None, key: Optional[str] = None, client: Optional[httpx.Client] = None,
                 user_token: Optional[str] = None):
        self.url = (url if url is not None else os.environ.get("REPO_RUNNER_SUPABASE_URL", "")).rstrip("/")
        self.key = key if key is not None else os.environ.get("REPO_RUNNER_SUPABASE_KEY", "")
        # GitHub OAuth girisinin erisim token'i: RLS yazmayi yalniz girisli kullaniciya acar. Yoksa salt okuma.
        self.user_token = user_token if user_token is not None else os.environ.get("REPO_RUNNER_SUPABASE_TOKEN", "")
        self._client = client

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.key)

    def _request(self, method: str, path: str, **kw) -> list:
        if not self.enabled:
            raise RecipeStoreError("Merkezi tarif deposu yapilandirilmamis")
        bearer = self.user_token or self.key
        headers = {"apikey": self.key, "Authorization": f"Bearer {bearer}", "Prefer": "return=representation"}
        client = self._client or httpx.Client(timeout=10)
        try:
            res = client.request(method, f"{self.url}/rest/v1/{path}", headers=headers, **kw)
        except httpx.HTTPError as exc:
            raise RecipeStoreError(f"Tarif deposuna ulasilamadi: {exc}") from None
        finally:
            if self._client is None:
                client.close()
        if res.status_code >= 400:
            raise RecipeStoreError(f"Tarif deposu hatasi {res.status_code}: {res.text[:200]}")
        return res.json() if res.content else []

    def find(self, repo: str, commit: Optional[str]) -> Optional[dict]:
        """Ayni commit'in tarifi, yoksa repodaki en yeni tarif."""
        rows = self._request("GET", "recipes", params={
            "repo": f"eq.{repo.lower()}", "order": "created_at.desc", "limit": "20"})
        if not rows:
            return None
        return next((r for r in rows if commit and r.get("commit") == commit), rows[0])

    def publish(self, row: dict) -> dict:
        if "env_vars" in row:
            raise RecipeStoreError("Env degerleri paylasilamaz")
        if not self.user_token:
            raise RecipeStoreError("Paylasmak icin GitHub ile giris gerekli (REPO_RUNNER_SUPABASE_TOKEN)")
        return self._request("POST", "recipes", json=row)[0]

    def run_stats(self, recipe_id: str) -> tuple[int, int]:
        """(basarili, toplam) calistirma sayisi: tarifin baska makinelerde calistiginin kaniti."""
        rows = self._request("GET", "runs", params={"recipe_id": f"eq.{recipe_id}", "select": "status"})
        return sum(1 for r in rows if r.get("status") == "SUCCESS"), len(rows)

    def record_run(self, recipe_id: str, status: str, duration_s: Optional[float] = None) -> None:
        self._request("POST", "runs", json={"recipe_id": recipe_id, "status": status,
                                            "os": platform.system().lower(), "duration_s": duration_s})
