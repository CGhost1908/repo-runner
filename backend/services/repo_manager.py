import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional
from backend.config import Settings
from backend.models import RunRequest
from backend.services.project_meta import ProjectMetaManager
from backend.services.env_classify import DISK_MARKERS as _DISK_MARKERS
from backend.services.submodule_recovery import META_KEY as MISSING_SUBMODULES
from backend.services.submodule_recovery import is_submodule_failure, recover_without_submodules, strip_progress

# Fix #64: per-process, per-destination clone lock (RepoManager is created per request/thread)
_GIT_CLONE_TIMEOUT = 600  # Fix #49 git clone timeout (s)


_GITHUB_SSH_TO_HTTPS = ("'url.https://github.com/.insteadOf'='git@github.com:'",
                        "'url.https://github.com/.insteadOf'='ssh://git@github.com/'")


def clone_env(base: Optional[dict] = None) -> dict:
    """Fix #114: klon (ve alt modul klonlari) icin satir sonu donusumu kapali git ortami."""
    env = dict(os.environ if base is None else base)
    n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
    env.update({"GIT_CONFIG_COUNT": str(n + 1), f"GIT_CONFIG_KEY_{n}": "core.autocrlf",
                f"GIT_CONFIG_VALUE_{n}": "false"})
    # Fix #188: alt modulleri `git@github.com:` / `ssh://git@github.com/` ile tanimlayan repolar anahtarsiz
    # makinede "Host key verification failed" ile dusuyordu; GitHub SSH adresleri https ile alinir (alt modul
    # klonlarina da GIT_CONFIG_PARAMETERS ile iner; GIT_CONFIG_COUNT girdilerinin sirasi degismez).
    env["GIT_CONFIG_PARAMETERS"] = " ".join(
        p for p in (env.get("GIT_CONFIG_PARAMETERS", "").strip(), *_GITHUB_SSH_TO_HTTPS) if p)
    return env
_CLONE_LOCK_TIMEOUT = _GIT_CLONE_TIMEOUT  # must be >= the git timeout
_CLONE_LOCKS: dict[str, threading.Lock] = {}
_CLONE_LOCKS_GUARD = threading.Lock()

# Fix #83: disk-full clone errors get a Turkish environmental message + a free-space pre-check
DISK_FULL_MESSAGE = (
    "Ortamsal: disk alanı yetersiz (No space left on device); "
    "çalışma klasörünün bulunduğu sürücüde yer açıp tekrar deneyin."
)
_GIT_RESTORE_HINT = "git restore --source=head :/"


def _env_min_free_mb(default: int = 300) -> int:
    try:
        return max(0, int(os.environ.get("REPO_RUNNER_MIN_FREE_MB", default)))
    except (TypeError, ValueError):
        return default


REPO_RUNNER_MIN_FREE_MB = _env_min_free_mb()


def _is_disk_line(line: str) -> bool:
    low = line.lower()
    return any(m in low for m in _DISK_MARKERS) or "unable to write" in low or "write error" in low


def classify_disk_error(stderr: str) -> Optional[str]:
    """Return the Turkish disk-full message if git/OS stderr indicates a full disk, else None."""
    low = (stderr or "").lower()
    if any(m in low for m in _DISK_MARKERS):
        return DISK_FULL_MESSAGE
    if ("unable to write" in low or "write error" in low) and _GIT_RESTORE_HINT in low:
        return DISK_FULL_MESSAGE
    return None


def _disk_error_detail(stderr: str, limit: int = 200) -> str:
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    pick = next((ln for ln in lines if _is_disk_line(ln)), lines[0] if lines else "")
    return pick[:limit]


# Fix #101: mark incomplete clones (e.g. checkout failed or timeout) so they are not reused
INCOMPLETE_CLONE_MARKER = ".repo-runner-clone-incomplete"


# Fix #187: transient network errors (DNS/connection) get a bounded clone retry; permanent errors never do
CLONE_RETRY_MAX = 2  # retries after the first attempt
CLONE_RETRY_DELAY_S = 5  # fixed wait between attempts
_TRANSIENT_CLONE_SIGNATURES = ("could not resolve host", "connection reset", "connection timed out", "timed out",
                               "rpc failed", "early eof")
