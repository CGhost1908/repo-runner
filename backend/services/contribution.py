"""GitHub contribution helpers: authenticated user, fork a repository, open a pull request."""
import time
from typing import Callable, Optional

import httpx

from backend.services import discovery

GITHUB_API = "https://api.github.com"
AUTH_HINT = "GITHUB_TOKEN ayarlayın ya da gh auth login çalıştırın"


class ContributionError(RuntimeError):
    """GitHub call failed in a way the UI should show."""


class ContributionAuthError(ContributionError):
    """No usable GitHub credentials."""


def _check_token() -> None:
    if not discovery._token():
        raise ContributionAuthError(AUTH_HINT)


def _raise_for(res: httpx.Response) -> None:
    """Translate an error response into ContributionError (no-op for status < 400)."""
    if res.status_code < 400:
        return
    msg = discovery._error_message(res)
    if discovery._is_rate_limit(res, msg):
        raise ContributionError(f"GitHub hız sınırı: {msg[:200]}".rstrip(": "))
    if res.status_code == 401:
        raise ContributionError(f"GitHub kimlik doğrulaması başarısız (401): {msg[:200]}")
    if res.status_code == 403:
        raise ContributionError(f"GitHub erişimi reddedildi (403): {msg[:200]}")
    if res.status_code == 422:
        raise ContributionError(f"GitHub isteği geçersiz (422): {msg[:200]}")
    raise ContributionError(f"GitHub API {res.status_code}: {msg[:200]}")


def _with_client(client: Optional[httpx.Client], fn: Callable[[httpx.Client], dict]):
    _check_token()
    if client is not None:
        return fn(client)
    own = httpx.Client(base_url=GITHUB_API, headers=discovery._headers())
    try:
        return fn(own)
    finally:
        own.close()


def get_authenticated_user(client: Optional[httpx.Client] = None) -> str:
    def run(c: httpx.Client) -> str:
        res = c.get("/user")
        _raise_for(res)
        return res.json()["login"]

    return _with_client(client, run)


def fork_repo(owner: str, repo: str, client: Optional[httpx.Client] = None,
              wait: Callable[[float], None] = time.sleep, max_polls: int = 5) -> dict:
    def run(c: httpx.Client) -> dict:
        res = c.post(f"/repos/{owner}/{repo}/forks")
        if res.status_code in (200, 201):
            return _fork_info(res.json())
        if res.status_code != 202:
            _raise_for(res)
            raise ContributionError(f"GitHub API {res.status_code}: beklenmeyen fork yanıtı")
        try:
            login = (res.json().get("owner") or {}).get("login")
        except Exception:
            login = None
        if not login:
            login = get_authenticated_user(c)
        for _ in range(max_polls):
            wait(2)
            poll = c.get(f"/repos/{login}/{repo}")
            if poll.status_code == 200:
                return _fork_info(poll.json())
            if poll.status_code != 404:
                _raise_for(poll)
        raise ContributionError(f"Fork {login}/{repo} {max_polls} denemede hazır olmadı")

    return _with_client(client, run)


def _fork_info(data: dict) -> dict:
    return {
        "full_name": data["full_name"],
        "clone_url": data["clone_url"],
        "default_branch": data.get("default_branch", "main"),
    }


def create_pull_request(owner: str, repo: str, head: str, base: str, title: str, body: str,
                        client: Optional[httpx.Client] = None) -> dict:
    def run(c: httpx.Client) -> dict:
        res = c.post(f"/repos/{owner}/{repo}/pulls",
                     json={"head": head, "base": base, "title": title, "body": body})
        _raise_for(res)
        data = res.json()
        return {"html_url": data["html_url"], "number": data["number"]}

    return _with_client(client, run)


# ---------------------------------------------------------------- local git layer
import base64  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import unicodedata  # noqa: E402
from pathlib import Path  # noqa: E402

_TR_MAP = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "İ": "i", "ö": "o", "ş": "s", "ü": "u",
    "Ç": "c", "Ğ": "g", "Ö": "o", "Ş": "s", "Ü": "u",
})
_SLUG_MAX = 40


