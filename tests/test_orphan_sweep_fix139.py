"""Fix #139: durdurmadan sonra repo'ya bagli artik surecler kapatilir."""
from pathlib import Path

from backend.services import orphan_sweep as osw

ROOT = Path(r"C:\Users\x\.repo-runner\trial-ws\mcp-toolkit")
SINCE = 1000.0


def _p(pid, name, exe="", cmd="", created=2000.0):
    return {"pid": pid, "name": name, "exe": exe, "cmd": cmd, "created": created}


def test_matches_exe_inside_repo_and_runtimes_referencing_repo():
    procs = [
        _p(1, "turbo.exe", exe=r"C:\Users\x\.repo-runner\trial-ws\mcp-toolkit\node_modules\.pnpm\turbo.exe"),
        _p(2, "node.exe", cmd=r'node "C:\Users\x\.repo-runner\trial-ws\mcp-toolkit\apps\playground\nuxt.mjs" dev'),
        _p(3, "sh.exe", cmd="sh /c/Users/x/.repo-runner/trial-ws/mcp-toolkit/node_modules/.bin/turbo"),
        _p(5, "node.exe", cmd=r"node C:\Users\x\.repo-runner\trial-ws\mcp-toolkit"),
    ]
    assert osw.orphan_pids(procs, ROOT, SINCE, own_pid=99) == [1, 2, 3, 5]


def test_ignores_older_foreign_prefix_sibling_and_own():
    procs = [
        _p(10, "node.exe", cmd=r"node C:\Users\x\.repo-runner\trial-ws\mcp-toolkit\a.js", created=500.0),  # eski
        _p(11, "Code.exe", cmd=r"Code.exe C:\Users\x\.repo-runner\trial-ws\mcp-toolkit"),  # editor
        _p(12, "node.exe", cmd=r"node C:\Users\x\.repo-runner\trial-ws\mcp-toolkit-2\a.js"),  # kardes klasor
        _p(99, "python.exe", cmd=r"python C:\Users\x\.repo-runner\trial-ws\mcp-toolkit\x.py"),  # kendimiz
        _p(13, "node.exe", cmd="node server.js", created=None),
    ]
    assert osw.orphan_pids(procs, ROOT, SINCE, own_pid=99) == []


def test_repo_root_walks_up_to_git(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "apps" / "web").mkdir(parents=True)
    assert osw.repo_root(tmp_path / "apps" / "web") == tmp_path


def test_list_processes_smoke():
    import os
    if os.name != "nt":
        return
    procs = osw._list_processes()
    assert any(p.get("pid") == os.getpid() for p in procs)