_PERMANENT_CLONE_SIGNATURES = ("404", "repository not found", "authentication failed", "could not read username",
                               "terminal prompts disabled")


def _is_transient_clone_error(stderr: str) -> bool:
    low = (stderr or "").lower()
    if any(m in low for m in _PERMANENT_CLONE_SIGNATURES):
        return False
    if any(m in low for m in _TRANSIENT_CLONE_SIGNATURES):
        return True
    return "failed to connect" in low and "port 443" in low


# Fix #194: Windows/NTFS cannot hold some git paths (e.g. scalatra `.jvmopts `, `<`, `*` names); the clone
# then ends with "error: invalid path" + "Clone succeeded, but checkout failed". Recover with valid paths only.
_NTFS_INVALID_CHARS = frozenset('<>:"|?*\\')
_NTFS_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                            *(f"lpt{i}" for i in range(1, 10))})
_NTFS_RECOVERY_TIMEOUT = 300


def _is_ntfs_checkout_failure(stderr: str, target_dir: Path) -> bool:
    low = (stderr or "").lower()
    return ("error: invalid path" in low and "clone succeeded, but checkout failed" in low
            and (target_dir / ".git").exists())


def is_ntfs_valid_path(path: str) -> bool:
    """True if every component of a git (forward-slash) path can be created on NTFS."""
    if not path:
        return False
    for comp in path.split("/"):
        if not comp or comp.endswith((" ", ".")):
            return False
        if any(c in _NTFS_INVALID_CHARS or ord(c) < 32 for c in comp):
            return False
        if comp.split(".")[0].lower() in _NTFS_RESERVED:
            return False
    return True


def _recover_ntfs_checkout(target_dir: Path) -> bool:
    """Check out every NTFS-valid path of HEAD; True when at least one file was written."""
    kw = dict(capture_output=True, encoding="utf-8", errors="replace", check=False,
              timeout=_NTFS_RECOVERY_TIMEOUT, stdin=subprocess.DEVNULL, env=clone_env(), cwd=str(target_dir))
    try:
        ls = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD"], **kw)
        if ls.returncode != 0:
            return False
        valid = [p for p in (ls.stdout or "").split("\0") if is_ntfs_valid_path(p)]
        if not valid:
            return False
        spec = "\0".join(f":(literal){p}" for p in valid) + "\0"
        co = subprocess.run(["git", "checkout", "HEAD", "--pathspec-from-file=-", "--pathspec-file-nul"],
                            input=spec, **{k: v for k, v in kw.items() if k != "stdin"})
        if co.returncode != 0:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    return any((target_dir / p).is_file() for p in valid)


def _is_usable_clone(d: Path) -> bool:
    """Return True only when d has a .git entry and no incomplete-clone marker.

    Fix #880 (coredns/coredns.io 66ba566): a half-removed clone keeps an EMPTY .git folder and lacks source files."""
    git = d / ".git"
    try:
        whole = git.is_file() or git.is_dir() and any(git.iterdir())
    except OSError:
        whole = False
    return whole and not (d / INCOMPLETE_CLONE_MARKER).exists()


def _set_aside_half_removed(target_dir: Path) -> None:
    """Fix #880: git refuses to clone into a non-empty folder. The leftovers are renamed, not deleted (they may hold edits)."""
    git = target_dir / ".git"
    if git.is_dir() and not any(git.iterdir()) and any(p.name not in (".git", ".repo-runner-meta.json") for p in target_dir.iterdir()):
        target_dir.rename(target_dir.with_name(f"{target_dir.name}.half-removed-{time.time_ns()}"))


def _mark_incomplete_clone(target_dir: Path) -> None:
    if not target_dir.exists():
        return
    try:
        (target_dir / INCOMPLETE_CLONE_MARKER).write_bytes(b"")
    except OSError:
        pass


def _handle_readonly(func, path, _exc_info) -> None:
    try:
        parent = os.path.dirname(path)
        if parent:
            os.chmod(parent, stat.S_IWRITE)
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _rmtree_readonly_safe(target: Path) -> None:
    """Remove target recursively in pure Python, clearing read-only flags if needed."""
    if not target.exists():
        return
    kw = {"onexc": _handle_readonly} if sys.version_info >= (3, 12) else {"onerror": _handle_readonly}
    try:
        shutil.rmtree(target, **kw)
    except OSError:
        for root, dirs, files in os.walk(target, topdown=False):
            for name in files:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE)
                except OSError:
                    pass
            for name in dirs:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE)
                except OSError:
                    pass
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        shutil.rmtree(target, ignore_errors=True)