def _git(args, cwd, runner=subprocess.run, env=None) -> str:
    """Run `git <args>` in cwd (no shell); return stdout, raise ContributionError on failure."""
    cmd = ["git", *args]
    timeout = 600 if (args and args[0] == "clone") else 60
    kwargs = {"timeout": timeout, "stdin": subprocess.DEVNULL}
    if env:
        merged_env = {**os.environ, **env}
        merged_env.setdefault("GIT_TERMINAL_PROMPT", "0")
        kwargs["env"] = merged_env
    try:
        res = runner(cmd, cwd=cwd, shell=False, capture_output=True, text=True, encoding="utf-8", **kwargs)
    except subprocess.TimeoutExpired:
        raise ContributionError(f"git komutu zaman aşımına uğradı ({timeout}s): {' '.join(cmd)}") from None
    if res.returncode != 0:
        raise ContributionError(
            f"git komutu başarısız ({' '.join(cmd)}): {(res.stderr or '').strip()}")
    return res.stdout or ""


def branch_name(issue_number, title) -> str:
    text = (title or "").translate(_TR_MAP)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    slug = slug[:_SLUG_MAX].rstrip("-")
    return f"issue-{issue_number}-{slug}" if slug else f"issue-{issue_number}"


# Katki klasoru Runner'da calistirilinca olusan dosyalar: git bunlari gormez, PR'a girmez (.env sir tasir).
RUNNER_ARTIFACTS = (".repo-runner-meta.json", ".repo-runner-meta.json.tmp", ".venv/", "node_modules/", ".env")


def _exclude_runner_artifacts(dest: str) -> None:
    """Yalniz bu klonun .git/info/exclude dosyasina yazar; reponun kendi .gitignore'una dokunmaz."""
    exclude = Path(dest) / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    try:
        current = exclude.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        current = []
    missing = [p for p in RUNNER_ARTIFACTS if p not in current]
    if missing:
        block = "\n".join(["# repo-runner", *missing]) + "\n"
        prefix = "" if not current or current[-1] == "" else "\n"
        with exclude.open("a", encoding="utf-8") as f:
            f.write(prefix + block)


def prepare_workspace(fork_clone_url, upstream_url, default_branch, issue_number, title,
                      dest_dir, runner=subprocess.run) -> dict:
    dest = str(dest_dir)
    if not os.path.exists(os.path.join(dest, ".git")):
        parent = os.path.dirname(os.path.abspath(dest))
        os.makedirs(parent, exist_ok=True)
        _git(["clone", fork_clone_url, dest], parent, runner)
    remotes = _git(["remote"], dest, runner).split()
    if "upstream" in remotes:
        _git(["remote", "set-url", "upstream", upstream_url], dest, runner)
    else:
        _git(["remote", "add", "upstream", upstream_url], dest, runner)
    _git(["fetch", "upstream"], dest, runner)
    _exclude_runner_artifacts(dest)
    branch = branch_name(issue_number, title)
    if _git(["branch", "--list", branch], dest, runner).strip():
        _git(["checkout", branch], dest, runner)
    else:
        _git(["checkout", "-b", branch, f"upstream/{default_branch}"], dest, runner)
    return {"path": dest, "branch": branch}


# Repo Runner'in kendi onbellek dosyasi baskasinin reposuna, PR'a girmemeli.
_OWN_FILES_PATHSPEC = [".", ":(exclude).repo-runner-meta.json"]


def changed_files(path, runner=subprocess.run) -> list:
    out = _git(["status", "--porcelain", "-uall", "--", *_OWN_FILES_PATHSPEC], str(path), runner)
    files = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        status, file_path = line[:2].strip(), line[3:]
        if "->" in file_path:
            file_path = file_path.split("->", 1)[1].strip()
        files.append({"status": status, "path": file_path})
    return files


def diff_summary(path, runner=subprocess.run) -> str:
    return _git(["diff", "HEAD", "--stat", "--", *_OWN_FILES_PATHSPEC], str(path), runner)


