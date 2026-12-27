"""Fix #577: uygulamanin istedigi hazirlik alt komutu bir kez kosulur (gunluk: CiteDeck 4c206d0)."""
import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import prepare_step_retry as ps

CMD = "citedeck serve --host 0.0.0.0 --port 8301"
LOG = [r"error: No index at C:\Users\Eren\.repo-runner\trial-ws\CiteDeck\data\indexes\default_faiss. Run `citedeck index` first.",
       "[ERROR] Application process exited unexpectedly (Exit code: 1)."]


def test_own_subcommand_once():
    run = {}
    assert ps.plan(run, LOG, CMD) == "citedeck index"
    assert ps.plan(run, LOG, CMD) is None
    assert ps.plan({}, LOG, "python -m citedeck serve") == "python -m citedeck index"


@pytest.mark.parametrize("said", ["other index", "citedeck login", "citedeck index --force", "citedeck index; rm x", "citedeck serve",
                                  "citedeck reset", "citedeck", "citedeck ../x"])
def test_other_programs_flags_and_destructive_steps_are_refused(said):
    assert ps.plan({}, [f"Run `{said}` first."], CMD) is None


@pytest.mark.parametrize("code", [0, 1])
def test_the_exit_chain_runs_it_then_repeats_the_command(tmp_path, monkeypatch, code):
    ran, again, logs = [], [], []

    async def pipeline(run_id, req):
        again.append(req.services[0].run_command)

    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes, "active_runs", {"c": {"status": StatusEnum.RUNNING, "logs": list(LOG)}})
    monkeypatch.setattr(routes.subprocess, "run",
                        lambda cmd, **k: ran.append(cmd) or subprocess.CompletedProcess(cmd, code, "Indexed 60 slides", ""))
    info = SimpleNamespace(framework="generic_python", install_command=None, run_command=CMD, entrypoint=None)
    out = asyncio.run(routes._retry_after_exit("c", RunRequest(port=8301), tmp_path, tmp_path, info, logs.append))
    assert out is (code == 0) and again == ([CMD] if code == 0 else [])
    assert [c[-2:] for c in ran] == [["citedeck", "index"]]