def clone_lock_for(path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(str(path)))
    with _CLONE_LOCKS_GUARD:
        return _CLONE_LOCKS.setdefault(key, threading.Lock())


class RepoManager:
    def __init__(self, settings: Settings):
        self.settings = settings

    def prepare_repo(self, request: RunRequest, run_id: str = "") -> Path:
        if request.local_path:
            clean_str = request.local_path.strip().strip('"').strip("'")
            local_path = Path(clean_str).resolve()
            if not local_path.exists() or not local_path.is_dir():
                raise FileNotFoundError(f"Local path does not exist or is not a directory: {clean_str}")
            # Ensure metadata exists for local repository
            ProjectMetaManager.get_meta(local_path)
            return local_path

        if request.repo_url:
            return self._clone_repo(request.repo_url)

        raise ValueError("Either 'repo_url' or 'local_path' must be provided.")

    def _clone_repo(self, repo_url: str) -> Path:
        repo_name, repo_owner, clean_url = ProjectMetaManager.parse_repo_info(repo_url)

        # 1. Check if a previously prepared workspace with .venv already exists for this repo
        if self.settings.workspace_dir.exists() or len(self.settings.workspace_roots) > 1:
            candidates = []
            for d in (d for root in self.settings.workspace_roots if root.is_dir() for d in root.iterdir()):
                # Skip before get_meta(): it writes a meta file, which would break an in-flight clone into d
                if not d.is_dir() or d.name.startswith("det_") or not _is_usable_clone(d):
                    continue
                meta = ProjectMetaManager.get_meta(d)
                # Check url match or clean name match
                if (meta.get("repo_url") and meta.get("repo_url").lower() == clean_url.lower()) or \
                   (meta.get("repo_name") == repo_name and (meta.get("repo_owner") == repo_owner or repo_owner == "Local")) or \
                   (d.name == repo_name or d.name.endswith(f"_{repo_name}")):
                    if _is_usable_clone(d):
                        candidates.append((d, meta))

            # Prefer candidates that already have .venv or successful recipe
            successful = [c[0] for c in candidates if c[1].get("last_run_status") == "SUCCESS"]
            if successful:
                return sorted(successful, key=lambda x: x.stat().st_mtime, reverse=True)[0]

            with_venv = [c[0] for c in candidates if (c[0] / ".venv").exists()]
            if with_venv:
                return sorted(with_venv, key=lambda x: x.stat().st_mtime, reverse=True)[0]

            if candidates:
                return sorted([c[0] for c in candidates], key=lambda x: x.stat().st_mtime, reverse=True)[0]

        # 2. Name cleanly by project name (e.g. "iso-cartoon-talker")
        target_dir = self.settings.workspace_dir / repo_name
        # Fix #64: serialize clones of the same destination; a waiter reuses the finished clone below
        lock = clone_lock_for(target_dir)
        if not lock.acquire(timeout=_CLONE_LOCK_TIMEOUT):
            raise RuntimeError(
                f"Ortamsal: aynı repo için başka bir klonlama sürüyor ({target_dir}, {_CLONE_LOCK_TIMEOUT} sn)")
        try:
            return self._clone_locked(repo_url, repo_name, repo_owner, clean_url, target_dir)
        finally:
            lock.release()

    def _check_free_space(self) -> None:
        # Env is re-read so REPO_RUNNER_MIN_FREE_MB takes effect without a restart
        min_mb = _env_min_free_mb(REPO_RUNNER_MIN_FREE_MB)
        try:
            free_mb = shutil.disk_usage(self.settings.workspace_dir).free / (1024 * 1024)
        except OSError:
            return  # cannot measure (missing dir, odd FS): let git try
        if free_mb < min_mb:
            raise RuntimeError(f"{DISK_FULL_MESSAGE} ({free_mb:.0f} MB boş, eşik {min_mb} MB)")

    def _clone_locked(self, repo_url: str, repo_name: str, repo_owner: str, clean_url: str, target_dir: Path) -> Path:
        if target_dir.exists():
            existing_meta = ProjectMetaManager.get_meta(target_dir)
            # If same repo or empty, use it
            if existing_meta.get("repo_owner") in (repo_owner, "Local") or not any(target_dir.iterdir()):
                pass
            else:
                # Name collision with different owner: disambiguate cleanly
                target_dir = self.settings.workspace_dir / f"{repo_owner}_{repo_name}"

        if target_dir.exists() and _is_usable_clone(target_dir):
            ProjectMetaManager.get_meta(target_dir)
            return target_dir

        # Fix #83: do not start a clone that will fail half-way on a nearly full drive
        self._check_free_space()

        # Fix #101: clean up any leftover incomplete clone (including read-only .git files) before retrying
        if (target_dir / INCOMPLETE_CLONE_MARKER).exists():
            _rmtree_readonly_safe(target_dir)

        if target_dir.exists():
            _set_aside_half_removed(target_dir)
        # A dir without .git is a leftover of an interrupted clone (or got a stray meta file): reset it
        if target_dir.exists() and {p.name for p in target_dir.iterdir()} <= {".repo-runner-meta.json"}:
            shutil.rmtree(target_dir, ignore_errors=True)
        target_dir.mkdir(parents=True, exist_ok=True)

        # Hugo themes, vendored libs etc. often live in submodules
        # Fix #114: Git for Windows varsayilani core.autocrlf=true, gradlew/mvnw/entrypoint.sh gibi betikleri CRLF'ye
        # cevirir; Docker icindeki Linux kabugu '#!/bin/sh\r' satirini okuyamaz ('./gradlew: not found'). Dosyalar
        # repodaki satir sonlariyla alinir: -c yeni deponun ayarina, GIT_CONFIG_* alt modul klonlarina da uygulanir.
        cmd = ["git", "clone", "-c", "core.autocrlf=false", "--depth", "1", "--recurse-submodules",
               "--shallow-submodules", repo_url, str(target_dir)]
        attempt = 0
        while True:
            try:
                # Fix #169: git UTF-8 yazar; yerel kod sayfasi (cp1252) okuyamazsa stderr None kaliyordu
                result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                        check=False, timeout=_GIT_CLONE_TIMEOUT, stdin=subprocess.DEVNULL,
                                        env=clone_env())
            except subprocess.TimeoutExpired:
                _mark_incomplete_clone(target_dir)
                raise RuntimeError(f"Git clone timed out after {_GIT_CLONE_TIMEOUT}s") from None
            # Fix #187: retry only transient network failures, after removing the half clone (Fix #101 cleanup)
            if (result.returncode != 0 and attempt < CLONE_RETRY_MAX
                    and _is_transient_clone_error(result.stderr or "")):
                attempt += 1
                _rmtree_readonly_safe(target_dir)
                time.sleep(CLONE_RETRY_DELAY_S)
                target_dir.mkdir(parents=True, exist_ok=True)
                continue
            break
        if result.returncode != 0 and _is_ntfs_checkout_failure(result.stderr or "", target_dir):
            # Fix #194: NTFS-gecersiz adli dosyalar yuzunden dusen klon, gecerli yollarla kurtarilir
            if _recover_ntfs_checkout(target_dir):
                result = subprocess.CompletedProcess(cmd, 0, result.stdout, result.stderr)
        missing: Optional[list[str]] = None
        if (result.returncode != 0 and is_submodule_failure(result.stderr or "")
                and not classify_disk_error(result.stderr or "")):
            # Fix #440: ana depo indi, yalniz alt modul alinamadi (silinmis ya da ozel depo)
            missing = recover_without_submodules(target_dir, clone_env())
        if result.returncode != 0 and missing is None:
            _mark_incomplete_clone(target_dir)
            stderr = result.stderr or ""
            if classify_disk_error(stderr):
                raise RuntimeError(f"{DISK_FULL_MESSAGE} ({_disk_error_detail(stderr)})")
            raise RuntimeError(f"Git clone failed: {strip_progress(stderr)}")

        # Initialize and save metadata
        meta = ProjectMetaManager.get_meta(target_dir)
        meta["repo_name"] = repo_name
        meta["repo_owner"] = repo_owner
        meta["repo_url"] = clean_url
        if missing:
            meta[MISSING_SUBMODULES] = missing
        ProjectMetaManager.save_meta(target_dir, meta)

        return target_dir