def commit_changes(path, message, runner=subprocess.run) -> str:
    cwd = str(path)
    _git(["add", "-A"], cwd, runner)
    # info/exclude'u olmayan eski klonlar icin: Runner dosyalari sahnelendiyse geri al
    _git(["reset", "-q", "--", *[a.rstrip("/") for a in RUNNER_ARTIFACTS]], cwd, runner)
    if not _git(["diff", "--cached", "--name-only"], cwd, runner).strip():
        raise ContributionError("Commit edilecek değişiklik yok")
    _git(["commit", "-m", message], cwd, runner)
    return _git(["rev-parse", "HEAD"], cwd, runner).strip()


def push_branch(path, branch, token=None, runner=subprocess.run) -> str:
    args = ["push", "-u", "origin", branch]
    secrets = []
    env = None
    if token:
        b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        secrets = [token, b64]
        # Ortam degiskeniyle verilir: "-c" argumani surec listesinde herkese gorunur (git >= 2.31).
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraheader",
               "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {b64}"}
    try:
        return _git(args, str(path), runner, env)
    except ContributionError as exc:
        msg = str(exc)
        for s in secrets:
            msg = msg.replace(s, "***")
        raise ContributionError(msg) from None


# ---------------------------------------------------------------- contribution flow
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402


class ContributionNotFound(ContributionError):
    """Unknown contribution id."""


class ContributionValidationError(ContributionError):
    """Request is invalid for the current state (confirmation missing, nothing changed)."""


import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402

from backend.services.path_guard import is_inside  # noqa: E402

_logger = logging.getLogger(__name__)

# Bellek onbellegi; asil kaynak diskteki contributions.json (sunucu yeniden baslarsa kayit kaybolmasin).
_REGISTRY: dict = {}
_STORE_LOCK = threading.Lock()
_STORE_NAME = "contributions.json"


def _store_file() -> Path:
    from backend.config import get_settings
    settings = get_settings()
    # Fix #897: kok degisince eski kokteki kayit dosyasi yerinde okunmaya devam eder (tasinmaz)
    for root in settings.workspace_roots:
        if (root / _STORE_NAME).is_file():
            return root / _STORE_NAME
    return settings.workspace_dir / _STORE_NAME


def _read_store() -> list:
    """Kayitli katkilari okur; bozuk ya da beklenmedik icerik bos liste sayilir (uygulama cokmesin)."""
    path = _store_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        _logger.warning("Katkı kayıtları okunamadı (%s): %s", path, exc)
        return []
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict) and isinstance(r.get("id"), str)]


def _write_store(records: list) -> None:
    path = _store_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_into_registry() -> None:
    for rec in _read_store():
        _REGISTRY.setdefault(rec["id"], rec)


def _save(record: dict) -> None:
    """Kaydi bellege ve diske yazar (ayni id varsa yerine koyar)."""
    with _STORE_LOCK:
        _REGISTRY[record["id"]] = record
        others = [r for r in _read_store() if r["id"] != record["id"]]
        _write_store([*others, record])


def list_contributions() -> list:
    with _STORE_LOCK:
        _load_into_registry()
        return list(_REGISTRY.values())


def _find_existing(owner, repo, issue_number) -> Optional[dict]:
    for rec in list_contributions():
        if (rec.get("owner"), rec.get("repo"), rec.get("issue_number")) == (owner, repo, issue_number):
            return rec
    return None


def start_contribution(owner, repo, issue_number, issue_title, workspace_dir) -> dict:
    fork = fork_repo(owner, repo)
    ws = prepare_workspace(fork["clone_url"], f"https://github.com/{owner}/{repo}.git",
                           fork["default_branch"], issue_number, issue_title,
                           Path(workspace_dir) / f"contrib-{owner}-{repo}-{issue_number}")
    ws = ws if isinstance(ws, dict) else {}
    existing = _find_existing(owner, repo, issue_number) or {}
    record = {
        "id": existing.get("id") or uuid.uuid4().hex, "owner": owner, "repo": repo,
        "issue_number": issue_number, "issue_title": issue_title,
        "fork_full_name": fork["full_name"], "base": fork["default_branch"],
        "path": ws.get("path"),
        "branch": ws.get("branch") or branch_name(issue_number, issue_title),
        "status": existing.get("status") or "prepared", "pr_url": existing.get("pr_url"),
    }
    _save(record)
    return record


def get_contribution(id) -> dict:
    with _STORE_LOCK:
        if id not in _REGISTRY:
            _load_into_registry()
        rec = _REGISTRY.get(id)
    if rec is None:
        raise ContributionNotFound(f"Katkı kaydı bulunamadı: {id}")
    return rec


def _default_opener(path: str) -> None:
    """Klasoru isletim sisteminin dosya yoneticisinde acar (kabuk yok)."""
    if hasattr(os, "startfile"):
        os.startfile(path)  # noqa: S606 - yol calisma alani icinde dogrulandi
        return
    subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path],
                   check=False, timeout=10)


def open_contribution_folder(id, workspace_dir, opener: Callable[[str], None] = _default_opener) -> dict:
    rec = get_contribution(id)
    path = rec.get("path") or ""
    roots = [Path(workspace_dir)]
    try:
        from backend.config import get_settings
        roots += [r for r in get_settings().workspace_roots if r not in roots]  # Fix #897: eski kokteki katkilar
    except Exception:
        pass
    if not path or not any(is_inside(r, Path(path)) for r in roots):
        raise ContributionValidationError("Güvenlik: katkı klasörü çalışma alanı dışında")
    if not os.path.isdir(path):
        raise ContributionNotFound(f"Katkı klasörü bulunamadı: {path}")
    opener(path)
    return {"path": path}


def _real_meta(path) -> dict:
    """Yalniz diskteki gercek calistirma kaydi; get_meta'nin .venv'den uydurdugu SUCCESS sayilmaz."""
    from backend.services.project_meta import META_FILENAME
    try:
        data = json.loads((Path(path) / META_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _latest_change_time(path, changed: list) -> float:
    latest = 0.0
    for f in changed:
        target = Path(path) / f["path"]
        try:
            latest = max(latest, target.stat().st_mtime)
        except OSError:
            latest = max(latest, time.time())  # silinen dosya: degisiklik simdi sayilir
    return latest


def run_verification(path, changed: list) -> dict:
    """Proje son degisiklikten sonra Repo Runner'da saglik kontrolunu gecti mi?

    passed: son basarili calistirma son degisiklikten sonra · stale: basari var ama sonra degisiklik
    yapildi · failed: son calistirma basarisiz · never: hic calistirilmadi.
    """
    meta = _real_meta(path)
    last_success = float(meta.get("last_success_at") or 0)
    last_run = float(meta.get("last_run_at") or 0)
    status = meta.get("last_run_status")
    if status == "FAILED" and last_run >= last_success:
        verdict = "failed"
    elif not last_success:
        verdict = "never"
    elif last_success >= _latest_change_time(path, changed):
        verdict = "passed"
    else:
        verdict = "stale"
    return {"status": verdict, "last_success_at": last_success or None}


def build_pr_preview(id) -> dict:
    rec = get_contribution(id)
    files = changed_files(rec["path"])
    return {
        "title": rec["issue_title"],
        "body": f"Fixes {rec['owner']}/{rec['repo']}#{rec['issue_number']}\n",
        "changed_files": files,
        "verification": run_verification(rec["path"], files),
        "diff_summary": diff_summary(rec["path"]),
        "branch": rec["branch"],
        "base": rec["base"],
    }


def submit_pull_request(id, title, body, confirmed, confirmed_unverified=False) -> dict:
    rec = get_contribution(id)
    if confirmed is not True:
        raise ContributionValidationError("Onay gerekli")
    files = changed_files(rec["path"])
    if not files:
        raise ContributionValidationError("Gönderilecek değişiklik yok")
    if run_verification(rec["path"], files)["status"] != "passed" and confirmed_unverified is not True:
        raise ContributionValidationError(
            "Proje son değişiklikten sonra çalıştırılmadı; yine de göndermek için ayrıca onaylayın")
    commit_changes(rec["path"], title)
    push_branch(rec["path"], rec["branch"], token=discovery._token())
    fork_login = rec["fork_full_name"].split("/")[0]
    pr = create_pull_request(rec["owner"], rec["repo"], head=f"{fork_login}:{rec['branch']}",
                             base=rec["base"], title=title, body=body)
    updated = {**rec, "status": "pr_opened", "pr_url": pr["html_url"]}
    _save(updated)
    return updated
